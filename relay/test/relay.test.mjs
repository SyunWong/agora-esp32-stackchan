import test from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import vm from 'node:vm';
import {createRelay, LIMITS} from '../lib/relay.mjs';

const ORIGIN = 'https://ingress.example.test';
const KEY = 'synthetic_device_key_'.repeat(3);
const enc = new TextEncoder();
const paths = ['/device/poll', '/device/call', '/ai/start', '/ai/stop', '/ai/heartbeat'];
const json = (value = {call: null}, options = {}) => new Response(JSON.stringify(value),
  {headers: {'content-type': 'application/json'}, ...options});
function request(path = '/device/poll', {method = 'POST', body = '{}', headers = {}, signal} = {}) {
  const options = {method, headers: {...(method === 'POST' ?
    {'content-type': 'application/json', authorization: 'Bearer ' + KEY} : {}), ...headers}, signal};
  if (method !== 'GET' && method !== 'HEAD') { options.body = body; options.duplex = 'half'; }
  return new Request(ORIGIN + path, options);
}
function harness(result = () => json(), limits = LIMITS) {
  const calls = [];
  const handler = createRelay({upstreamOrigin: 'https://control.example.test', limits, fetchImpl: async (...args) => { calls.push(args); return result(...args); }});
  return {handler, calls};
}
async function fixed(response, status, code = 'service_unavailable') {
  assert.equal(response.status, status);
  assert.deepEqual(await response.json(), {error: code});
  assert.equal(response.headers.get('cache-control'), 'no-store');
}
const shortLimits = {...LIMITS, requestMs: 15, upstreamMs: 15, aiStartMs: 25};

test('public health is local and the real entry exports a Web handler', async () => {
  const {handler, calls} = harness();
  assert.deepEqual(await (await handler(request('/healthz', {method: 'GET'}))).json(),
    {ok: true, service: 'stackchan-device-ingress'});
  assert.equal(calls.length, 0);
  const previous = process.env.STACKCHAN_CONTROL_ORIGIN;
  try {
    process.env.STACKCHAN_CONTROL_ORIGIN = 'https://control.example.test';
    const {default: entry} = await import('../api/index.mjs');
    assert.equal((await entry.fetch(request('/healthz', {method: 'GET'}))).status, 200);
  } finally {
    if (previous === undefined) delete process.env.STACKCHAN_CONTROL_ORIGIN;
    else process.env.STACKCHAN_CONTROL_ORIGIN = previous;
  }
});

test('upstream health uses exactly one fixed credential-free GET and strips extra fields', async () => {
  const {handler, calls} = harness(() => json({ok: true, service: 'stackchan-cloud', extra: 'synthetic-private'}));
  const result = await handler(request('/upstream-health', {method: 'GET', headers: {cookie: 'synthetic-private'}}));
  assert.deepEqual(await result.json(), {ok: true, service: 'stackchan-upstream-health'});
  assert.equal(calls.length, 1);
  const [url, options] = calls[0];
  assert.equal(url, 'https://control.example.test/healthz');
  assert.equal(options.method, 'GET');
  assert.equal(options.headers.Authorization, undefined);
  assert.equal(options.headers.cookie, undefined);
  assert.equal(options.body, undefined);
});

test('upstream health accepts legitimate byte chunks from another JavaScript realm', async () => {
  const bytes = enc.encode(JSON.stringify({ok: true, service: 'stackchan-cloud'}));
  const foreign = vm.runInNewContext('Uint8Array.from(values)', {values: [...bytes]});
  assert.equal(foreign instanceof Uint8Array, false);
  const {handler} = harness(() => new Response(new ReadableStream({start(c) {
    c.enqueue(foreign); c.close();
  }}), {headers: {'content-type': 'application/json', 'content-length': String(bytes.byteLength)}}));
  const result = await handler(request('/upstream-health', {method: 'GET'}));
  assert.equal(result.status, 200);
  assert.deepEqual(await result.json(), {ok: true, service: 'stackchan-upstream-health'});
});

test('byte-like objects and non-byte views remain rejected', async () => {
  for (const value of [{byteLength: 0}, new DataView(new ArrayBuffer(8))]) {
    const {handler} = harness(() => new Response(new ReadableStream({start(c) {
      c.enqueue(value); c.close();
    }}), {headers: {'content-type': 'application/json'}}));
    await fixed(await handler(request()), 502);
  }
});

test('only public upstream-health failures expose fixed numeric stage and status', async () => {
  const cases = [
    [1, null, () => { throw new Error('synthetic-private-url-header-body'); }],
    [2, 403, () => new Response('synthetic-private-body', {status: 403})],
    [3, 200, () => new Response('synthetic-private-body')],
    [4, 200, () => json({}, {headers: {'content-type': 'application/json', 'content-length': '65537'}})],
    [5, 200, () => new Response(new ReadableStream({start(c) { c.error(new Error('synthetic-private-body')); }}),
      {headers: {'content-type': 'application/json'}})],
    [6, 200, () => new Response('{synthetic-private-body', {headers: {'content-type': 'application/json'}})],
    [7, 200, () => json({ok: true, service: 'synthetic-private-service'})],
  ];
  for (const [stage, status, responseFactory] of cases) {
    const {handler, calls} = harness(responseFactory);
    const response = await handler(request('/upstream-health', {method: 'GET'}));
    assert.equal(response.status, 502);
    assert.deepEqual(await response.json(), {error: 'service_unavailable', probe_stage: stage, upstream_status: status});
    assert.equal(calls.length, 1);
  }
});

test('public upstream-health timeout reports only fixed stage and numeric-or-null status', async () => {
  const {handler} = harness(() => new Promise(() => {}), shortLimits);
  const response = await handler(request('/upstream-health', {method: 'GET'}));
  assert.equal(response.status, 504);
  assert.deepEqual(await response.json(), {error: 'service_unavailable', probe_stage: 1, upstream_status: null});
});

test('five device paths forward raw JSON and only explicit transport headers', async () => {
  for (const path of paths) {
    const {handler, calls} = harness();
    const body = '{ "url":"https://evil.example/", "x": 1 }';
    assert.equal((await handler(request(path, {body, headers: {cookie: 'hidden',
      'x-forwarded-host': 'evil.example', 'x-target-url': 'https://evil.example/'}}))).status, 200);
    assert.equal(calls.length, 1);
    const [url, options] = calls[0];
    assert.equal(url, 'https://control.example.test' + path);
    assert.equal(options.method, 'POST');
    assert.equal(options.redirect, 'manual');
    assert.equal(options.cache, 'no-store');
    assert.equal(new TextDecoder().decode(options.body), body);
    assert.equal(options.headers.Authorization, 'Bearer ' + KEY);
    assert.deepEqual(Object.keys(options.headers).sort(),
      ['Accept', 'Accept-Encoding', 'Authorization', 'Content-Type', 'User-Agent']);
  }
});

test('query, caller paths, API aliases and non-exact methods never reach upstream', async () => {
  for (const [path, method] of [['/device/poll?x=1', 'POST'], ['/device/poll?', 'POST'],
    ['/healthz?url=https://evil.example', 'GET'], ['/calls', 'POST'], ['/status', 'GET'],
    ['/auth/session', 'POST'], ['/api/index', 'POST'], ['/ai/%73tart', 'POST'],
    ['/device/poll/', 'POST'], ['/device/poll', 'GET'], ['/healthz', 'HEAD'],
    ['/healthz', 'POST'], ['/healthz', 'OPTIONS']]) {
    const {handler, calls} = harness();
    await fixed(await handler(request(path, {method})), 404, 'not_found');
    assert.equal(calls.length, 0);
  }
});

test('Origin and all Sec-Fetch headers are rejected even when empty', async () => {
  for (const headers of [{origin: ''}, {origin: ORIGIN}, {'sec-fetch-site': 'none'},
    {'sec-fetch-mode': ''}, {'sec-fetch-dest': 'empty'}]) {
    const {handler, calls} = harness();
    await fixed(await handler(request('/device/poll', {headers})), 403, 'forbidden');
    assert.equal(calls.length, 0);
  }
});

test('bearer syntax is required and probes refuse credentials', async () => {
  for (const authorization of ['', 'Basic test', 'Bearer short', 'Bearer x y', 'Bearer ' + 'x'.repeat(513)]) {
    const {handler, calls} = harness();
    await fixed(await handler(request('/device/poll', {headers: {authorization}})), 403, 'forbidden');
    assert.equal(calls.length, 0);
  }
  const {handler, calls} = harness();
  await fixed(await handler(request('/upstream-health', {method: 'GET', headers: {authorization: 'Bearer ' + KEY}})), 400, 'invalid_request');
  assert.equal(calls.length, 0);
});

test('JSON content type and unencoded bounded framing are mandatory', async () => {
  for (const headers of [{'content-type': 'text/plain'}, {'content-encoding': 'gzip'}, {'transfer-encoding': 'chunked'}]) {
    const {handler, calls} = harness();
    await fixed(await handler(request('/device/poll', {headers})), 415, 'json_required');
    assert.equal(calls.length, 0);
  }
});

test('request body permits 256 bytes and rejects 257, length mismatch and oversized declaration', async () => {
  const valid = JSON.stringify({x: 'x'.repeat(248)});
  assert.equal(enc.encode(valid).byteLength, 256);
  const {handler, calls} = harness();
  assert.equal((await handler(request('/device/poll', {body: valid}))).status, 200);
  assert.equal((await handler(request('/device/poll', {body: valid + ' '}))).status, 413);
  await fixed(await handler(request('/device/poll', {headers: {'content-length': '1'}})), 400, 'invalid_request');
  assert.equal((await handler(request('/device/poll', {headers: {'content-length': '257'}}))).status, 413);
  assert.equal(calls.length, 1);
});

test('streamed oversized request is canceled before any upstream request', async () => {
  let canceled = false;
  const stream = new ReadableStream({start(c) { c.enqueue(enc.encode(' '.repeat(200))); c.enqueue(enc.encode(' '.repeat(57))); },
    cancel() { canceled = true; }});
  const {handler, calls} = harness();
  assert.equal((await handler(request('/device/poll', {body: stream}))).status, 413);
  assert.equal(canceled, true);
  assert.equal(calls.length, 0);
});

test('malformed JSON, invalid UTF-8 and non-object JSON are rejected locally', async () => {
  const {handler, calls} = harness();
  for (const body of ['', '{', 'null', '[]', '1', new Uint8Array([255])]) {
    await fixed(await handler(request('/device/poll', {body})), 400, 'invalid_request');
  }
  assert.equal(calls.length, 0);
});

test('successful grant bytes survive intact and no upstream response headers leak', async () => {
  const body = JSON.stringify({session_id: 'synthetic', whip_url: 'https://media.example/?duplex=true',
    whip_token: 'synthetic-token'.repeat(300)});
  const {handler} = harness(() => new Response(body, {headers: {'content-type': 'application/json',
    'set-cookie': 'synthetic-private', 'x-upstream-secret': 'synthetic-private'}}));
  const response = await handler(request('/ai/start'));
  assert.equal(response.status, 200);
  assert.equal(await response.text(), body);
  assert.equal(response.headers.has('set-cookie'), false);
  assert.equal(response.headers.has('x-upstream-secret'), false);
});

test('upstream declared and streamed size bounds cancel without partial success', async () => {
  for (const declared of [true, false]) {
    let canceled = false;
    const stream = new ReadableStream({start(c) { if (!declared) c.enqueue(new Uint8Array(LIMITS.responseBytes + 1)); },
      cancel() { canceled = true; }});
    const headers = {'content-type': 'application/json'};
    if (declared) headers['content-length'] = String(LIMITS.responseBytes + 1);
    const {handler} = harness(() => new Response(stream, {headers}));
    await fixed(await handler(request()), 502);
    assert.equal(canceled, true);
  }
});

test('redirect is never followed and response is canceled', async () => {
  let canceled = false;
  const {handler, calls} = harness(() => new Response(new ReadableStream({cancel() { canceled = true; }}),
    {status: 307, headers: {location: 'https://evil.example/?secret=synthetic'}}));
  await fixed(await handler(request()), 502);
  assert.equal(calls.length, 1);
  assert.equal(calls[0][1].redirect, 'manual');
  assert.equal(canceled, true);
});

test('non-JSON, malformed, truncated, array and unknown upstream errors fail closed', async () => {
  for (const response of [new Response('private detail'), new Response('{', {headers: {'content-type': 'application/json'}}),
    json([]), json({x: 1}, {headers: {'content-type': 'application/json', 'content-length': '20'}}),
    json({error: 'synthetic-private'}, {status: 503, headers: {'content-type': 'application/json'}}),
    json({error: 'synthetic-private'})]) {
    const {handler} = harness(() => response);
    await fixed(await handler(request()), 502);
  }
});

test('known control errors preserve status and cleanup semantics but drop details', async () => {
  const {handler} = harness(() => json({error: 'cleanup_pending', detail: 'synthetic-private'},
    {status: 409, headers: {'content-type': 'application/json', 'retry-after': 'synthetic-private'}}));
  const response = await handler(request());
  await fixed(response, 409, 'cleanup_pending');
  assert.equal(response.headers.has('retry-after'), false);
});

test('existing state-machine fixed error codes retain their protocol status', async () => {
  const files = ['service/stackchan_ai.py', 'service/stackchan_calls.py', 'cloud/api.py'];
  const codes = new Set();
  for (const file of files) {
    const source = await readFile(new URL('../../' + file, import.meta.url), 'utf8');
    for (const match of source.matchAll(/SessionError\('([a-z_]+)'/g)) codes.add(match[1]);
  }
  assert.ok(codes.has('request_already_ended'));
  for (const code of codes) {
    const {handler} = harness(() => json({error: code, detail: 'synthetic-private'},
      {status: 409, headers: {'content-type': 'application/json'}}));
    await fixed(await handler(request('/device/call')), 409, code);
  }
});

test('network rejection has no retry, no exception detail and no application logging', async () => {
  const logs = [];
  const saved = [console.log, console.warn, console.error];
  [console.log, console.warn, console.error] = [() => logs.push(1), () => logs.push(1), () => logs.push(1)];
  try {
    const {handler, calls} = harness(() => { throw new Error('synthetic-private-header-and-body'); });
    await fixed(await handler(request()), 502);
    assert.equal(calls.length, 1);
    assert.deepEqual(logs, []);
  } finally { [console.log, console.warn, console.error] = saved; }
});

test('upstream timeout aborts fetch even if the transport promise ignores abort', async () => {
  const {handler, calls} = harness(() => new Promise(() => {}), shortLimits);
  await fixed(await handler(request()), 504);
  assert.equal(calls.length, 1);
  assert.equal(calls[0][1].signal.aborted, true);
});

test('upstream stalled body deadline includes stream reads and does not await hanging cancel', async () => {
  let canceled = false;
  const stream = new ReadableStream({cancel() { canceled = true; return new Promise(() => {}); }});
  const {handler} = harness(() => new Response(stream, {headers: {'content-type': 'application/json'}}), shortLimits);
  await fixed(await handler(request()), 504);
  assert.equal(canceled, true);
});

test('slow inbound stream and already-aborted client never start upstream work', async () => {
  let canceled = false;
  const {handler, calls} = harness(() => json(), shortLimits);
  await fixed(await handler(request('/device/poll', {body: new ReadableStream({cancel() { canceled = true; }})})), 504);
  assert.equal(canceled, true);
  const controller = new AbortController();
  controller.abort();
  await fixed(await handler(request('/device/poll', {signal: controller.signal})), 504);
  assert.equal(calls.length, 0);
});

test('pre-aborted request consumes a stream promise that rejects on a later microtask', async () => {
  const controller = new AbortController();
  controller.abort();
  const body = new ReadableStream({start(c) {
    queueMicrotask(() => c.error(new Error('synthetic-private-stream-failure')));
  }});
  const {handler, calls} = harness();
  await fixed(await handler(request('/device/poll', {body, signal: controller.signal})), 504);
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(calls.length, 0);
});

test('empty-chunk stream cannot starve timers indefinitely', async () => {
  let canceled = false;
  const {handler, calls} = harness();
  const body = new ReadableStream({pull(c) { c.enqueue(new Uint8Array()); }, cancel() { canceled = true; }});
  assert.equal((await handler(request('/device/poll', {body}))).status, 413);
  assert.equal(canceled, true);
  assert.equal(calls.length, 0);
});

test('deployment config is one Node function in one region with bounded duration', async () => {
  const config = JSON.parse(await readFile(new URL('../vercel.json', import.meta.url), 'utf8'));
  const pkg = JSON.parse(await readFile(new URL('../package.json', import.meta.url), 'utf8'));
  assert.deepEqual(config.regions, ['hkg1']);
  assert.equal(config.functions['api/index.mjs'].maxDuration, 35);
  assert.deepEqual(config.rewrites, [{source: '/(.*)', destination: '/api/index'}]);
  assert.equal(pkg.engines.node, '22.x');
  assert.equal(pkg.dependencies, undefined);
  assert.equal(LIMITS.upstreamMs, 15000);
  assert.equal(LIMITS.aiStartMs, 25000);
});

test('upstream must be one canonical HTTPS origin', () => {
  for (const upstreamOrigin of [undefined, '', 'http://control.example.test',
    'https://user@control.example.test', 'https://control.example.test/path',
    'https://control.example.test/?', 'https://control.example.test/#']) {
    assert.throws(() => createRelay({upstreamOrigin}), /STACKCHAN_CONTROL_ORIGIN/);
  }
});
