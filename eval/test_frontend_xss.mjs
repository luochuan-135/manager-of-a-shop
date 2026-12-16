// Executable regression for the deployed standalone frontend:
// (1) XSS-safe rendering; (2) no ?q= auto-run; (3) login -> JWT storage -> Authorization; (4) 401 clears token.
// Run: node eval/test_frontend_xss.mjs
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import assert from 'node:assert/strict';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const html = fs.readFileSync(path.join(here, '..', 'deploy', 'frontend', 'index.html'), 'utf8');
const m = html.match(/<script>([\s\S]*?)<\/script>/);
assert.ok(m, 'inline script found');
const scriptText = m[1];

const innerHTMLWrites = [];
class El {
  constructor(tag) {
    this.tagName = tag; this.children = []; this._text = ''; this._innerHTML = '';
    this.className = ''; this.dataset = {}; this.style = {}; this.value = '';
    this.disabled = false; this.onclick = null; this.hidden = false;
    this.scrollTop = 0; this.scrollHeight = 0; this._listeners = {};
  }
  appendChild(child) { this.children.push(child); return child; }
  set textContent(v) { this._text = String(v); this.children = []; }
  get textContent() { return this._text + this.children.map(c => c.textContent).join(''); }
  set innerHTML(v) { this._innerHTML = String(v); innerHTMLWrites.push(String(v)); }
  get innerHTML() { return this._innerHTML; }
  addEventListener(ev, cb) { (this._listeners[ev] ||= []).push(cb); }
}

function makeStorage() {
  const map = new Map();
  return { getItem: k => (map.has(k) ? map.get(k) : null), setItem: (k, v) => map.set(k, String(v)), removeItem: k => map.delete(k) };
}

function makeDocument() {
  const ids = ['stages','log','ms','cnt','st','run','resultBox','stamp','chips','q','authState','apiToken','loginBtn','logoutBtn'];
  const byId = new Map(ids.map(id => [id, new El('div')]));
  const all = [];
  const doc = {
    getElementById(id) { if (!byId.has(id)) throw new Error('missing id '+id); return byId.get(id); },
    createElement(tag) { const el = new El(tag); all.push(el); return el; },
    querySelectorAll(sel) { return sel === '.stage' ? all.filter(e => e.className.split(' ').includes('stage')) : []; },
    querySelector(sel) { return null; },
  };
  return { doc, byId, all };
}

const { doc, byId, all } = makeDocument();
const listeners = {};
let setTimeoutCalls = 0;
let fetchCalls = 0;
const storage = makeStorage();
const sandbox = {
  document: doc,
  window: { addEventListener(ev, cb) { (listeners[ev] ||= []).push(cb); } },
  location: { search: '?q=%3Cimg%20src%3Dx%20onerror%3Dalert(1)%3E' },
  URLSearchParams, console, localStorage: storage,
  performance: { now: () => 1 },
  setTimeout: () => { setTimeoutCalls++; return 0; },
  fetch: () => { fetchCalls++; return Promise.reject(new Error('fetch must not run on load')); },
  TextDecoder, Response,
  JSON, Math, Date, Number, String, Object, Array, Boolean, isFinite, Infinity, NaN, parseInt, parseFloat,
};
sandbox.globalThis = sandbox;
const ctx = vm.createContext(sandbox);
vm.runInContext(scriptText, ctx);
vm.runInContext('globalThis.__renderResult = renderResult; globalThis.__showResultMessage = showResultMessage; globalThis.__login = login; globalThis.__run = run;', ctx);

// 1) The old ?q= auto-run path must be gone: load listener only prefills, never fetches/schedules run.
for (const cb of (listeners.load || [])) cb();
assert.equal(byId.get('q').value, '<img src=x onerror=alert(1)>');
assert.equal(setTimeoutCalls, 0, 'load must not schedule run');
assert.equal(fetchCalls, 0, 'load must not fetch');

const hostile = '<img src=x onerror=alert(1)>';
const hostileRow = {};
hostileRow[hostile] = '<script>window.__xss=1</script>';
hostileRow['ok'] = '<b onclick=alert(1)>x</b>';
ctx.__renderResult([hostileRow]);
const box = byId.get('resultBox');
assert.ok(box.textContent.includes(hostile), 'hostile column name must show as text');
assert.ok(box.textContent.includes('<script>window.__xss=1</script>'), 'hostile value must show as text');
assert.equal(all.some(e => e.tagName === 'img' || e.tagName === 'script'), false, 'no img/script element created');
assert.equal(innerHTMLWrites.some(w => w.includes('onerror') || w.includes('<script>') || w.includes('<b onclick')), false, 'hostile text never reaches innerHTML');
ctx.__showResultMessage(hostile, '#ff6b6b');
assert.ok(byId.get('resultBox').textContent.includes(hostile), 'message shows escaped/text content');
assert.equal(innerHTMLWrites.some(w => w.includes('onerror')), false, 'message never reaches innerHTML');

// 2) Normal result rendering still works.
ctx.__renderResult([{ '销售额': 279159.5 }]);
assert.ok(byId.get('resultBox').textContent.replace(/,/g, '').includes('279159.5'), 'numeric value rendered');
assert.ok(all.some(e => e.className === 'big'), 'big number block rendered');
assert.ok(all.some(e => e.tagName === 'table'), 'result table rendered');
ctx.__renderResult([{ '品牌': '华为', '销量': 3 }, { '品牌': '<i>苹果</i>', '销量': 1 }]);
assert.ok(byId.get('resultBox').textContent.includes('华为') && byId.get('resultBox').textContent.includes('<i>苹果</i>'), 'rows rendered as text');
assert.equal(all.some(e => e.tagName === 'i'), false, 'row value text never becomes an element');
ctx.__renderResult([]);
assert.ok(byId.get('resultBox').textContent.includes('查询成功，但结果为空'), 'empty result message rendered');

// 3) Login -> short-lived JWT stored -> Authorization sent; 401 clears token & asks to re-login.
let lastFetch = null;
sandbox.fetch = async (url, opts) => {
  lastFetch = { url, opts };
  if (url === '/api/login') return { ok: true, status: 200, json: async () => ({ access_token: 'FAKE.JWT.123', token_type: 'bearer', expires_in: 300, expires_at: Math.floor(Date.now()/1000)+300 }) };
  if (url === '/api/query') {
    const sse = 'data: {"message":"ok"}\n\n';
    return new Response(sse, { status: 200, headers: { 'Content-Type': 'text/event-stream', 'X-Thread-ID': 'thread-abc' } });
  }
  throw new Error('unexpected fetch ' + url);
};
byId.get('apiToken').value = 'correct-app-token';
await ctx.__login();
assert.equal(storage.getItem('dataagent_jwt'), 'FAKE.JWT.123');
assert.ok(byId.get('authState').textContent.includes('已登录'));
assert.equal(byId.get('apiToken').value, '', 'raw APP_API_TOKEN not kept after login');
await ctx.__run();
assert.equal(lastFetch.url, '/api/query');
assert.equal(lastFetch.opts.headers['Authorization'], 'Bearer FAKE.JWT.123');
assert.equal(lastFetch.opts.headers['Content-Type'], 'application/json');
assert.ok(lastFetch.opts.body.includes('query'));
assert.equal(JSON.parse(lastFetch.opts.body).thread_id, undefined, 'first turn has no thread_id');

// 3a) Server-issued X-Thread-ID is sent back on the next turn.
await ctx.__run();
assert.equal(JSON.parse(lastFetch.opts.body).thread_id, 'thread-abc', 'follow-up sends thread_id header value');

// 3b) SSE error frame (error_code + generic message) renders safely as red error text.
sandbox.fetch = async () => new Response(
  'data: {"error_code":"db_connection_error","message":"查询执行失败，请稍后重试。","request_id":"req-test-123"}\n\n',
  { status: 200, headers: { 'Content-Type': 'text/event-stream' } }
);
await ctx.__run();
assert.ok(byId.get('resultBox').textContent.includes('查询执行失败，请稍后重试。'), 'error frame generic message rendered');
assert.equal(byId.get('resultBox').textContent.includes('db_connection_error'), false, 'error_code not rendered raw');
assert.equal(all.some(e => e.tagName === 'script' || e.tagName === 'img'), false, 'error frame never creates dangerous elements');

sandbox.fetch = async () => ({ ok: false, status: 401, body: null });
await ctx.__run();
assert.equal(storage.getItem('dataagent_jwt'), null, '401 clears stored JWT');
assert.ok(byId.get('authState').textContent.includes('过期'));

console.log('PASS: frontend XSS + login/JWT/Authorization/401 regression (node)');
