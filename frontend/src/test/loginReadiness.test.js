import { afterEach, describe, expect, it, vi } from 'vitest';
import { loginHealthUrl, waitForLoginService } from '../api/loginReadiness';

const health = 'https://school-api.example/health';

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe('hosted login readiness', () => {
  it('checks only remote APIs and supports an API path prefix', () => {
    expect(loginHealthUrl('/api/v1')).toBeNull();
    expect(loginHealthUrl('https://school-api.example/api/v1/')).toBe(health);
    expect(loginHealthUrl('https://school-api.example/edwise/api/v1')).toBe('https://school-api.example/edwise/health');
  });

  it('waits past a browser network error and a hosting loading page', async () => {
    vi.useFakeTimers();
    const fetch = vi.fn()
      .mockRejectedValueOnce(new TypeError('Failed to fetch'))
      .mockResolvedValueOnce(new Response('<html>Starting</html>'))
      .mockResolvedValueOnce(Response.json({ status: 'ok' }));
    vi.stubGlobal('fetch', fetch);

    const readiness = waitForLoginService(health, new AbortController().signal);
    await vi.advanceTimersByTimeAsync(5000);

    await expect(readiness).resolves.toBe(true);
    expect(fetch).toHaveBeenCalledTimes(3);
    expect(fetch).toHaveBeenLastCalledWith(health, expect.objectContaining({ cache: 'no-store' }));
  });

  it('does not probe after the sign-in form has been left', async () => {
    const controller = new AbortController();
    const fetch = vi.fn();
    vi.stubGlobal('fetch', fetch);
    controller.abort();

    await expect(waitForLoginService(health, controller.signal)).resolves.toBe(false);
    expect(fetch).not.toHaveBeenCalled();
  });
});
