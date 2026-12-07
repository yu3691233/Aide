'use strict';
const {test} = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
const {resolve} = require('node:path');

function browser(origin = 'http://bridge.example:5000', store = new Map()) {
  const elements = new Map();
  const listeners = {};
  const requests = [];
  const replies = [];
  const events = [];
  const timers = new Map();
  let sequence = 0;
  const context = {
    location: {origin}, AbortController, Event, Uint8Array,
    crypto: {getRandomValues(bytes) { bytes.fill(++sequence); return bytes; }},
    localStorage: {getItem: key => store.get(key), setItem: (key, value) => store.set(key, value), removeItem: key => store.delete(key)},
    document: {hidden: false, addEventListener: (name, handler) => { listeners[name] = handler; },
      getElementById(id) {
        if (!elements.has(id)) elements.set(id, {hidden: true, value: '手机浏览器', focus() {}});
        return elements.get(id);
      }},
    window: {dispatchEvent(event) { events.push(event.type); }},
    setTimeout(handler) { const id = ++sequence; timers.set(id, handler); return id; },
    clearTimeout(id) { timers.delete(id); },
    async fetch(url, options) {
      requests.push({url, options});
      const reply = replies.shift();
      if (!reply) throw new Error('Unexpected request: ' + url);
      return {status: reply.status, ok: reply.status >= 200 && reply.status < 300, json: async () => reply.body};
    },
  };
  vm.runInNewContext(fs.readFileSync(resolve(__dirname, '../server/static/mobile/mobile-pairing.js'), 'utf8'), context);
  const tick = () => new Promise(setImmediate);
  return {context, elements, requests, replies, events, store, tick};
}

test('401 prompt waits for a user action and does not replay a task after approval', async () => {
  const b = browser();
  b.context.window.AideLinkPairing.requireApproval();
  assert.equal(b.requests.length, 0);
  b.replies.push({status: 202, body: {status: 'pending', request_id: 'req1'}});
  b.elements.get('btn-request-pairing').onclick();
  await b.tick();
  const first = JSON.parse(b.requests[0].options.body);
  assert.match(first.client_secret, /^[a-f0-9]{64}$/);
  assert.equal(first.request_id, '');
  b.replies.push({status: 200, body: {status: 'paired', token: 'http-only-cookie-token'}}, {status: 200, body: {projects: []}});
  b.elements.get('btn-request-pairing').onclick();
  await b.tick();
  assert.deepEqual(b.requests.map(request => request.url), ['/api/pair', '/api/pair', '/api/projects']);
  assert.equal(JSON.parse(b.requests[1].options.body).client_secret, first.client_secret);
  assert.equal(JSON.parse(b.requests[1].options.body).request_id, 'req1');
  assert.deepEqual(b.events, ['aidelink:paired']);
  assert.equal(b.store.size, 0, 'No token or completed pending secret remains in browser storage');
});

test('changing server origin cannot reuse another computer pending secret or request', async () => {
  const store = new Map([['aidelink_pair_request:http://other.example:5000', JSON.stringify({client_secret: 'a'.repeat(64), request_id: 'other-request'})]]);
  const b = browser('http://bridge.example:5000', store);
  b.context.window.AideLinkPairing.requireApproval();
  assert.equal(b.requests.length, 0);
  b.replies.push({status: 202, body: {request_id: 'new-request'}});
  b.elements.get('btn-request-pairing').onclick();
  await b.tick();
  const request = JSON.parse(b.requests[0].options.body);
  assert.equal(request.request_id, '');
  assert.notEqual(request.client_secret, 'a'.repeat(64));
  assert.ok(store.has('aidelink_pair_request:http://other.example:5000'));
});

test('expired approval stops polling and requires a new user request', async () => {
  const b = browser();
  b.context.window.AideLinkPairing.requireApproval();
  b.replies.push({status: 404, body: {message: 'expired'}});
  b.elements.get('btn-request-pairing').onclick();
  await b.tick();
  assert.equal(b.store.size, 0);
  assert.equal(b.requests.length, 1);
  assert.equal(b.elements.get('btn-request-pairing').textContent, '重新申请配对');
});
