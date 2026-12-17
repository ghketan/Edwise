import axios from 'axios';
import { clearTokens, getAccessToken, getRefreshToken, setTokens } from './tokenStore';

export const DEFAULT_REQUEST_TIMEOUT_MS = 15000;
export const REFRESH_TIMEOUT_MS = 10000;
export const LOGOUT_TIMEOUT_MS = 5000;
export const MAX_RECOVERY_ATTEMPTS = 3;

const api = axios.create({
  baseURL: import.meta.env.VITE_API_URL || '/api/v1',
  timeout: DEFAULT_REQUEST_TIMEOUT_MS,
  headers: {
    'Content-Type': 'application/json',
  },
});

// Auth generation & session lifecycle state shared between API client and AuthContext.
// Every login, logout, password-change token swap, or session end advances the generation
// and aborts in-flight requests from the previous generation.
let authGeneration = 1;
let sessionAbortController = new AbortController();
let sessionSuspended = false;
let sessionSuspensionReason = '';
let recoveryAttempts = 0;

let isRefreshing = false;
let failedQueue = [];
const sessionListeners = new Set();

const emitSessionEvent = (event) => {
  sessionListeners.forEach((listener) => {
    try {
      listener(event);
    } catch {
      // Listener errors must never break API lifecycle handling.
    }
  });
};

export const subscribeSessionEvents = (listener) => {
  sessionListeners.add(listener);
  return () => {
    sessionListeners.delete(listener);
  };
};

export const getAuthGeneration = () => authGeneration;

export const getSessionAbortSignal = () => sessionAbortController.signal;

export const isSessionSuspended = () => sessionSuspended;

export const getSessionSuspensionReason = () => sessionSuspensionReason;

const rejectQueue = (error, targetGeneration = null) => {
  const remaining = [];
  failedQueue.forEach((entry) => {
    if (targetGeneration === null || entry.generation === targetGeneration) {
      entry.reject(error);
    } else {
      remaining.push(entry);
    }
  });
  failedQueue = remaining;
};

const processQueue = (error, token = null, generation = null) => {
  const entries = failedQueue;
  failedQueue = [];
  entries.forEach((entry) => {
    if (error || generation === null || entry.generation !== generation || entry.generation !== authGeneration) {
      const staleErr =
        error ||
        Object.assign(new Error('Stale session request rejected'), {
          code: 'STALE_AUTH_GENERATION',
        });
      entry.reject(staleErr);
    } else {
      entry.resolve({ token, generation });
    }
  });
};

export const setSessionSuspended = (suspended, reason = '') => {
  const nextSuspended = Boolean(suspended);
  const nextReason = nextSuspended ? reason || 'Unable to verify your session right now.' : '';
  const changed = sessionSuspended !== nextSuspended || sessionSuspensionReason !== nextReason;
  sessionSuspended = nextSuspended;
  sessionSuspensionReason = nextReason;
  if (!nextSuspended) {
    recoveryAttempts = 0;
  }
  if (changed) {
    emitSessionEvent({
      type: nextSuspended ? 'suspended' : 'recovered',
      reason: nextReason,
      generation: authGeneration,
    });
  }
};

export const bumpAuthGeneration = () => {
  const previousGeneration = authGeneration;
  authGeneration += 1;
  try {
    sessionAbortController.abort();
  } catch {
    // Ignore abort errors.
  }
  sessionAbortController = new AbortController();
  sessionSuspended = false;
  sessionSuspensionReason = '';
  recoveryAttempts = 0;
  const staleError = Object.assign(new Error('Session changed; obsolete request cancelled'), {
    code: 'STALE_AUTH_GENERATION',
  });
  rejectQueue(staleError, previousGeneration);
  return authGeneration;
};

export const isAuthEndpointUrl = (url = '') =>
  url.includes('/auth/login') ||
  url.includes('/auth/refresh') ||
  url.includes('/auth/register-student') ||
  url.includes('/auth/logout');

const isDefinitiveRefreshRejection = (err) => {
  const status = err?.response?.status;
  return status === 401 || status === 403;
};

const mergeAbortSignals = (signalA, signalB) => {
  if (!signalA) return signalB;
  if (!signalB) return signalA;
  if (typeof AbortSignal !== 'undefined' && typeof AbortSignal.any === 'function') {
    return AbortSignal.any([signalA, signalB]);
  }
  const controller = new AbortController();
  const onAbort = () => controller.abort();
  if (signalA.aborted || signalB.aborted) {
    controller.abort();
    return controller.signal;
  }
  signalA.addEventListener('abort', onAbort, { once: true });
  signalB.addEventListener('abort', onAbort, { once: true });
  return controller.signal;
};

const endSession = (expectedGeneration = null) => {
  if (expectedGeneration !== null && expectedGeneration !== authGeneration) {
    return;
  }
  bumpAuthGeneration();
  clearTokens();
  try {
    sessionStorage.removeItem('edwise_user');
  } catch {
    // Ignore storage errors.
  }
  emitSessionEvent({ type: 'ended', generation: authGeneration });
  if (typeof window !== 'undefined' && window.location && window.location.pathname !== '/login') {
    try {
      window.location.href = '/login';
    } catch {
      // Non-browser test environments may disallow navigation assignment.
    }
  }
};

export const recoverSuspendedSession = async () => {
  const reqGeneration = authGeneration;
  const refreshToken = getRefreshToken();
  if (!refreshToken) {
    endSession(reqGeneration);
    return { ok: false, ended: true };
  }
  if (recoveryAttempts >= MAX_RECOVERY_ATTEMPTS) {
    return {
      ok: false,
      exhausted: true,
      reason: 'Maximum reconnection attempts reached. Please sign in again once your connection is restored.',
    };
  }
  if (isRefreshing) {
    return { ok: false, inProgress: true };
  }

  recoveryAttempts += 1;
  isRefreshing = true;
  try {
    const res = await axios.post(
      `${api.defaults.baseURL}/auth/refresh`,
      { refresh_token: refreshToken },
      { timeout: REFRESH_TIMEOUT_MS, signal: sessionAbortController.signal }
    );
    if (reqGeneration !== authGeneration) {
      return { ok: false, stale: true };
    }
    const { access_token, refresh_token: newRefresh } = res.data;
    setTokens(access_token, newRefresh);
    setSessionSuspended(false);
    emitSessionEvent({ type: 'token_refreshed', accessToken: access_token, generation: reqGeneration });
    processQueue(null, access_token, reqGeneration);
    return { ok: true, accessToken: access_token };
  } catch (refreshErr) {
    if (reqGeneration !== authGeneration || axios.isCancel(refreshErr) || refreshErr?.code === 'ERR_CANCELED') {
      return { ok: false, stale: true };
    }
    if (isDefinitiveRefreshRejection(refreshErr)) {
      processQueue(refreshErr, null, reqGeneration);
      endSession(reqGeneration);
      return { ok: false, ended: true };
    }
    const reason = refreshErr?.response?.status
      ? `Server returned ${refreshErr.response.status}. Protected actions remain paused.`
      : 'Network offline or timed out. Protected actions remain paused.';
    setSessionSuspended(true, reason);
    return { ok: false, temporary: true, reason, attemptsRemaining: Math.max(0, MAX_RECOVERY_ATTEMPTS - recoveryAttempts) };
  } finally {
    isRefreshing = false;
  }
};

// Test-only helper to reset singleton interceptor state between test cases.
export const __resetClientStateForTests = () => {
  authGeneration = 1;
  sessionAbortController = new AbortController();
  sessionSuspended = false;
  sessionSuspensionReason = '';
  recoveryAttempts = 0;
  isRefreshing = false;
  failedQueue = [];
  sessionListeners.clear();
};

// Request interceptor: attach bearer token, generation tag, suspension guard, and abort signal
api.interceptors.request.use(
  (config) => {
    const isAuthRoute = isAuthEndpointUrl(config.url || '');
    const generation = getAuthGeneration();
    config._authGeneration = generation;

    if (!isAuthRoute && sessionSuspended) {
      const err = new Error(sessionSuspensionReason || 'Session is temporarily paused due to a connection error.');
      err.code = 'SESSION_SUSPENDED';
      err.config = config;
      return Promise.reject(err);
    }

    if (!config.headers) {
      config.headers = {};
    }
    if (!config.headers.Authorization) {
      const token = getAccessToken();
      if (token) {
        config.headers.Authorization = `Bearer ${token}`;
      }
    }

    if (!isAuthRoute) {
      config.signal = mergeAbortSignals(config.signal, sessionAbortController.signal);
    }

    return config;
  },
  (error) => Promise.reject(error)
);

// Response interceptor: handle 401 refresh safely with generation checks, single-replay marking, and temporary-error suspension
api.interceptors.response.use(
  (response) => response,
  async (error) => {
    const originalRequest = error.config;
    if (!originalRequest) {
      return Promise.reject(error);
    }

    // An administrator-issued password must be replaced before anything else works.
    if (
      error.response?.status === 403 &&
      error.response?.data?.detail === 'password_change_required' &&
      typeof window !== 'undefined' &&
      window.location?.pathname !== '/account/password'
    ) {
      window.location.assign('/account/password');
      return Promise.reject(error);
    }

    const isAuthRoute = isAuthEndpointUrl(originalRequest.url || '');

    if (error.response?.status === 401 && !originalRequest._retry && !isAuthRoute) {
      const reqGeneration = originalRequest._authGeneration;

      // Mark every replay once BEFORE queueing or refreshing so a replayed 401 never triggers a second cycle.
      originalRequest._retry = true;

      // Never refresh or mutate session state for an obsolete login generation.
      if (reqGeneration !== undefined && reqGeneration !== authGeneration) {
        return Promise.reject(error);
      }

      if (isRefreshing) {
        return new Promise((resolve, reject) => {
          failedQueue.push({ resolve, reject, generation: reqGeneration ?? authGeneration });
        })
          .then(({ token, generation }) => {
            if (generation !== authGeneration || (reqGeneration !== undefined && reqGeneration !== authGeneration)) {
              const staleErr = Object.assign(new Error('Stale session request rejected'), {
                code: 'STALE_AUTH_GENERATION',
              });
              return Promise.reject(staleErr);
            }
            originalRequest.headers = originalRequest.headers || {};
            originalRequest.headers.Authorization = `Bearer ${token}`;
            return api(originalRequest);
          })
          .catch((err) => Promise.reject(err));
      }

      const refreshToken = getRefreshToken();
      if (!refreshToken) {
        if (reqGeneration === undefined || reqGeneration === authGeneration) {
          endSession(reqGeneration ?? authGeneration);
        }
        return Promise.reject(error);
      }

      const activeGen = reqGeneration ?? authGeneration;
      isRefreshing = true;
      try {
        // Use the configured API base (VITE_API_URL), bounded by REFRESH_TIMEOUT_MS and the session's AbortSignal.
        const res = await axios.post(
          `${api.defaults.baseURL}/auth/refresh`,
          { refresh_token: refreshToken },
          { timeout: REFRESH_TIMEOUT_MS, signal: sessionAbortController.signal }
        );

        // If the user logged out or switched accounts while the refresh was in flight, discard stale tokens.
        if (activeGen !== authGeneration) {
          const staleErr = Object.assign(new Error('Stale refresh response discarded'), {
            code: 'STALE_AUTH_GENERATION',
          });
          processQueue(staleErr, null, activeGen);
          return Promise.reject(staleErr);
        }

        const { access_token, refresh_token: newRefresh } = res.data;
        setTokens(access_token, newRefresh);
        setSessionSuspended(false);
        emitSessionEvent({ type: 'token_refreshed', accessToken: access_token, generation: activeGen });
        processQueue(null, access_token, activeGen);
        originalRequest.headers = originalRequest.headers || {};
        originalRequest.headers.Authorization = `Bearer ${access_token}`;
        return api(originalRequest);
      } catch (refreshErr) {
        const isCancelled = axios.isCancel(refreshErr) || refreshErr?.code === 'ERR_CANCELED';
        if (activeGen !== authGeneration || isCancelled) {
          processQueue(refreshErr, null, activeGen);
          return Promise.reject(refreshErr);
        }

        if (isDefinitiveRefreshRejection(refreshErr)) {
          processQueue(refreshErr, null, activeGen);
          endSession(activeGen);
          return Promise.reject(refreshErr);
        }

        // Temporary network/5xx failure: preserve local state and suspend protected actions for bounded recovery.
        const reason = refreshErr?.response?.status
          ? `Temporary server error (${refreshErr.response.status}) while refreshing your session. Protected actions are paused to protect unsaved work.`
          : 'Network connection interrupted while refreshing your session. Protected actions are paused to protect unsaved work.';
        setSessionSuspended(true, reason);
        processQueue(refreshErr, null, activeGen);
        return Promise.reject(refreshErr);
      } finally {
        isRefreshing = false;
      }
    }

    return Promise.reject(error);
  }
);

export default api;
