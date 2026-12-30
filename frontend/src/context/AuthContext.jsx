import React, { createContext, useContext, useState, useEffect, useCallback, useRef } from 'react';
import { authApi } from '../api/auth';
import { institutionApi } from '../api/institution';
import { decodeJwtPayload } from '../utils/format';
import { clearTokens, getAccessToken, setTokens } from '../api/tokenStore';
import {
  bumpAuthGeneration,
  getAuthGeneration,
  getSessionAbortSignal,
  getSessionSuspensionReason,
  isSessionSuspended,
  recoverSuspendedSession,
  subscribeSessionEvents,
} from '../api/client';

const AuthContext = createContext(null);

function readCachedUser() {
  try {
    const saved = sessionStorage.getItem('edwise_user');
    if (!saved) return null;
    const parsed = JSON.parse(saved);
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
      sessionStorage.removeItem('edwise_user');
      return null;
    }
    return parsed;
  } catch {
    try {
      sessionStorage.removeItem('edwise_user');
    } catch {
      // Ignore storage cleanup failures.
    }
    return null;
  }
}

export const AuthProvider = ({ children }) => {
  const [user, setUser] = useState(() => readCachedUser());
  const [token, setToken] = useState(() => getAccessToken());
  const [sessions, setSessions] = useState([]);
  const [activeSession, setActiveSessionState] = useState(null);
  const [sessionStatus, setSessionStatus] = useState('idle'); // 'idle' | 'loading' | 'ready' | 'empty' | 'inactive_only' | 'error'
  const [sessionError, setSessionError] = useState('');
  const [sessionSuspended, setSessionSuspended] = useState(() => isSessionSuspended());
  const [sessionSuspensionReason, setSessionSuspensionReason] = useState(() => getSessionSuspensionReason());
  const [loading, setLoading] = useState(true);
  const hydratedTokenRef = useRef(null);
  const inFlightHydrationRef = useRef(null);

  const setActiveSession = useCallback((nextSession) => {
    setActiveSessionState(nextSession || null);
    if (nextSession) {
      setSessionStatus('ready');
      setSessionError('');
    }
  }, []);

  // Lock the UI and clear local state synchronously before issuing bounded background revocation.
  // revokeOnServer=false is used when the server already rejected the token (nothing left to revoke).
  const logout = useCallback((revokeOnServer = true) => {
    const outgoingToken = revokeOnServer ? getAccessToken() : null;
    bumpAuthGeneration();
    hydratedTokenRef.current = null;
    inFlightHydrationRef.current = null;
    clearTokens();
    try {
      sessionStorage.removeItem('edwise_user');
    } catch {
      // Ignore storage errors.
    }
    setUser(null);
    setToken(null);
    setActiveSessionState(null);
    setSessions([]);
    setSessionStatus('idle');
    setSessionError('');
    setSessionSuspended(false);
    setSessionSuspensionReason('');

    if (outgoingToken) {
      return authApi.logoutWithToken(outgoingToken).catch(() => null);
    }
    return Promise.resolve(null);
  }, []);

  const hydrateSession = useCallback(
    async (authToken, { skipMe = false, generation = getAuthGeneration() } = {}) => {
      const signal = getSessionAbortSignal();
      const isCurrent = () => generation === getAuthGeneration() && !signal.aborted;

      if (!isCurrent()) return;
      setSessionStatus('loading');
      setSessionError('');

      try {
        // Fetch user details and academic sessions in parallel to eliminate sequential waterfall delay
        const [meResult, sessResult] = await Promise.allSettled([
          skipMe ? Promise.resolve(null) : authApi.getMe({ signal }),
          institutionApi.getSessions({ signal }),
        ]);

        if (!isCurrent()) return;

        if (sessResult.status === 'fulfilled' && Array.isArray(sessResult.value)) {
          const sessList = sessResult.value;
          setSessions(sessList);
          const active = sessList.find((s) => s.is_active) || null;
          setActiveSessionState((prev) => {
            if (prev && sessList.some((s) => s.id === prev.id)) {
              return sessList.find((s) => s.id === prev.id) || null;
            }
            return active;
          });
          setSessionError('');
          if (sessList.length === 0) {
            setSessionStatus('empty');
          } else if (!active) {
            setSessionStatus('inactive_only');
          } else {
            setSessionStatus('ready');
          }
        } else if (sessResult.status === 'rejected') {
          console.warn('Failed to load academic sessions:', sessResult.reason);
          setSessions([]);
          setActiveSessionState(null);
          setSessionStatus('error');
          setSessionError('Unable to load academic sessions. Actions requiring a session are disabled.');
        }

        if (skipMe) {
          return;
        }

        if (meResult.status === 'rejected') {
          throw meResult.reason;
        }

        const me = meResult.value;
        const decoded = decodeJwtPayload(authToken);

        let studentProfile = me.student_profile || null;
        let teacherProfile = me.teacher_profile || null;

        // If profile is not directly in me, hydrate using token claims
        if (!studentProfile && me.role === 'STUDENT' && decoded?.student_id) {
          try {
            studentProfile = await institutionApi.getStudentById(decoded.student_id, { signal });
          } catch {
            if (!isCurrent()) return;
            // Fallback minimal profile
            studentProfile = { id: decoded.student_id };
          }
        }

        if (!isCurrent()) return;

        const fullUser = {
          ...me,
          student_id: decoded?.student_id || studentProfile?.id,
          teacher_id: decoded?.teacher_id || teacherProfile?.id,
          student_profile: studentProfile,
          teacher_profile: teacherProfile,
        };

        setUser(fullUser);
        try {
          sessionStorage.setItem('edwise_user', JSON.stringify(fullUser));
        } catch {
          // Ignore storage quota errors.
        }
      } catch (err) {
        if (!isCurrent()) return;
        console.error('Session init error:', err);
        // Only logout if 401 unauthorized for the active login generation
        if (err?.response?.status === 401) {
          logout(false);
        }
      }
    },
    [logout]
  );

  // React to API client session events (suspension, recovery, refresh, definitive end)
  useEffect(() => {
    return subscribeSessionEvents((evt) => {
      if (evt.type === 'suspended') {
        setSessionSuspended(true);
        setSessionSuspensionReason(evt.reason || 'Protected actions are paused while reconnecting.');
      } else if (evt.type === 'recovered') {
        setSessionSuspended(false);
        setSessionSuspensionReason('');
      } else if (evt.type === 'token_refreshed') {
        if (evt.generation === getAuthGeneration() && evt.accessToken) {
          hydratedTokenRef.current = evt.accessToken;
          setToken(evt.accessToken);
        }
      } else if (evt.type === 'ended') {
        hydratedTokenRef.current = null;
        inFlightHydrationRef.current = null;
        setUser(null);
        setToken(null);
        setActiveSessionState(null);
        setSessions([]);
        setSessionStatus('idle');
        setSessionError('');
        setSessionSuspended(false);
        setSessionSuspensionReason('');
      }
    });
  }, []);

  // Load user profile & active academic session on mount
  useEffect(() => {
    let active = true;
    const init = async () => {
      if (token && hydratedTokenRef.current !== token) {
        const gen = getAuthGeneration();
        if (!inFlightHydrationRef.current) {
          inFlightHydrationRef.current = hydrateSession(token, { generation: gen }).finally(() => {
            inFlightHydrationRef.current = null;
          });
        }
        await inFlightHydrationRef.current;
        if (gen === getAuthGeneration() && getAccessToken() === token) {
          hydratedTokenRef.current = token;
        }
      }
      if (active) setLoading(false);
    };
    init();
    return () => {
      active = false;
    };
  }, [token, hydrateSession]);

  // Idle sign-out (shared school computers). Set VITE_IDLE_MINUTES=0 to disable; default 30 minutes.
  useEffect(() => {
    const limitMinutes = Number(import.meta.env.VITE_IDLE_MINUTES ?? 30);
    if (!token || !limitMinutes) return undefined;
    let lastActivity = Date.now();
    const touch = () => {
      lastActivity = Date.now();
    };
    const events = ['mousemove', 'keydown', 'click', 'touchstart', 'scroll'];
    events.forEach((name) => window.addEventListener(name, touch, { passive: true }));
    const timer = setInterval(() => {
      if (Date.now() - lastActivity > limitMinutes * 60 * 1000) {
        logout();
      }
    }, 30 * 1000);
    return () => {
      clearInterval(timer);
      events.forEach((name) => window.removeEventListener(name, touch));
    };
  }, [token, logout]);

  const login = async (username, password, otp) => {
    const attemptGen = bumpAuthGeneration();
    const res = await authApi.login(username, password, ...(otp ? [otp] : []));
    if (attemptGen !== getAuthGeneration()) {
      return null;
    }

    const sessionGen = bumpAuthGeneration();
    setTokens(res.access_token, res.refresh_token);
    const baseUser = {
      id: res.user_id,
      username: res.username,
      role: res.role,
      student_id: res.student_id,
      teacher_id: res.teacher_id,
      student_profile: res.student_profile || null,
      teacher_profile: res.teacher_profile || null,
      must_change_password: !!res.must_change_password,
    };
    setUser(baseUser);
    try {
      sessionStorage.setItem('edwise_user', JSON.stringify(baseUser));
    } catch {
      // Ignore storage quota errors.
    }
    setActiveSessionState(null);
    setSessions([]);
    setSessionStatus('loading');
    setSessionError('');
    setSessionSuspended(false);
    setSessionSuspensionReason('');
    setToken(res.access_token);
    hydratedTokenRef.current = res.access_token;

    // Fetch academic sessions immediately (skip if forced password change blocks API routes,
    // and skip redundant /auth/me when profiles already came from /login)
    if (!res.must_change_password) {
      const hasProfile =
        res.role === 'ADMINISTRATOR' || res.role === 'COORDINATOR' ||
        (res.role === 'STUDENT' && !!res.student_profile) ||
        (res.role === 'TEACHER' && !!res.teacher_profile);
      hydrateSession(res.access_token, { skipMe: hasProfile, generation: sessionGen }).catch((err) => {
        console.warn('Background hydration notice:', err);
      });
    }

    return res;
  };

  const registerStudent = async (data) => {
    return await authApi.registerStudent(data);
  };

  // Called after a successful password change: adopt the fresh token pair for this session.
  const applyTokenResponse = (res) => {
    bumpAuthGeneration();
    setTokens(res.access_token, res.refresh_token);
    hydratedTokenRef.current = null;
    setUser((prev) => {
      const next = { ...(prev || {}), must_change_password: false };
      try {
        sessionStorage.setItem('edwise_user', JSON.stringify(next));
      } catch {
        // Ignore storage errors.
      }
      return next;
    });
    setToken(res.access_token);
  };

  const retrySessionRecovery = useCallback(async () => {
    return await recoverSuspendedSession();
  }, []);

  const value = {
    user,
    token,
    role: user?.role,
    isAdmin: user?.role === 'ADMINISTRATOR',
    isCoordinator: user?.role === 'COORDINATOR',
    isTeacher: user?.role === 'TEACHER',
    isStudent: user?.role === 'STUDENT',
    studentProfile: user?.student_profile,
    teacherProfile: user?.teacher_profile,
    studentId: user?.student_id || user?.student_profile?.id,
    teacherId: user?.teacher_id || user?.teacher_profile?.id,
    sessions,
    activeSession,
    setActiveSession,
    sessionStatus,
    sessionError,
    sessionSuspended,
    sessionSuspensionReason,
    retrySessionRecovery,
    login,
    logout,
    registerStudent,
    applyTokenResponse,
    mustChangePassword: !!user?.must_change_password,
    loading,
  };

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
};

export const useAuth = () => {
  const context = useContext(AuthContext);
  if (!context) {
    throw new Error('useAuth must be used within an AuthProvider');
  }
  return context;
};
