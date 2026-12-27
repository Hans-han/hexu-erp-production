import { useEffect, useRef, useState, useCallback } from 'react';
import { beginWrite, scheduleRead, markStale, MINUTE } from './readCycle.js';

const TIMEOUT_MS = 25000;

const ERR_TIMEOUT = '请求超时，请重试';
const ERR_UNAVAILABLE = '服务暂不可用，请稍后重试';
const ERR_UNAUTHORIZED = '未登录或登录已过期';
const ERR_FORBIDDEN = '无权访问该数据';

const KNOWN_ERRORS = new Set([
  ERR_TIMEOUT,
  ERR_UNAVAILABLE,
  ERR_UNAUTHORIZED,
  ERR_FORBIDDEN,
]);

function createAbortError() {
  const err = new Error('请求已取消');
  err.name = 'AbortError';
  return err;
}

function normalizeApiPath(path) {
  if (typeof path !== 'string' || !path.startsWith('/api/')) return null;
  if (
    path.includes('//') ||
    path.includes('\\') ||
    path.includes('#') ||
    /[\u0000-\u001f\u007f]/.test(path) ||
    /%5c/i.test(path)
  ) {
    return null;
  }

  const base =
    typeof window !== 'undefined' && window.location && window.location.origin
      ? window.location.origin
      : 'http://localhost';

  let url;
  try {
    url = new URL(path, base);
  } catch {
    return null;
  }

  if (url.origin !== base || url.username || url.password || url.hash) return null;
  if (
    !url.pathname.startsWith('/api/') ||
    url.pathname.includes('//') ||
    url.pathname.includes('\\')
  ) {
    return null;
  }

  const normalized = `${url.pathname}${url.search}`;
  if (normalized.includes('//') || normalized.includes('\\')) return null;
  return normalized;
}

function notifyExpired() {
  if (typeof window !== 'undefined' && typeof window.dispatchEvent === 'function') {
    window.dispatchEvent(new CustomEvent('hexu:expired'));
  }
}

// Bind writes to the session which opened this tab. Never refresh the CSRF token
// silently on a write, as another tab may have switched accounts.
// Only concurrent reads share work. A write or session switch immediately
// detaches old requests. No API payload survives as a browser cache.
const pendingReads = new Map();
let sessionToken = '';
export function bindSession(token) {
  pendingReads.clear();
  sessionToken = typeof token === 'string' ? token : '';
}

const personal = new Set([
  '/api/local/auto-review','/api/local-archive','/api/local-book','/api/local-owner-review','/api/local-price-book','/api/local-distribution','/api/agent/chat','/api/agent/file','/api/agent/key',
  '/api/products/list','/api/products/detail','/api/products/catalog','/api/products/asset',
  '/api/products/notes','/api/products/drafts','/api/products/links','/api/products/assets',
  '/api/agency-statements','/api/finance-control','/api/trade/stock-plan','/api/staff','/api/staff/credentials','/api/staff/status','/api/staff/modules','/api/staff/ad-scope','/api/sales-desk','/api/collection-desk','/api/ad-monitor','/api/report-delivery','/api/assistant', '/api/employee/feishu', '/api/employee/feishu/send']);
const writes = new Set([...personal, '/api/ads/profit-preview', '/api/stock-refresh', '/api/logout', '/api/rebate-contracts', '/api/trade/groups', '/api/trade/items', '/api/trade/window']);
export async function post(path, body, {signal} = {}) {
  if (!writes.has(path) || !sessionToken) throw new Error('请刷新页面，重新确认账号和权限');
  // Read-only focus queries must not invalidate unrelated in-flight dashboards.
  if (path==='/api/agent/chat' && (body?.usage==='report'||['queue','detail','list','tick'].includes(body?.focus))) return request(path,{body,signal});
  pendingReads.clear();
  const finish = beginWrite();
  try { return await request(path, { body, signal }); }
  finally { pendingReads.clear(); finish(); }
}

export async function api(path, { signal } = {}) {
  return request(path, { signal });
}

async function request(path, { signal, body }) {
  const write = body !== undefined;
  const safePath = normalizeApiPath(path);
  if (!safePath) {
    throw new Error(ERR_UNAVAILABLE);
  }

  const employee = personal.has(safePath.split('?')[0]);
  if (employee && !sessionToken) throw new Error(ERR_UNAUTHORIZED);
  if (signal?.aborted) {
    throw createAbortError();
  }

  const controller = new AbortController();
  let timedOut = false;

  const onCallerAbort = () => {
    controller.abort();
  };

  if (signal) {
    signal.addEventListener('abort', onCallerAbort, { once: true });
  }

  const timer = setTimeout(() => {
    timedOut = true;
    controller.abort();
  }, ['wechat_parse','wechat_ocr'].includes(body?.action) ? 70000 : body?.confirm_analysis || ['/api/agent/chat','/api/agent/file','/api/agent/key'].includes(safePath) ? 45000 : TIMEOUT_MS);

  try {
    let response;
    try {
      response = await fetch(safePath, {
        method: write ? 'POST' : 'GET',
        body: write ? JSON.stringify(body) : undefined,
        credentials: 'same-origin',
        cache: 'no-store',
        redirect: 'error',
        headers: {
          Accept: 'application/json',
          ...(write ? {'Content-Type':'application/json'} : {}),
          ...(write || employee ? {'X-CSRF-Token':sessionToken} : {}),
        },
        signal: controller.signal,
      });
    } catch {
      if (signal?.aborted) throw createAbortError();
      if (body?.confirm_analysis || body?.action === "wechat_parse" && body?.consent) throw new Error('未能确认模型响应，请先核对服务商用量，避免重复计费。');
      if (write && !['/api/assistant','/api/agent/chat','/api/agent/file'].includes(safePath)) throw new Error('提交结果未知，请刷新后核对记录，切勿重复提交');
      if (timedOut) throw new Error(ERR_TIMEOUT);
      throw new Error(ERR_UNAVAILABLE);
    }

    if (response.redirected || response.type === 'opaqueredirect') {
      throw new Error(ERR_UNAVAILABLE);
    }

    if (response.status === 401) {
      notifyExpired();
      throw Object.assign(new Error(ERR_UNAUTHORIZED), {status:401});
    }

    if ((write || employee) && !response.ok && ([400, 403, 404, 409, 422].includes(response.status) || employee)) {
      const failure = await response.json().catch(() => null);
      const error = typeof failure?.error === 'string' ? failure.error : '';
      const detail = error && safePath!=='/api/agent/key' && ![body?.api_key,body?.app_secret,body?.base64].some(key=>key&&error.includes(key))
        ? error.slice(0,240) : response.status===403 ? ERR_FORBIDDEN : ERR_UNAVAILABLE;
      throw Object.assign(new Error(detail), {status:response.status});
    }
    if (write && !response.ok) throw new Error('未能确认提交结果，请刷新后核对记录');
    if (response.status === 403) {
      throw Object.assign(new Error(ERR_FORBIDDEN), {status:403});
    }

    if (response.status === 408 || response.status === 504) {
      throw new Error(ERR_TIMEOUT);
    }

    if (!response.ok) {
      throw new Error(ERR_UNAVAILABLE);
    }

    let json;
    try {
      json = await response.json();
    } catch {
      if (signal?.aborted) throw createAbortError();
      if (body?.confirm_analysis || body?.action === "wechat_parse" && body?.consent) throw new Error('未能确认模型响应，请先核对服务商用量，避免重复计费。');
      if (write && !['/api/assistant','/api/agent/chat','/api/agent/file'].includes(safePath)) throw new Error('提交结果未知，请刷新后核对记录，切勿重复提交');
      if (timedOut) throw new Error(ERR_TIMEOUT);
      throw new Error(ERR_UNAVAILABLE);
    }

    if (signal?.aborted) {
      throw createAbortError();
    }

    if (json === null || typeof json !== 'object' || Array.isArray(json)) {
      throw new Error(ERR_UNAVAILABLE);
    }

    return json;
  } finally {
    clearTimeout(timer);
    if (signal) {
      signal.removeEventListener('abort', onCallerAbort);
    }
  }
}


function readOnce(key, path, signal) {
  let entry = pendingReads.get(key);
  if (!entry) {
    const controller = new AbortController();
    entry = {controller, readers:0};
    pendingReads.set(key, entry);
    entry.promise = api(path,{signal:controller.signal}).finally(()=>{
      if (pendingReads.get(key)===entry) pendingReads.delete(key);
    });
  }
  const shared = entry.readers++ > 0;
  const release = () => {
    if (--entry.readers === 0) {
      if (pendingReads.get(key)===entry) pendingReads.delete(key);
      entry.controller.abort();
    }
  };
  signal.addEventListener('abort',release,{once:true});
  return entry.promise.then(value=>shared ? structuredClone(value) : value)
    .finally(()=>signal.removeEventListener('abort',release));
}

export function useRead(path, {auto=false, paused=false, interval=MINUTE, revision=0, validate}={}) {
  const activePath = typeof path === 'string' && path.trim() !== '' ? path : '';
  const [nonce, setNonce] = useState(0);
  const retry = useCallback(() => { if (activePath) setNonce(n=>n+1); }, [activePath]);
  const key = JSON.stringify([activePath,revision,nonce]);
  const [state, setState] = useState(null);
  const last = useRef(0);
  const validator = useRef(validate);
  validator.current = validate;
  const snapshot = state?.key===key ? state : null;
  const loading = Boolean(activePath && !snapshot);
  const stale = !!snapshot?.stale;

  const read = useCallback(async (signal, current) => {
    try {
      const raw = await readOnce(key,activePath,signal);
      if (signal.aborted || !current()) return;
      const data = validator.current ? validator.current(raw) : raw;
      last.current = Date.now();
      setState(prev => {
        if (prev?.key===key && !prev.stale && !prev.error &&
            JSON.stringify(prev.data)===JSON.stringify(data)) return prev;
        return {key,data,error:null};
      });
    } catch (err) {
      const denied = err?.status===401 || err?.status===403;
      if (signal.aborted || err?.name==='AbortError' || (!denied && !current())) return;
      last.current = Date.now();
      const error = KNOWN_ERRORS.has(err?.message) ? err.message : ERR_UNAVAILABLE;
      setState(prev => prev?.key===key && prev.data!=null && !denied
        ? {...prev,stale:true} : {key,data:null,error,denied});
    }
  }, [key,activePath]);

  useEffect(() => {
    if (!activePath) { setState(null); return; }
    const controller = new AbortController();
    setState(null);
    void read(controller.signal,()=>true);
    return () => controller.abort();
  }, [read,activePath]);

  const hold = useRef(paused);
  hold.current = paused;
  const enabled = auto && paused!==true && !!snapshot && !snapshot.denied && !!activePath;
  useEffect(() => {
    if (enabled) return scheduleRead(read,{interval,since:last.current,
      paused:()=>typeof hold.current==='function' ? hold.current() : !!hold.current});
  }, [read,enabled,interval]);
  useEffect(() => {
    if (!stale) return;
    markStale(last,true);
    return () => markStale(last,false);
  }, [stale]);
  return {data:snapshot?.data ?? null, loading, error:snapshot?.error ?? null, retry, stale};
}
