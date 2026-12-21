/** Behavior: W2c R1, new results show with no manual refresh. SYNTHETIC data only.
 *  - a run that ends, wherever it was started, is announced once; the first read and a page's own log rows are not;
 *  - the pane is redrawn in place, keeping scroll and folds; never over someone's typing (one line offers it instead);
 *  - the file system card reads itself again, and Home reads only the card whose run ended.
 */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { makeDomEnvironment, ensureLoaderRegistered } from './dom-harness.mjs';

const tick = (ms = 30) => new Promise((r) => setTimeout(r, ms));
const row = (id, status, extra = {}) => ({ id, status, operation: 'survey', ts: '2026-12-20T10:00:00', entity_type: 'filesystem', entity_slug: 'tree', ...extra });
async function load() { const env = makeDomEnvironment(); ensureLoaderRegistered(); return { ...env, rw: await import('/static/next/run-watch.js') }; }

test('a run is announced when it ends, once; the first read is a baseline', async () => {
  const { rw } = await load();
  const m = {};
  assert.deepEqual(rw.endedSince(m, [row('a', 'running'), row('old', 'ok')]), []);
  assert.equal(m.live, true);
  assert.deepEqual(rw.endedSince(m, [row('a', 'ok'), row('old', 'ok')]).map((r) => r.id), ['a']);
  assert.deepEqual(rw.endedSince(m, [row('a', 'ok')]), []);
  assert.deepEqual(rw.endedSince(m, [row('b', 'partial', { ts: '2026-12-20T11:00:00' })]).map((r) => r.id), ['b'], 'started and ended between two reads');
  assert.deepEqual(rw.endedSince(m, [row('c', 'ok', { ts: '2026-12-20T12:00:00', operation: 'preview' }), row('older', 'ok', { ts: '2026-12-01T00:00:00' })]), [],
    'a page load that logs its own work never loads the page again');
  rw.endedSince(m, [row('p', 'running', { operation: 'publish' })]);
  assert.deepEqual(rw.endedSince(m, [row('p', 'ok', { operation: 'publish' })]), [], 'a publish is said by its own page');
});

test('the watcher keeps to what is on screen, waits while hidden, and outlives a failed read', async () => {
  const { rw } = await load();
  let scope = 'filesystem/a'; let rows = { 'filesystem/a': [row('1', 'running')], 'filesystem/b': [row('2', 'ok')] };
  let hidden = false; let fail = false; let reads = 0; const said = [];
  const doc = { get hidden() { return hidden; } };
  const w = rw.watchRuns({ scope: () => scope, doc, liveMs: 5, idleMs: 5, onEnded: (r, s) => said.push([s, r[0].id]),
    read: async (s) => { reads += 1; if (fail) throw new Error('down'); return rows[s]; } });
  await tick();
  scope = 'filesystem/b'; await tick();
  assert.deepEqual(said, [], 'another resource is a new baseline');
  fail = true; await tick(); fail = false;
  rows = { ...rows, 'filesystem/b': [row('3', 'running')] }; await tick();
  hidden = true; await tick(); const n = reads;
  rows = { ...rows, 'filesystem/b': [row('3', 'ok')] }; await tick(40);
  assert.equal(reads, n, 'a hidden tab reads nothing'); assert.deepEqual(said, []);
  hidden = false; await tick(40); w.stop();
  assert.deepEqual(said, [['filesystem/b', '3']]);
});

test('a chain of steps is announced once, when the chain ends', async () => {
  const { rw } = await load();
  let rows = [row('chain', 'running'), row('s1', 'running')]; const said = [];
  const w = rw.watchRuns({ scope: () => 'x', doc: {}, liveMs: 5, idleMs: 5, read: async () => rows, onEnded: (r) => said.push(r.map((x) => x.id)) });
  await tick(); rows = [row('chain', 'running'), row('s1', 'ok')]; await tick();
  assert.deepEqual(said, []);
  rows = [row('chain', 'ok'), row('s1', 'ok')]; await tick(); w.stop();
  assert.deepEqual(said, [['s1', 'chain']]);
});

test('typing is never drawn over; folds and scroll are kept', async () => {
  const { rw } = await load();
  const root = document.createElement('div'); document.body.appendChild(root);
  const html = '<input value="was"><details data-k="1"><summary>One</summary></details><details data-k="2" open><summary>Two</summary></details>';
  root.innerHTML = html;
  assert.equal(rw.midEdit(root), false);
  root.querySelector('input').value = 'typed';
  assert.equal(rw.midEdit(root), true);
  let drawn = 0;
  rw.offerNewResults(root, () => { drawn += 1; }); rw.offerNewResults(root, () => { drawn += 1; });
  assert.equal(root.querySelectorAll('[data-new-results]').length, 1);
  assert.equal(root.querySelector('input').value, 'typed');
  root.querySelector('[data-new-results] button').click();
  assert.equal(drawn, 1); assert.equal(root.querySelector('[data-new-results]'), null);
  root.querySelectorAll('details')[0].open = true; root.querySelectorAll('details')[1].open = false; root.scrollTop = 40;
  await rw.keepingPlace(root, async () => { root.innerHTML = html; root.scrollTop = 0; });
  assert.deepEqual([...root.querySelectorAll('details')].map((d) => d.open), [true, false]);
  assert.equal(root.scrollTop, 40);
});

test('the file system card shows a run that ended elsewhere, by itself', async () => {
  const { document, window } = makeDomEnvironment(); ensureLoaderRegistered();
  let files = 40;
  globalThis.fetch = async (url) => {
    const u = String(url); const ok = (b) => ({ ok: true, status: 200, json: async () => b });
    if (/\/folder-survey$/.test(u)) return ok({ state: 'measured', leads: 'Resource Explorer', surveyor: 'Resource Explorer', surveyed_at: '2026-12-01T08:00:00',
      reach: { state: 're_only', sentence: 's', surveyor: 'Resource Explorer', decided: true },
      results: { measured: true, counts: { files }, times: {}, inaccessible: { count: 0 }, file_types: [], extensions: [] },
      price: { priced: false, words: 'x' }, extensions: { rows: { kept: true, files }, led_by: 're', hashing: { off: true } } });
    return ok(/activity/.test(u) ? [] : {});
  };
  globalThis.location = window.location; globalThis.getComputedStyle = window.getComputedStyle.bind(window);
  (await import('/static/next/app.js')).state.me = { user_id: 'cora' };
  const fs = await import('/static/next/fs-survey.js');
  const host = document.createElement('div'); document.body.appendChild(host);
  await fs.mountFolderSurvey(host, 'tree', { stage: 'scouting' });
  await tick(60);
  const before = host.textContent; files = 4321;
  document.dispatchEvent(new window.CustomEvent('re:runs-ended', { detail: { slug: 'other' } })); await tick(60);
  assert.equal(host.textContent, before, 'another file system\'s run is not this card\'s');
  document.dispatchEvent(new window.CustomEvent('re:runs-ended', { detail: { slug: 'tree' } })); await tick(60);
  assert.match(host.textContent, /4,321/);
});

test('Home reads again only the card whose run ended', async () => {
  const { document, window } = makeDomEnvironment(); ensureLoaderRegistered();
  globalThis.location = window.location; globalThis.history = window.history;
  Object.defineProperty(document, 'hidden', { value: false, configurable: true });   // jsdom's page is hidden by default
  let status = 'running'; const read = [];
  const card = (slug) => ({ kind: 'filesystem', slug, numbers: [], status: [], needs_you: [], button: { state: 'up_to_date', words: 'Up to date' }, in_flight: false, stale: {} });
  globalThis.fetch = async (url) => {
    const u = String(url); const ok = (b) => ({ ok: true, status: 200, json: async () => b });
    if (/\/api\/activity\//.test(u)) return ok([row('r', status, { entity_slug: 'b' })]);
    const one = u.match(/\/api\/start\/(?:cards\/)?filesystem\/(\w+)/);
    if (one) { read.push(one[1]); return ok(card(one[1])); }
    if (/\/api\/start/.test(u)) return ok({ cards: ['a', 'b'].map((slug) => ({ kind: 'filesystem', slug, name: slug, display_name: slug, disposition: 'using' })) });
    return ok({});
  };
  const host = document.createElement('div'); document.body.appendChild(host);
  const ctl = (await import('/static/next/start-view.js')).mountStart(host, { flightMs: 0, listMs: 0, watchMs: 10 });
  await ctl.ready; await tick(40);
  assert.deepEqual([...read].sort(), ['a', 'b']);
  status = 'ok'; await tick(60); ctl.stop();
  assert.deepEqual(read.slice(2), ['b']);
});

test('the page redraws its pane for a run from elsewhere, not for its own press, and never over typing', async () => {
  const { document, window } = makeDomEnvironment(); ensureLoaderRegistered();
  globalThis.location = window.location; globalThis.history = window.history;
  const asked = [];
  globalThis.fetch = async (url) => { asked.push(String(url)); return { ok: true, status: 200, json: async () => (/questions|databases|projects|groups|activity/.test(String(url)) ? [] : {}) }; };
  const app = await import('/static/next/app.js');
  const api = await import('/static/re-api.js');
  Object.assign(app.state, { view: '', workListSlug: null, workListIndex: false, selectedSlug: 'shop', resourceType: 'db', stage: 'analysis', subTab: 'questions' });
  const scope = app.watchedResource();
  assert.equal(scope, 'database/shop');
  document.body.innerHTML = readFileSync(new URL('../../resource_explorer/web/static/next/index.html', import.meta.url), 'utf8')
    .split(/<body[^>]*>/)[1].split('</body>')[0].replace(/<script[\s\S]*?<\/script>/g, '');
  const el = document.getElementById('content');
  const redrawn = async (rows) => { el.innerHTML = '<i data-old></i><input value="a">'; if (rows.typed) el.querySelector('input').value = 'b';
    await app.showEndedRuns(rows, scope); await tick(); return !el.querySelector('[data-old]'); };
  assert.equal(await redrawn([row('else', 'ok')]), true);
  api.noteFollowed('mine');
  assert.equal(await redrawn([row('mine', 'ok')]), false, 'the press that started it draws it');
  assert.equal(await redrawn(Object.assign([row('else2', 'ok')], { typed: true })), false);
  assert.match(el.textContent, /New results are in/);
  app.state.workListSlug = 'list';
  assert.equal(app.watchedResource(), '', 'a work list follows its own batch');
  app.state.workListSlug = null;
});
