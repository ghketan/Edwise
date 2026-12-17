import React from 'react';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, act, waitFor } from '@testing-library/react';
import { AuthProvider, useAuth } from '../context/AuthContext';
import { authApi } from '../api/auth';
import { institutionApi } from '../api/institution';
import { __resetClientStateForTests } from '../api/client';
import { clearTokens, getAccessToken, setTokens } from '../api/tokenStore';

function createDeferred() {
  let resolve;
  let reject;
  const promise = new Promise((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

function AuthProbe({ onReady }) {
  const auth = useAuth();
  onReady?.(auth);
  return (
    <div>
      <span data-testid="username">{auth.user?.username || 'signed-out'}</span>
      <span data-testid="token">{auth.token || 'no-token'}</span>
      <span data-testid="active-session">{auth.activeSession?.id ?? 'none'}</span>
      <span data-testid="session-status">{auth.sessionStatus}</span>
      <button type="button" onClick={() => auth.logout()}>
        Sign Out
      </button>
    </div>
  );
}

describe('AuthContext security, generation isolation, sessions, and cache resilience', () => {
  beforeEach(() => {
    __resetClientStateForTests();
    clearTokens();
    sessionStorage.clear();
    localStorage.clear();
    vi.restoreAllMocks();
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it('Item 01: manual sign-out clears UI and local credentials synchronously even when server logout hangs', async () => {
    setTokens('live-token', 'live-refresh');
    sessionStorage.setItem('edwise_user', JSON.stringify({ id: 1, username: 'student_a', role: 'STUDENT' }));

    vi.spyOn(authApi, 'getMe').mockResolvedValue({ id: 1, username: 'student_a', role: 'STUDENT' });
    vi.spyOn(institutionApi, 'getSessions').mockResolvedValue([{ id: 10, name: '2026', is_active: true }]);
    const pendingLogout = createDeferred();
    const logoutSpy = vi.spyOn(authApi, 'logoutWithToken').mockImplementation(() => pendingLogout.promise);

    let authRef;
    render(
      <AuthProvider>
        <AuthProbe onReady={(a) => (authRef = a)} />
      </AuthProvider>
    );

    await waitFor(() => expect(screen.getByTestId('username')).toHaveTextContent('student_a'));

    // Trigger manual sign-out while server revocation never resolves
    act(() => {
      authRef.logout();
    });

    // Local state and UI must ALREADY be cleared before server responds
    expect(screen.getByTestId('username')).toHaveTextContent('signed-out');
    expect(screen.getByTestId('token')).toHaveTextContent('no-token');
    expect(getAccessToken()).toBeNull();
    expect(sessionStorage.getItem('edwise_user')).toBeNull();
    expect(logoutSpy).toHaveBeenCalledWith('live-token');
  });

  it('Item 01: idle sign-out clears UI synchronously even when server logout is pending', async () => {
    vi.useFakeTimers();
    setTokens('idle-token', 'idle-refresh');
    sessionStorage.setItem('edwise_user', JSON.stringify({ id: 2, username: 'shared_pc_student', role: 'STUDENT' }));

    vi.spyOn(authApi, 'getMe').mockResolvedValue({ id: 2, username: 'shared_pc_student', role: 'STUDENT' });
    vi.spyOn(institutionApi, 'getSessions').mockResolvedValue([{ id: 10, name: '2026', is_active: true }]);
    const pendingLogout = createDeferred();
    const logoutSpy = vi.spyOn(authApi, 'logoutWithToken').mockImplementation(() => pendingLogout.promise);

    render(
      <AuthProvider>
        <AuthProbe />
      </AuthProvider>
    );

    expect(screen.getByTestId('username')).toHaveTextContent('shared_pc_student');

    // Advance past the 30-minute default idle timeout + 30s check interval
    act(() => {
      vi.advanceTimersByTime(31 * 60 * 1000);
    });

    expect(screen.getByTestId('username')).toHaveTextContent('signed-out');
    expect(getAccessToken()).toBeNull();
    expect(sessionStorage.getItem('edwise_user')).toBeNull();
    expect(logoutSpy).toHaveBeenCalledWith('idle-token');
  });

  it('Item 02: delayed profile response from Account A cannot overwrite Account B after account switch', async () => {
    const delayedMeA = createDeferred();
    const delayedSessionsA = createDeferred();

    vi.spyOn(authApi, 'login')
      .mockResolvedValueOnce({
        access_token: 'token-A',
        refresh_token: 'refresh-A',
        user_id: 101,
        username: 'teacher_a',
        role: 'TEACHER',
        teacher_profile: null, // forces getMe hydration
      })
      .mockResolvedValueOnce({
        access_token: 'token-B',
        refresh_token: 'refresh-B',
        user_id: 202,
        username: 'teacher_b',
        role: 'TEACHER',
        teacher_profile: { id: 20, full_name: 'Teacher B' },
      });

    vi.spyOn(authApi, 'getMe').mockImplementationOnce(() => delayedMeA.promise);
    vi.spyOn(authApi, 'logoutWithToken').mockResolvedValue({ status: 'signed_out' });
    vi.spyOn(institutionApi, 'getSessions')
      .mockImplementationOnce(() => delayedSessionsA.promise)
      .mockResolvedValueOnce([{ id: 22, name: '2026-B', is_active: true }]);

    let authRef;
    render(
      <AuthProvider>
        <AuthProbe onReady={(a) => (authRef = a)} />
      </AuthProvider>
    );

    await act(async () => {
      await authRef.login('teacher_a', 'secret');
    });
    expect(screen.getByTestId('username')).toHaveTextContent('teacher_a');

    // Switch accounts before Account A's hydration resolves
    await act(async () => {
      authRef.logout();
      await authRef.login('teacher_b', 'secret');
    });

    await waitFor(() => {
      expect(screen.getByTestId('username')).toHaveTextContent('teacher_b');
      expect(screen.getByTestId('active-session')).toHaveTextContent('22');
    });

    // Now resolve Account A's delayed profile and session responses
    await act(async () => {
      delayedMeA.resolve({ id: 101, username: 'teacher_a', role: 'TEACHER', teacher_profile: { id: 10 } });
      delayedSessionsA.resolve([{ id: 11, name: '2025-A', is_active: true }]);
      await Promise.resolve();
    });

    // Account B state must remain untouched
    expect(screen.getByTestId('username')).toHaveTextContent('teacher_b');
    expect(screen.getByTestId('active-session')).toHaveTextContent('22');
    expect(JSON.parse(sessionStorage.getItem('edwise_user')).username).toBe('teacher_b');
  });

  it('Item 04: empty, failed, and inactive-only session lists never auto-select an inactive or fallback session', async () => {
    setTokens('t1', 'r1');
    vi.spyOn(authApi, 'getMe').mockResolvedValue({ id: 1, username: 'teacher1', role: 'TEACHER' });

    // 1. Empty list
    vi.spyOn(institutionApi, 'getSessions').mockResolvedValueOnce([]);
    const { unmount } = render(
      <AuthProvider>
        <AuthProbe />
      </AuthProvider>
    );
    await waitFor(() => expect(screen.getByTestId('session-status')).toHaveTextContent('empty'));
    expect(screen.getByTestId('active-session')).toHaveTextContent('none');
    unmount();

    // 2. Inactive-only list
    __resetClientStateForTests();
    vi.spyOn(institutionApi, 'getSessions').mockResolvedValueOnce([
      { id: 42, name: '2024 Archived', is_active: false },
    ]);
    let authRef;
    const second = render(
      <AuthProvider>
        <AuthProbe onReady={(a) => (authRef = a)} />
      </AuthProvider>
    );
    await waitFor(() => expect(screen.getByTestId('session-status')).toHaveTextContent('inactive_only'));
    expect(screen.getByTestId('active-session')).toHaveTextContent('none');

    // Explicit selection works
    act(() => {
      authRef.setActiveSession({ id: 42, name: '2024 Archived', is_active: false });
    });
    expect(screen.getByTestId('active-session')).toHaveTextContent('42');
    expect(screen.getByTestId('session-status')).toHaveTextContent('ready');
    second.unmount();

    // 3. Failed lookup
    __resetClientStateForTests();
    vi.spyOn(institutionApi, 'getSessions').mockRejectedValueOnce(new Error('500 Server Error'));
    render(
      <AuthProvider>
        <AuthProbe />
      </AuthProvider>
    );
    await waitFor(() => expect(screen.getByTestId('session-status')).toHaveTextContent('error'));
    expect(screen.getByTestId('active-session')).toHaveTextContent('none');
  });

  it('Item 15: malformed cached edwise_user JSON is discarded cleanly and reloaded from /auth/me', async () => {
    setTokens('valid-token', 'valid-refresh');
    sessionStorage.setItem('edwise_user', '{"id": 1, "username": "broken'); // truncated JSON

    vi.spyOn(authApi, 'getMe').mockResolvedValue({
      id: 1,
      username: 'recovered_user',
      role: 'TEACHER',
    });
    vi.spyOn(institutionApi, 'getSessions').mockResolvedValue([{ id: 5, name: '2026', is_active: true }]);

    render(
      <AuthProvider>
        <AuthProbe />
      </AuthProvider>
    );

    await waitFor(() => expect(screen.getByTestId('username')).toHaveTextContent('recovered_user'));
    expect(JSON.parse(sessionStorage.getItem('edwise_user')).username).toBe('recovered_user');
  });
});
