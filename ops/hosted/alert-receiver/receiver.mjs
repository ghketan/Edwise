import { createHash, timingSafeEqual } from 'node:crypto';

const MAX_BYTES = 64 * 1024;
const ENVIRONMENT = 'edwise-synthetic-staging';
const ALERT_NAMES = new Set([
  'EdwiseUnavailable',
  'EdwiseServerErrors',
  'EdwiseSaveOrExportFailures',
  'EdwiseSlowResponses',
  'EdwisePoolWait',
  'EdwiseDatabasePoolPressure',
  'EdwiseBackupOverdue',
]);
const STATES = new Set(['firing', 'resolved']);

function response(status) {
  return new Response(null, { status, headers: { 'Cache-Control': 'no-store' } });
}

function authorized(header, secret) {
  if (typeof secret !== 'string' || secret.length < 32 || header === null) return false;
  const digest = (input) => createHash('sha256').update(input).digest();
  return timingSafeEqual(digest(header), digest(`Bearer ${secret}`));
}

async function readBody(request) {
  const reader = request.body?.getReader();
  if (!reader) return null;
  const decoder = new TextDecoder('utf-8', { fatal: true });
  let count = 0;
  let text = '';
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) return JSON.parse(text + decoder.decode());
      count += value.byteLength;
      if (count > MAX_BYTES) {
        await reader.cancel();
        return undefined;
      }
      text += decoder.decode(value, { stream: true });
    }
  } finally {
    reader.releaseLock();
  }
}

function normalizedTime(value) {
  return typeof value === 'string' && Number.isFinite(Date.parse(value))
    ? new Date(value).toISOString()
    : null;
}

function toEvent(alert) {
  const name = alert?.labels?.alertname;
  const status = alert?.status;
  const startsAt = normalizedTime(alert?.startsAt);
  const endsAt = status === 'resolved' ? normalizedTime(alert?.endsAt) : null;
  if (alert?.labels?.edwise_environment !== ENVIRONMENT || !ALERT_NAMES.has(name) ||
      !STATES.has(status) || !startsAt || (status === 'resolved' && (!endsAt || endsAt < startsAt))) {
    return null;
  }
  return { event: 'edwise_staging_alert', environment: ENVIRONMENT, name, status, startsAt, endsAt };
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (url.pathname !== '/alerts' || url.search) return response(404);
    if (request.method !== 'POST') return response(405);
    if (!authorized(request.headers.get('Authorization'), env.ALERT_RECEIVER_TOKEN)) return response(401);
    if (request.headers.get('Content-Type')?.split(';')[0].trim().toLowerCase() !== 'application/json') {
      return response(415);
    }
    if (Number(request.headers.get('Content-Length')) > MAX_BYTES) return response(413);

    let payload;
    try {
      payload = await readBody(request);
    } catch {
      return response(400);
    }
    if (payload === undefined) return response(413);
    if (!Array.isArray(payload?.alerts) || payload.alerts.length < 1 || payload.alerts.length > 100) {
      return response(400);
    }
    const events = payload.alerts.map(toEvent);
    if (events.some((event) => event === null)) return response(400);
    for (const event of events) console.log(event);
    return response(204);
  },
};
