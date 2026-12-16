/** Behaviour: "Type the key again" on an S3 file system's card. The press and its form, the answer, and what is never kept.
 *
 *  Real fs-survey.js, fs-type-key.js and re-api.js against a jsdom DOM; only fetch is stubbed. Every key is made up. */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { makeDomEnvironment, ensureLoaderRegistered } from './dom-harness.mjs';

const INDEX_HTML = readFileSync(new URL('../../resource_explorer/web/static/next/index.html', import.meta.url), 'utf8');
const ID = 'AKIATYPEDAGAIN00Z9YZ', SECRET = 'typed-again-never-shown', TOKEN = 'typed-token-never-shown';
const tick = (ms = 60) => new Promise((r) => setTimeout(r, ms));
const text = (el) => el.textContent.replace(/\s+/g, ' ').trim();
const REACH = { state: 'nobody', sentence: 'could not reach this bucket', surveyor: '', decided: true };
const VIEW = (over = {}) => ({ reach: REACH, leads: '', state: 'none', surveyor: '', surveyed_at: '', report_guid: '', published: false,
  results: null, limits: null, detail_lines: [], extensions: null, file_profiles: null, price: null, derived: { steps: [] },
  egeria_asset: false, uses_stored_key: true, ...over });
const MAY = { can_press: true, refusal: '', owner: null };
const STORED = { slug: 'lake', key: '…Z9YZ', reach: { state: 'nobody', sentence: 'reachable' }, not_updated: [], words: 'The key is stored and the bucket can be reached.' };

async function setUp({ view = VIEW(), offer = MAY, put = { status: 200, body: STORED }, stage = '' } = {}) {
  const { document, window } = makeDomEnvironment();
  const calls = [];
  globalThis.fetch = async (url, options = {}) => {
    const u = String(url);
    const method = (options.method || 'GET').toUpperCase();
    calls.push({ method, url: u, body: options.body || '' });
    const answer = (status, b) => ({ ok: status < 400, status, statusText: 'x', json: async () => b, text: async () => JSON.stringify(b) });
    if (method === 'GET' && /\/folder-survey$/.test(u)) return answer(200, view);
    if (/\/stored-key$/.test(u)) {
      if (method === 'PUT') { await tick(10); return answer(put.status, put.body); }
      return offer ? answer(200, offer) : answer(500, { detail: 'the registry is busy' });
    }
    return answer(200, {});
  };
  ensureLoaderRegistered();
  globalThis.location = window.location;
  globalThis.getComputedStyle = window.getComputedStyle.bind(window);
  globalThis.history = window.history;
  const api = await import('/static/re-api.js');
  api.clearCache();
  const app = await import('/static/next/app.js');
  app.state.me = { user_id: 'alice' };
  app.state.resourceType = 'filesystem';
  const fs = await import('/static/next/fs-survey.js');
  const host = document.createElement('div');
  document.body.appendChild(host);
  const seen = [];
  await fs.mountFolderSurvey(host, 'lake', { stage, onChange: (act, info) => seen.push([act, info]) });
  return { document, window, host, calls, seen, app };
}

const at = (ctx, sel) => ctx.host.querySelector(sel);
function type(ctx, { id = ID, secret = SECRET, token = TOKEN } = {}) {
  at(ctx, '[data-key-id]').value = id;
  at(ctx, '[data-key-secret]').value = secret;
  at(ctx, '[data-key-token]').value = token;
}
function nothingKept(ctx) {
  const page = ctx.document.documentElement.outerHTML;
  const stores = [ctx.window.localStorage, ctx.window.sessionStorage].map((s) => JSON.stringify({ ...s })).join('');
  for (const v of [ID, SECRET, TOKEN]) {
    assert.ok(!page.includes(v), 'not in the page');
    assert.ok(!stores.includes(v), 'not in browser storage');
    for (const c of ctx.calls) assert.ok(!c.url.includes(v), 'not in a URL');
    assert.equal(ctx.calls.filter((c) => c.body.includes(v) && !(c.method === 'PUT' && c.url.endsWith('/stored-key'))).length, 0);
  }
}

test('a file system with no stored key draws no press and asks nothing about one', async () => {
  const ctx = await setUp({ view: VIEW({ uses_stored_key: undefined }) });
  assert.equal(at(ctx, '[data-fs-key-open]'), null);
  assert.equal(at(ctx, '[data-fs-key-slot]'), null);
  assert.equal(ctx.calls.filter((c) => c.url.endsWith('/stored-key')).length, 0);
});

test('the press is beside Check again on Scouting; the key is sent once, stored, said, and kept nowhere', async () => {
  const ctx = await setUp({ stage: 'scouting' });
  const row = at(ctx, '[data-fs-stage-steps-row]');
  assert.ok(row.querySelector('[data-fs-act="check"]') && row.querySelector('[data-fs-key-open]'));
  at(ctx, '[data-fs-key-open]').click();
  assert.equal(at(ctx, '[data-key-secret]').type, 'password');
  assert.equal(at(ctx, '[data-key-token]').type, 'password');
  type(ctx);
  at(ctx, '[data-key-save]').click();
  at(ctx, '[data-key-save]').click();
  await tick(120);
  const puts = ctx.calls.filter((c) => c.method === 'PUT');
  assert.equal(puts.length, 1);
  assert.deepEqual(JSON.parse(puts[0].body), { access_key_id: ID, secret_access_key: SECRET, session_token: TOKEN });
  assert.equal(text(at(ctx, '[data-fs-key-note]')), STORED.words);
  assert.equal(at(ctx, '[data-fs-key-form]'), null, 'the form closes');
  assert.deepEqual(ctx.seen, [['type-key', { failed: false }]]);
  nothingKept(ctx);
});

test('a refused key: the server\'s reason stays with the form, and the secret and token are emptied', async () => {
  const ctx = await setUp({ put: { status: 400, body: { detail: 'The key was not stored: <b>no</b>' } } });
  at(ctx, '[data-fs-key-open]').click();
  type(ctx);
  at(ctx, '[data-key-save]').click();
  await tick(80);
  assert.equal(text(at(ctx, '[data-key-error]')), 'The key was not stored: <b>no</b>');
  assert.deepEqual(['secret', 'token'].map((n) => at(ctx, `[data-key-${n}]`).value), ['', '']);
  assert.equal(at(ctx, '[data-key-save]').disabled, false);
  assert.deepEqual(ctx.seen, []);
  nothingKept(ctx);
});

test('blank fields are refused before anything is sent; Cancel empties and closes', async () => {
  const ctx = await setUp();
  at(ctx, '[data-fs-key-open]').click();
  type(ctx, { secret: '  ' });
  at(ctx, '[data-key-save]').click();
  assert.match(text(at(ctx, '[data-key-error]')), /give both/);
  const secret = at(ctx, '[data-key-secret]');
  at(ctx, '[data-key-cancel]').click();
  assert.equal(secret.value, '');
  assert.equal(at(ctx, '[data-fs-key-form]'), null);
  assert.equal(ctx.calls.filter((c) => c.method === 'PUT').length, 0);
});

test('a card redrawn while the form is open keeps the form and what was typed', async () => {
  const ctx = await setUp();
  at(ctx, '[data-fs-key-open]').click();
  type(ctx);
  at(ctx, '[data-fs-act="check"]').click();
  await tick(80);
  assert.equal(at(ctx, '[data-key-secret]').value, SECRET);
  assert.equal(ctx.host.querySelectorAll('[data-fs-key-form]').length, 1);
});

test('a card redrawn while someone types leaves the cursor where it was', async () => {
  const ctx = await setUp();
  at(ctx, '[data-fs-key-open]').click();
  type(ctx);
  const secret = at(ctx, '[data-key-secret]');
  secret.focus();
  secret.setSelectionRange(3, 5);
  at(ctx, '[data-fs-act="check"]').click();
  await tick(80);
  assert.equal(ctx.document.activeElement, at(ctx, '[data-key-secret]'));
  assert.deepEqual([secret.selectionStart, secret.selectionEnd], [3, 5]);
  at(ctx, '[data-fs-act="check"]').focus();
  at(ctx, '[data-fs-act="check"]').click();
  await tick(80);
  assert.notEqual(ctx.document.activeElement, secret, 'focus elsewhere is not pulled back to the form');
});

test('the answer is on screen before the card is read again', async () => {
  const ctx = await setUp();
  at(ctx, '[data-fs-key-open]').click();
  type(ctx);
  const answered = globalThis.fetch;
  let release;
  const held = new Promise((r) => { release = r; });
  globalThis.fetch = async (url, options) => { if (/\/folder-survey$/.test(String(url))) await held; return answered(url, options); };
  at(ctx, '[data-key-save]').click();
  await tick(80);
  assert.equal(text(at(ctx, '[data-fs-key-note]')), STORED.words);
  assert.equal(at(ctx, '[data-fs-key-form]'), null);
  assert.deepEqual(ctx.seen, [], 'the read has not finished');
  release();
  await tick(80);
  assert.equal(text(at(ctx, '[data-fs-key-note]')), STORED.words);
  assert.equal(ctx.seen.length, 1);
});

test('Cancel is off while the key is being tried', async () => {
  const ctx = await setUp({ put: { status: 400, body: { detail: 'no' } } });
  at(ctx, '[data-fs-key-open]').click();
  type(ctx);
  at(ctx, '[data-key-save]').click();
  assert.equal(at(ctx, '[data-key-cancel]').disabled, true);
  at(ctx, '[data-key-cancel]').click();
  assert.ok(at(ctx, '[data-fs-key-form]'), 'the form stays for its answer');
  await tick(80);
  assert.equal(text(at(ctx, '[data-key-error]')), 'no');
  assert.equal(at(ctx, '[data-key-cancel]').disabled, false);
});

test('without the right, or when that could not be read, the press is off and says why', async () => {
  let ctx = await setUp({ offer: { can_press: false, refusal: 'you may not change <this>', owner: null } });
  assert.equal(at(ctx, '[data-fs-key-open]').disabled, true);
  assert.equal(text(at(ctx, '[data-fs-key-why]')), 'you may not change <this>');
  ctx = await setUp({ offer: null });
  assert.equal(at(ctx, '[data-fs-key-open]').disabled, true);
  assert.match(text(at(ctx, '[data-fs-key-why]')), /could not check whether the key can be typed in here: .*the registry is busy/);
});

test('another file system\'s key: no press here, its file system is named and opens', async () => {
  const ctx = await setUp({ offer: { can_press: false, refusal: 'This file system uses the key of Big Lake. Type the key in there.', owner: { slug: 'big_lake', name: 'Big Lake' } } });
  assert.equal(at(ctx, '[data-fs-key-open]'), null);
  assert.match(text(at(ctx, '[data-fs-key-why]')), /uses the key of Big Lake/);
  ctx.app.state.filesystems = [{ slug: 'big_lake', display_name: 'Big Lake' }, { slug: 'lake', display_name: 'Lake' }];
  ctx.app.state.filesystemsLoaded = true;
  const frame = ctx.document.createElement('div');       // the shipped page's own body, which opening a resource redraws
  frame.innerHTML = INDEX_HTML.match(/<body[^>]*>([\s\S]*)<\/body>/)[1].replace(/<script[\s\S]*?<\/script>/g, '');
  ctx.document.body.appendChild(frame);
  Object.assign(ctx.app.state, { databases: [], projects: [], groups: [], investigations: [], workLists: [], workingSet: new Set() });
  const link = at(ctx, '[data-fs-key-owner]');
  assert.equal(text(link), 'Open Big Lake');
  link.click();
  await tick(60);
  assert.equal(ctx.app.state.selectedSlug, 'big_lake');
});
