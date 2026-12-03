import React, { createContext, useContext, useState, useEffect, useCallback, useRef } from 'react';
import { authApi } from '../api/auth';
import { institutionApi } from '../api/institution';
import { decodeJwtPayload } from '../utils/format';
import { clearTokens, getAccessToken, setTokens } from '../api/tokenStore';

const AuthContext = createContext(null);

export const AuthProvider = ({ children }) => {
  const [user, setUser] = useState(() => {
    // SessionStorage protects PII across tabs/persistent storage (R-017)
    const saved = sessionStorage.getItem('edwise_user');
    return saved ? JSON.parse(saved) : null;
  });
  const [token, setToken] = useState(() => getAccessToken());
  const [sessions, setSessions] = useState([]);
  const [activeSession, setActiveSession] = useState(null);
  const [loading, setLoading] = useState(true);
  const hydratedTokenRef = useRef(null);
  const inFlightHydrationRef = useRef(null);

  // revokeOnServer=false is used when the server already rejected the token (nothing left to revoke).
  const logout = useCallback(async (revokeOnServer = true) => {
    if (revokeOnServer && getAccessToken()) {
      try {
        await authApi.logout();
      } catch {
        // Signing out locally must always work, even if the server cannot be reached.
      }
    }
    hydratedTokenRef.current = null;
    inFlightHydrationRef.current = null;
    clearTokens();
    sessionStorage.removeItem('edwise_user');
    setUser(null);
    setToken(null);
    setActiveSession(null);
    setSessions([]);
  }, []);

  const hydrateSession = useCallback(async (authToken, { skipMe = false } = {}) => {
    try {
      // Fetch user details and academic sessions in parallel to eliminate sequential waterfall delay
      const [meResult, sessResult] = await Promise.allSettled([
        skipMe ? Promise.resolve(null) : authApi.getMe(),
        institutionApi.getSessions(),
      ]);

      if (sessResult.status === 'fulfilled' && Array.isArray(sessResult.value)) {
        const sessList = sessResult.value;
        setSessions(sessList);
        const active = sessList.find((s) => s.is_active) || sessList[0];
        setActiveSession(active || null);
      } else if (sessResult.status === 'rejected') {
        console.warn('Failed to load academic sessions:', sessResult.reason);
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
          studentProfile = await institutionApi.getStudentById(decoded.student_id);
        } catch {
          // Fallback minimal profile
          studentProfile = { id: decoded.student_id };
        }
      }

      const fullUser = {
        ...me,
        student_id: decoded?.student_id || studentProfile?.id,
        teacher_id: decoded?.teacher_id || teacherProfile?.id,
        student_profile: studentProfile,
        teacher_profile: teacherProfile,
      };

      setUser(fullUser);
      sessionStorage.setItem('edwise_user', JSON.stringify(fullUser));
    } catch (err) {
      console.error('Session init error:', err);
      // Only logout if 401 unauthorized
      if (err.response?.status === 401) {
        logout(false);
      }
    }
  }, [logout]);

  // Load user profile & active academic session on mount
  useEffect(() => {
    let active = true;
    const init = async () => {
      if (token && hydratedTokenRef.current !== token) {
        if (!inFlightHydrationRef.current) {
          inFlightHydrationRef.current = hydrateSession(token).finally(() => {
            inFlightHydrationRef.current = null;
          });
        }
        await inFlightHydrationRef.current;
        if (getAccessToken() === token) {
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

  const login = async (username, password) => {
    const res = await authApi.login(username, password);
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
    sessionStorage.setItem('edwise_user', JSON.stringify(baseUser));
    setToken(res.access_token);
    hydratedTokenRef.current = res.access_token;

    // Fetch academic sessions immediately (skip if forced password change blocks API routes,
    // and skip redundant /auth/me when profiles already came from /login)
    if (!res.must_change_password) {
      const hasProfile =
        res.role === 'ADMINISTRATOR' ||
        (res.role === 'STUDENT' && !!res.student_profile) ||
        (res.role === 'TEACHER' && !!res.teacher_profile);
      hydrateSession(res.access_token, { skipMe: hasProfile }).catch((err) => {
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
    setTokens(res.access_token, res.refresh_token);
    hydratedTokenRef.current = null;
    setUser((prev) => {
      const next = { ...(prev || {}), must_change_password: false };
      sessionStorage.setItem('edwise_user', JSON.stringify(next));
      return next;
    });
    setToken(res.access_token);
  };

  const value = {
    user,
    token,
    role: user?.role,
    isAdmin: user?.role === 'ADMINISTRATOR',
    isTeacher: user?.role === 'TEACHER',
    isStudent: user?.role === 'STUDENT',
    studentProfile: user?.student_profile,
    teacherProfile: user?.teacher_profile,
    studentId: user?.student_id || user?.student_profile?.id,
    teacherId: user?.teacher_id || user?.teacher_profile?.id,
    sessions,
    activeSession,
    setActiveSession,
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
