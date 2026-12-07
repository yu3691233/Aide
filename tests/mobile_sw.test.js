'use strict';

const { test } = require('node:test');
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { resolve } = require('node:path');
const vm = require('node:vm');

function worker(overrides = {}) {
  const handlers = {};
  const writes = [];
  const removed = [];
  const origin = 'https://bridge.example';
  const context = {
    URL, Set, Promise, Response,
    self: { location: { origin }, clients: { claim: async () => {} },
      addEventListener: (type, callback) => { handlers[type] = callback; } },
    fetch: async () => new Response('fresh shell'),
    caches: {
      open: async () => ({ addAll: async () => {}, put: async (key) => { writes.push(key); } }),
      match: async () => new Response('offline shell'),
      keys: async () => ['aidelink-mobile-shell-old', 'other-app-cache', 'aidelink-mobile-shell-v1', 'aidelink-mobile-shell-v2', 'aidelink-mobile-shell-v3', 'aidelink-mobile-shell-v4', 'aidelink-mobile-shell-v5', 'aidelink-mobile-shell-v6', 'aidelink-mobile-shell-v7'],
      delete: async (key) => { removed.push(key); },
    },
    ...overrides,
  };
  vm.runInNewContext(readFileSync(resolve(__dirname, '../server/static/mobile/sw.js'), 'utf8'), context);
  function fetchEvent(path, method = 'GET', requestOrigin = origin) {
    let result;
    handlers.fetch({ request: { url: requestOrigin + path, method }, respondWith: (value) => { result = value; } });
    return result;
  }
  return { context, handlers, writes, removed, fetchEvent };
}

test('API reads, screenshots, uploads, and writes never enter the shell cache', () => {
  const harness = worker();
  for (const path of ['/history', '/api/tasks', '/api/mobile/opencode/sessions', '/screen/status', '/screen/wake', '/screenshot/crop', '/uploads/file.png', '/send', '/mobile/api']) {
    assert.equal(harness.fetchEvent(path), undefined, path);
  }
  assert.equal(harness.fetchEvent('/mobile/', 'POST'), undefined);
  assert.equal(harness.fetchEvent('/mobile/', 'GET', 'https://other.example'), undefined);
});

test('offline navigation returns the shell, leaving data reads to report failure', async () => {
  const harness = worker({ fetch: async () => { throw new Error('offline'); } });
  const response = await harness.fetchEvent('/mobile/');
  assert.equal(await response.text(), 'offline shell');
  assert.equal(harness.fetchEvent('/api/tasks'), undefined);
});

test('successful shell refresh survives a cache quota error', async () => {
  const harness = worker();
  harness.context.caches.open = async () => ({ put: async () => { throw new Error('quota'); } });
  assert.equal(await (await harness.fetchEvent('/mobile/')).text(), 'fresh shell');
});

test('successful shell refresh survives unavailable cache storage', async () => {
  const harness = worker();
  harness.context.caches.open = async () => { throw new Error('storage unavailable'); };
  assert.equal(await (await harness.fetchEvent('/mobile/')).text(), 'fresh shell');
});

test('redirects and server errors are never cached as an installed shell', async () => {
  const harness = worker({ fetch: async () => new Response('unavailable', { status: 503 }) });
  assert.equal((await harness.fetchEvent('/mobile/')).status, 503);
  assert.equal(harness.writes.length, 0);
});

test('activation cleans only previous AideLink mobile cache versions', async () => {
  const harness = worker();
  let completion;
  harness.handlers.activate({ waitUntil: (value) => { completion = value; } });
  await completion;
  assert.deepEqual(harness.removed, ['aidelink-mobile-shell-old', 'aidelink-mobile-shell-v1', 'aidelink-mobile-shell-v2', 'aidelink-mobile-shell-v3', 'aidelink-mobile-shell-v4', 'aidelink-mobile-shell-v5', 'aidelink-mobile-shell-v6', 'aidelink-mobile-shell-v7']);
});
