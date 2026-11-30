const DEVICE_PATHS = new Set(['/device/poll', '/device/call', '/ai/start', '/ai/stop', '/ai/heartbeat']);
const SAFE_ERRORS = new Set([
  'cleanup_pending', 'forbidden', 'service_unavailable', 'service_not_enabled',
  'rate_limited', 'invalid_request', 'session_busy', 'session_not_active',
  'session_expired', 'request_already_stopped', 'human_call_in_progress',
  'call_not_current', 'call_not_accepted', 'call_not_connecting',
  'json_required', 'method_not_allowed', 'not_found',
  'agent_start_failed', 'invalid_recovery_journal', 'invalid_request_id',
  'invalid_session_id', 'invalid_session_identifier', 'one_session_identifier_required',
  'operation_pending', 'service_already_running', 'service_stopping', 'start_canceled',
  'unsupported_region', 'credential_failed', 'device_busy', 'device_offline',
  'invalid_caller_name', 'request_already_ended', 'too_many_calls',
]);
export const LIMITS = Object.freeze({requestBytes: 256, responseBytes: 65536,
  requestMs: 2000, upstreamMs: 15000, aiStartMs: 25000});
const SAFE_HEADERS = Object.freeze({'Content-Type': 'application/json',
  'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff',
  'Referrer-Policy': 'no-referrer'});

class Rejection extends Error {
  constructor(status, code = 'service_unavailable') {
    super(code);
    this.status = status;
    this.code = code;
  }
}

function reply(value, status = 200, extraHeaders = {}) {
  return new Response(JSON.stringify(value), {status, headers: {...SAFE_HEADERS, ...extraHeaders}});
}

function cancel(stream) {
  try { Promise.resolve(stream?.cancel()).catch(() => {}); } catch {}
}

function deadline(milliseconds, parent) {
  const controller = new AbortController();
  const abort = () => controller.abort();
  const timer = setTimeout(abort, milliseconds);
  if (parent?.aborted) abort();
  else parent?.addEventListener('abort', abort, {once: true});
  return {signal: controller.signal, close() {
    clearTimeout(timer);
    parent?.removeEventListener('abort', abort);
  }};
}

async function beforeDeadline(promise, signal) {
  if (signal.aborted) {
    Promise.resolve(promise).catch(() => {});
    throw new Rejection(504);
  }
  let abort;
  try {
    return await Promise.race([promise, new Promise((_, reject) => {
      abort = () => reject(new Rejection(504));
      signal.addEventListener('abort', abort, {once: true});
      if (signal.aborted) abort();
    })]);
  } finally {
    if (abort) signal.removeEventListener('abort', abort);
  }
}

async function readBounded(stream, maximum, signal, overflowStatus) {
  if (!stream) return new Uint8Array();
  const reader = stream.getReader();
  let complete = false;
  try {
    const chunks = [];
    let length = 0;
    let reads = 0;
    for (;;) {
      const result = await beforeDeadline(reader.read(), signal);
      if (result.done) { complete = true; break; }
      const chunk = result.value;
      const byteView = ArrayBuffer.isView(chunk) && Object.prototype.toString.call(chunk) === '[object Uint8Array]';
      if (++reads > maximum + 1 || !byteView || chunk.byteLength > maximum - length) {
        throw new Rejection(overflowStatus, overflowStatus === 413 ? 'invalid_request' : 'service_unavailable');
      }
      length += chunk.byteLength;
      chunks.push(chunk);
    }
    const bytes = new Uint8Array(length);
    let offset = 0;
    for (const chunk of chunks) { bytes.set(chunk, offset); offset += chunk.byteLength; }
    return bytes;
  } finally {
    // Never wait for cancellation: a stalled/erroring stream cannot hold cleanup.
    if (!complete) cancel(reader);
    try { reader.releaseLock(); } catch {}
  }
}

function lengthHeader(headers, maximum, status) {
  const value = headers.get('content-length');
  if (value === null) return null;
  if (!/^(0|[1-9][0-9]*)$/.test(value) || value.length > 10) throw new Rejection(status);
  const size = Number(value);
  if (size > maximum) throw new Rejection(status);
  return size;
}

function jsonObject(bytes, status) {
  try {
    const value = JSON.parse(new TextDecoder('utf-8', {fatal: true}).decode(bytes));
    if (value && typeof value === 'object' && !Array.isArray(value)) return value;
  } catch {}
  throw new Rejection(status, status === 400 ? 'invalid_request' : 'service_unavailable');
}

function browserRequest(headers) {
  if (headers.has('origin')) return true;
  for (const name of headers.keys()) if (name.startsWith('sec-fetch-')) return true;
  return false;
}

async function outbound(upstream, fetchImpl, path, body, authorization, requestSignal, limits) {
  const timeout = deadline(path === '/ai/start' ? limits.aiStartMs : limits.upstreamMs, requestSignal);
  const healthProbe = path === '/healthz' && body === null;
  // Public no-key probe only: 1 fetch, 2 status, 3 type, 4 length,
  // 5 stream read, 6 JSON, 7 health shape. Never include external error text.
  let stage = 1;
  let upstreamStatus = null;
  let response;
  try {
    const headers = {Accept: 'application/json', 'Accept-Encoding': 'identity',
      'User-Agent': 'StackChan-Device-Ingress/1'};
    const options = {method: body === null ? 'GET' : 'POST', headers,
      redirect: 'manual', cache: 'no-store', signal: timeout.signal};
    if (body !== null) {
      headers.Authorization = authorization;
      headers['Content-Type'] = 'application/json';
      options.body = body;
    }
    // This destination is never derived from user headers, query or JSON fields.
    const pending = Promise.resolve(fetchImpl(upstream + path, options));
    pending.then(late => { if (timeout.signal.aborted) cancel(late.body); }, () => {});
    response = await beforeDeadline(pending, timeout.signal);
    stage = 2;
    upstreamStatus = Number.isInteger(response.status) && response.status >= 100 && response.status <= 599 ? response.status : null;
    if (upstreamStatus === null || response.status < 200 ||
        (healthProbe && response.status !== 200) ||
        (response.status >= 300 && response.status < 400)) throw new Rejection(502);
    stage = 3;
    if (response.headers.get('content-type')?.split(';', 1)[0].trim().toLowerCase() !== 'application/json') {
      throw new Rejection(502);
    }
    stage = 4;
    const encoded = response.headers.get('content-encoding');
    const declared = !encoded || encoded === 'identity' ? lengthHeader(response.headers, limits.responseBytes, 502) : null;
    stage = 5;
    const bytes = await readBounded(response.body, limits.responseBytes, timeout.signal, 502);
    stage = 4;
    if (declared !== null && declared !== bytes.byteLength) throw new Rejection(502);
    stage = 6;
    const value = jsonObject(bytes, 502);
    if (response.status !== 200) {
      if (!SAFE_ERRORS.has(value.error)) throw new Rejection(502);
      const retry = response.headers.get('retry-after');
      const retryHeaders = response.status === 429 && retry !== null && /^[0-9]{1,4}$/.test(retry) && Number(retry) <= 3600
        ? {'Retry-After': retry} : {};
      // Error details and unrelated fields never cross the relay boundary.
      return reply({error: value.error}, response.status, retryHeaders);
    }
    stage = 7;
    if (Object.hasOwn(value, 'error')) throw new Rejection(502);
    if (path === '/healthz') {
      if (value.ok !== true || value.service !== 'stackchan-cloud') throw new Rejection(502);
      return reply({ok: true, service: 'stackchan-upstream-health'});
    }
    // Preserve successful bounded JSON bytes, including token and WHIP URL fields.
    return new Response(bytes, {status: 200, headers: SAFE_HEADERS});
  } catch (error) {
    const failure = timeout.signal.aborted ? new Rejection(504) :
      (error instanceof Rejection ? error : new Rejection(502));
    if (healthProbe) {
      failure.probeStage = stage;
      failure.upstreamStatus = upstreamStatus;
    }
    throw failure;
  } finally {
    timeout.close();
    cancel(response?.body);
  }
}

// The deployment owner selects one HTTPS origin at startup.
export function createRelay({upstreamOrigin, fetchImpl = globalThis.fetch, limits = LIMITS} = {}) {
  let upstream;
  try {
    const url = new URL(upstreamOrigin);
    if (url.protocol !== 'https:' ||
        (upstreamOrigin !== url.origin && upstreamOrigin !== url.origin + '/')) throw new Error();
    upstream = url.origin;
  } catch {
    throw new Error('Set STACKCHAN_CONTROL_ORIGIN to the canonical HTTPS origin of your control Worker.');
  }
  return async request => {
    let input;
    try {
      const url = new URL(request.url);
      if (url.protocol !== 'https:' || url.username || url.password ||
          request.url.includes('?') || request.url.includes('#')) throw new Rejection(404, 'not_found');
      const path = url.pathname;
      if (browserRequest(request.headers)) throw new Rejection(403, 'forbidden');
      if (request.method === 'GET' && (path === '/healthz' || path === '/upstream-health')) {
        if (request.body !== null || request.headers.has('authorization') ||
            request.headers.has('transfer-encoding')) {
          throw new Rejection(400, 'invalid_request');
        }
        lengthHeader(request.headers, 0, 400);
        if (path === '/healthz') return reply({ok: true, service: 'stackchan-device-ingress'});
        return await outbound(upstream, fetchImpl, '/healthz', null, null, request.signal, limits);
      }
      if (request.method !== 'POST' || !DEVICE_PATHS.has(path)) throw new Rejection(404, 'not_found');
      const authorization = request.headers.get('authorization');
      if (!/^Bearer [A-Za-z0-9._~+/-]{32,512}={0,2}$/.test(authorization || '')) throw new Rejection(403, 'forbidden');
      if (request.headers.get('content-type')?.split(';', 1)[0].trim().toLowerCase() !== 'application/json' ||
          request.headers.has('transfer-encoding') ||
          ![null, 'identity'].includes(request.headers.get('content-encoding'))) throw new Rejection(415, 'json_required');
      const declared = lengthHeader(request.headers, limits.requestBytes, 413);
      input = deadline(limits.requestMs, request.signal);
      const body = await readBounded(request.body, limits.requestBytes, input.signal, 413);
      if (declared !== null && declared !== body.byteLength) throw new Rejection(400, 'invalid_request');
      jsonObject(body, 400);
      input.close();
      input = null;
      return await outbound(upstream, fetchImpl, path, body, authorization, request.signal, limits);
    } catch (error) {
      if (input?.signal.aborted) return reply({error: 'service_unavailable'}, 504);
      if (error instanceof Rejection) {
        const value = {error: error.code};
        if (Number.isInteger(error.probeStage) && error.probeStage >= 1 && error.probeStage <= 7) {
          value.probe_stage = error.probeStage;
          value.upstream_status = Number.isInteger(error.upstreamStatus) && error.upstreamStatus >= 100 && error.upstreamStatus <= 599
            ? error.upstreamStatus : null;
        }
        return reply(value, error.status);
      }
      return reply({error: 'service_unavailable'}, 502);
    } finally {
      input?.close();
      cancel(request.body);
    }
  };
}
