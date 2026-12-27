export const STARTUP_TIMEOUT_MS = 75000;
const STARTUP_RETRY_MS = 2500;

export function loginHealthUrl(apiBase) {
  if (!/^https?:\/\//i.test(apiBase || '')) return null;
  const url = new URL(apiBase);
  url.pathname = `${url.pathname.replace(/\/api\/v1\/?$/, '').replace(/\/$/, '')}/health`;
  url.search = '';
  url.hash = '';
  return url.href;
}

export async function probeLoginService(url, signal) {
  try {
    const response = await fetch(url, {
      headers: { Accept: 'application/json' },
      cache: 'no-store',
      signal,
    });
    return response.ok && (await response.json()).status === 'ok';
  } catch {
    return false;
  }
}

export async function waitForLoginService(url, signal) {
  const budget = AbortSignal.any([signal, AbortSignal.timeout(STARTUP_TIMEOUT_MS)]);
  while (!budget.aborted) {
    if (await probeLoginService(url, budget)) return true;
    if (!budget.aborted) await new Promise(resolve => setTimeout(resolve, STARTUP_RETRY_MS));
  }
  return false;
}
