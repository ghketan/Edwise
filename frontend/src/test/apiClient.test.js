import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import axios from 'axios';
import api, {
  __resetClientStateForTests,
  bumpAuthGeneration,
  getAuthGeneration,
  isSessionSuspended,
  recoverSuspendedSession,
} from '../api/client';
import { clearTokens, getAccessToken, getRefreshToken, setTokens } from '../api/tokenStore';

function createDeferred() {
  let resolve;
  let reject;
  const promise = new Promise((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

function makeAxiosError(config, status, data = { detail: 'error' }) {
  const err = new Error(`Request failed with status ${status}`);
  err.isAxiosError = true;
  err.config = config;
  if (status !== null) {
    err.response = { status, data, headers: {}, config };
  }
  return err;
}

describe('API client auth refresh, generation locking, and outage handling', () => {
  let originalAdapter;
  let postSpy;

  beforeEach(() => {
    __resetClientStateForTests();
    clearTokens();
    sessionStorage.clear();
    localStorage.clear();
    originalAdapter = api.defaults.adapter;
  });

  afterEach(() => {
    api.defaults.adapter = originalAdapter;
    if (postSpy) {
      postSpy.mockRestore();
      postSpy = null;
    }
    vi.restoreAllMocks();
  });

  it('Item 10: simultaneous 401s with continued rejection trigger only ONE refresh cycle', async () => {
    setTokens('expired-access', 'valid-refresh');
    const refreshDeferred = createDeferred();

    let apiCallCount = 0;
    api.defaults.adapter = vi.fn((config) => {
      apiCallCount += 1;
      return Promise.reject(makeAxiosError(config, 401));
    });

    postSpy = vi.spyOn(axios, 'post').mockImplementation(() => refreshDeferred.promise);

    const p1 = api.get('/students/1').catch((e) => e);
    const p2 = api.get('/students/2').catch((e) => e);
    const p3 = api.get('/students/3').catch((e) => e);

    // Wait for all three requests to hit the 401 interceptor
    await vi.waitFor(() => {
      expect(postSpy).toHaveBeenCalledTimes(1);
      expect(apiCallCount).toBe(3);
    });

    refreshDeferred.resolve({
      data: { access_token: 'refreshed-access', refresh_token: 'refreshed-refresh' },
    });

    const results = await Promise.all([p1, p2, p3]);
    results.forEach((res) => {
      expect(res).toBeInstanceOf(Error);
      expect(res.response?.status).toBe(401);
    });

    // Each of the 3 requests ran once initially and was replayed once (total 6); refresh ran strictly ONCE.
    expect(postSpy).toHaveBeenCalledTimes(1);
    expect(apiCallCount).toBe(6);
  });

  it('Item 02: delayed refresh response from an older account generation is discarded and never overwrites the new login', async () => {
    setTokens('acctA-access', 'acctA-refresh');
    const refreshDeferred = createDeferred();

    api.defaults.adapter = vi.fn((config) => Promise.reject(makeAxiosError(config, 401)));
    postSpy = vi.spyOn(axios, 'post').mockImplementation(() => refreshDeferred.promise);

    const staleReq = api.get('/students/1').catch((e) => e);

    await vi.waitFor(() => {
      expect(postSpy).toHaveBeenCalledTimes(1);
    });

    // Switch to Account B while Account A's refresh is still in flight
    bumpAuthGeneration();
    setTokens('acctB-access', 'acctB-refresh');
    sessionStorage.setItem('edwise_user', JSON.stringify({ id: 2, username: 'account_b' }));

    // Account A's refresh finally resolves
    refreshDeferred.resolve({
      data: { access_token: 'acctA-new-access', refresh_token: 'acctA-new-refresh' },
    });

    const result = await staleReq;
    expect(result).toBeInstanceOf(Error);
    expect(result.code).toBe('STALE_AUTH_GENERATION');

    // Account B's tokens and cached user must remain completely intact
    expect(getAccessToken()).toBe('acctB-access');
    expect(getRefreshToken()).toBe('acctB-refresh');
    expect(JSON.parse(sessionStorage.getItem('edwise_user')).username).toBe('account_b');
  });

  it('Item 11: offline network failure during refresh preserves local session, suspends protected calls, and allows bounded recovery', async () => {
    setTokens('expired-access', 'valid-refresh');
    sessionStorage.setItem('edwise_user', JSON.stringify({ id: 7, username: 'teacher1' }));

    api.defaults.adapter = vi.fn((config) => Promise.reject(makeAxiosError(config, 401)));
    const networkErr = Object.assign(new Error('Network Error'), { code: 'ERR_NETWORK' });
    postSpy = vi.spyOn(axios, 'post').mockRejectedValueOnce(networkErr);

    await expect(api.get('/attendance')).rejects.toThrow('Network Error');

    // Session is NOT wiped; tokens & user survive, protected operations are suspended
    expect(getAccessToken()).toBe('expired-access');
    expect(getRefreshToken()).toBe('valid-refresh');
    expect(JSON.parse(sessionStorage.getItem('edwise_user')).username).toBe('teacher1');
    expect(isSessionSuspended()).toBe(true);

    // Subsequent protected call fails fast with SESSION_SUSPENDED without hitting network
    await expect(api.get('/marks')).rejects.toMatchObject({ code: 'SESSION_SUSPENDED' });

    // Recovery succeeds when connectivity returns
    postSpy.mockResolvedValueOnce({
      data: { access_token: 'recovered-access', refresh_token: 'recovered-refresh' },
    });
    const recovery = await recoverSuspendedSession();
    expect(recovery.ok).toBe(true);
    expect(isSessionSuspended()).toBe(false);
    expect(getAccessToken()).toBe('recovered-access');
  });

  it('Item 11: 503 server error during refresh suspends session instead of forcing sign-out', async () => {
    setTokens('expired-access', 'valid-refresh');
    sessionStorage.setItem('edwise_user', JSON.stringify({ id: 7, username: 'teacher1' }));

    api.defaults.adapter = vi.fn((config) => Promise.reject(makeAxiosError(config, 401)));
    postSpy = vi.spyOn(axios, 'post').mockRejectedValueOnce(makeAxiosError({}, 503));

    await expect(api.get('/attendance')).rejects.toBeInstanceOf(Error);

    expect(getRefreshToken()).toBe('valid-refresh');
    expect(sessionStorage.getItem('edwise_user')).not.toBeNull();
    expect(isSessionSuspended()).toBe(true);
  });

  it('Item 11: definitive 401 refresh rejection clears tokens and ends session', async () => {
    setTokens('expired-access', 'revoked-refresh');
    sessionStorage.setItem('edwise_user', JSON.stringify({ id: 7, username: 'teacher1' }));
    const initialGen = getAuthGeneration();

    api.defaults.adapter = vi.fn((config) => Promise.reject(makeAxiosError(config, 401)));
    postSpy = vi.spyOn(axios, 'post').mockRejectedValueOnce(makeAxiosError({}, 401));

    await expect(api.get('/attendance')).rejects.toBeInstanceOf(Error);

    expect(getAccessToken()).toBeNull();
    expect(getRefreshToken()).toBeNull();
    expect(sessionStorage.getItem('edwise_user')).toBeNull();
    expect(isSessionSuspended()).toBe(false);
    expect(getAuthGeneration()).toBeGreaterThan(initialGen);
  });
});
