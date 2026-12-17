import { expect, it, vi } from 'vitest';
import { getLocalDateString } from '../utils/format';

it('uses the school date across midnight independently of the device zone', () => {
  try {
    vi.stubEnv('VITE_SCHOOL_TIMEZONE', 'Asia/Kolkata');
    expect(getLocalDateString('2026-12-17T18:29:59Z')).toBe('2026-12-17');
    expect(getLocalDateString('2026-12-17T18:30:00Z')).toBe('2026-12-18');
  } finally {
    vi.unstubAllEnvs();
  }
});
