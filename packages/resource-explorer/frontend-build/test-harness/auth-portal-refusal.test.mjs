/** A refused Portal sign-in says why. The page used to drop the server's words and show the plain sign-in form. The real
 *  auth.js with a stand-in window, document, sessionStorage and fetch (auth endpoints answered by URL). */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

const SRC = readFileSync(path.resolve(path.dirname(fileURLToPath(import.meta.url)),
  '../../resource_explorer/web/static/auth.js'), 'utf8');
const WORDS = 'Egeria refuses requests made as erin.';
const PLAIN = 'Sign in with your Egeria user id to continue.';

const liveToken = (sub) => `h.${Buffer.from(JSON.stringify({ sub, exp: Math.floor(Date.now() / 1000) + 3600 })).toString('base64')}.s`;

function loadAuth({ portal, hash = '', held = null }) {
  const store = new Map(held ? [['re_token', held]] : []);
  const sessionStorage = { getItem: (k) => store.get(k) ?? null, setItem: (k, v) => store.set(k, v), removeItem: (k) => store.delete(k) };
  const els = new Map();
  const el = (id) => {
    if (!els.has(id)) els.set(id, { id, textContent: '', value: '', style: {}, classList: { add() {}, remove() {} }, focus() {}, addEventListener() {} });
    return els.get(id);
  };
  const onWindow = new Map();
  const win = {
    fetch: async (url) => {
      const u = String(url);
      if (u.includes('/api/auth/policy')) return new Response(JSON.stringify({ login_required: true }), { status: 200 });
      if (u.includes('/api/auth/defaults')) return new Response('{}', { status: 200 });
      if (u.includes('/api/auth/portal')) return new Response(portal.body, { status: portal.status });
      throw new Error(`no answer for ${u}`);
    },
    location: { origin: 'http://localhost', href: 'http://localhost/next/', pathname: '/next/', search: '', hash },
    addEventListener: (type, fn) => onWindow.set(type, fn),
  };
  class CustomEvent { constructor(type) { this.type = type; } }
  const Auth = new Function('window', 'document', 'sessionStorage', 'history', 'setTimeout', 'CustomEvent', `${SRC}\nreturn Auth;`)(
    win, { getElementById: el, addEventListener() {}, dispatchEvent() {} }, sessionStorage, { replaceState() {} }, (f) => f(), CustomEvent);
  return { Auth, store, onWindow, message: () => el('login-message').textContent, overlay: () => el('login-overlay').style.display };
}
const refused = { status: 401, body: JSON.stringify({ detail: WORDS }) };

test('a refused Portal link shows the reason, not the plain prompt', async () => {
  const t = loadAuth({ portal: refused, hash: '#pt=abc' });
  let started = 0;
  await t.Auth.init(() => { started += 1; });
  assert.deepEqual([t.overlay(), t.message(), started, t.store.has('re_token')], ['flex', WORDS, 0, false]);
});

test('a refusal sent by the Portal page as a message shows the reason too', async () => {
  const t = loadAuth({ portal: refused });
  await t.Auth.init(() => {});
  assert.equal(t.message(), PLAIN);
  await t.onWindow.get('message')({ origin: 'http://localhost', data: { type: 'egeria_auth', portal_token: 'abc' } });
  assert.equal(t.message(), WORDS);
});

test('someone already signed in is not interrupted', async () => {
  const t = loadAuth({ portal: refused, hash: '#pt=abc', held: liveToken('erin') });
  let started = 0;
  await t.Auth.init(() => { started += 1; });
  assert.deepEqual([started, t.overlay(), t.store.has('re_token')], [1, undefined, true]);
});

test('an answer with no readable words falls back to the plain prompt', async () => {
  for (const body of ['<html>', JSON.stringify({ detail: [{ msg: 'x' }] })]) {
    const t = loadAuth({ portal: { status: 502, body }, hash: '#pt=abc' });
    await t.Auth.init(() => {});
    assert.equal(t.message(), PLAIN);
  }
});

test('an accepted Portal link signs in with no form', async () => {
  const t = loadAuth({ portal: { status: 200, body: JSON.stringify({ access_token: liveToken('erin'), egeria_user: 'erin' }) }, hash: '#pt=abc' });
  let started = 0;
  await t.Auth.init(() => { started += 1; });
  assert.deepEqual([started, t.overlay()], [1, undefined]);
});
