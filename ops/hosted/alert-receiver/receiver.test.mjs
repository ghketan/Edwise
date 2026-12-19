import assert from 'node:assert/strict';
import { randomBytes } from 'node:crypto';
import { test } from 'node:test';
import worker from './receiver.mjs';

const token = randomBytes(32).toString('hex');
const env = { ALERT_RECEIVER_TOKEN: token };
const webhook = 'https://receiver.example.invalid/alerts';

function alert(status, labels = {}) {
  return {
    status,
    labels: {
      alertname: 'EdwiseUnavailable',
      edwise_environment: 'edwise-synthetic-staging',
      instance: 'do not log this host',
      ...labels,
    },
    annotations: { summary: 'do not log this description' },
    startsAt: '2026-01-01T10:00:00Z',
    endsAt: '2026-01-01T10:01:00Z',
  };
}

function request(alerts, authorization = `Bearer ${token}`) {
  return new Request(webhook, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Authorization: authorization },
    body: JSON.stringify({ alerts }),
  });
}

test('records an authenticated firing and resolution with only selected fields', async (t) => {
  const log = t.mock.method(console, 'log', () => {});
  for (const status of ['firing', 'resolved']) {
    assert.equal((await worker.fetch(request([alert(status)]), env)).status, 204);
  }
  assert.deepEqual(log.mock.calls.map(({ arguments: args }) => args[0]), [
    {
      event: 'edwise_staging_alert', environment: 'edwise-synthetic-staging',
      name: 'EdwiseUnavailable', status: 'firing', startsAt: '2026-01-01T10:00:00.000Z', endsAt: null,
    },
    {
      event: 'edwise_staging_alert', environment: 'edwise-synthetic-staging',
      name: 'EdwiseUnavailable', status: 'resolved', startsAt: '2026-01-01T10:00:00.000Z',
      endsAt: '2026-01-01T10:01:00.000Z',
    },
  ]);
});

test('rejects missing credentials, a wrong token, and other environments', async (t) => {
  const log = t.mock.method(console, 'log', () => {});
  assert.equal((await worker.fetch(request([alert('firing')]), {})).status, 401);
  assert.equal((await worker.fetch(request([alert('firing')], 'Bearer invalid'), env)).status, 401);
  const mixed = [alert('firing'), alert('firing', { edwise_environment: 'production' })];
  assert.equal((await worker.fetch(request(mixed), env)).status, 400);
  assert.equal((await worker.fetch(new Request(webhook), env)).status, 405);
  assert.equal(log.mock.callCount(), 0);
});

test('rejects an oversized body even when Content-Length is absent', async (t) => {
  const log = t.mock.method(console, 'log', () => {});
  const req = request([alert('firing', { instance: 'x'.repeat(64 * 1024) })]);
  assert.equal(req.headers.has('Content-Length'), false);
  assert.equal((await worker.fetch(req, env)).status, 413);
  assert.equal(log.mock.callCount(), 0);
});
