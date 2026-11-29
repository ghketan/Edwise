// Central place for auth tokens. sessionStorage (cleared when the tab/browser closes) is used instead of
// localStorage so a shared school computer does not keep a signed-in session after the browser is closed.
// Tokens left in localStorage by older versions are migrated once, then removed.
const KEYS = ['access_token', 'refresh_token'];

function safe(fn, fallback = null) {
  try {
    return fn();
  } catch {
    return fallback;
  }
}

safe(() => {
  KEYS.forEach((k) => {
    const legacy = localStorage.getItem(k);
    if (legacy && !sessionStorage.getItem(k)) sessionStorage.setItem(k, legacy);
    localStorage.removeItem(k);
  });
});

export const getAccessToken = () => safe(() => sessionStorage.getItem('access_token'));
export const getRefreshToken = () => safe(() => sessionStorage.getItem('refresh_token'));

export const setTokens = (accessToken, refreshToken) =>
  safe(() => {
    if (accessToken) sessionStorage.setItem('access_token', accessToken);
    if (refreshToken) sessionStorage.setItem('refresh_token', refreshToken);
  });

export const clearTokens = () =>
  safe(() => {
    KEYS.forEach((k) => {
      sessionStorage.removeItem(k);
      localStorage.removeItem(k);
    });
  });
