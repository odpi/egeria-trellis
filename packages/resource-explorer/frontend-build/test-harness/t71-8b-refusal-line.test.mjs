/** Behavior: T71-8b, a refusal on a Start card is one plain line and its next action (SYNTHETIC data only).
 *  Real start-view.js and re-api.js against a jsdom DOM; only fetch is stubbed.
 *    - the line says what did not happen; the server's whole text is behind "Why?", closed until asked;
 *    - "Take it out of the investigation" asks first, then removes the member, and the card is read again;
 *    - any other failure offers the workbench; a card with no problem object keeps the old line. */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { makeDomEnvironment, ensureLoaderRegistered } from './dom-harness.mjs';

const tick = (ms = 30) => new Promise((r) => setTimeout(r, ms));
const text = (el) => (el ? el.textContent.replace(/\s+/g, ' ').trim() : '');
const WHY = "Attach root folder · by owner1 · refused · Publish failed: not published · this file system ('localgit') is in owner1's creator-only investigation, and creator-only publishing for file systems is not built yet; nothing was written";
const head = { kind: 'filesystem', slug: 'localgit', name: 'localGit', owner: null, owner_words: 'no owner recorded', last_looked_at: null,
  described: true, workbench: { type: 'filesystem', resource: 'localgit' } };
const card = (problem) => ({ kind: 'filesystem', slug: 'localgit', status: [], status_words: '', numbers: [], needs_you: [],
  in_flight: false, in_flight_words: '', last_activity_at: null, published: false, last_run_failed: WHY, last_run_problem: problem,
  button: { state: 'publish', words: 'Publish', enabled: true, in_flight: false, link: { type: 'filesystem', resource: 'localgit' } } });
const TAKE_OUT = { line: "Not published · publishing from your private investigation isn't supported for file systems yet", why: WHY,
  action: { kind: 'take_out', words: 'Take it out of the investigation', investigation: 'inv-1', entity_type: 'filesystem',
    entity_slug: 'localgit', confirm: "Take this file system out of your private investigation 'Mine'?" } };
const AFTER = { line: 'Not published · it is no longer in a private investigation: publish it again', why: WHY,
  action: { kind: 'open', words: 'Open it in the workbench to see what to do', link: { type: 'filesystem', resource: 'localgit' } } };

async function mount(cardNow) {
  delete globalThis.localStorage;
  const { document, window } = makeDomEnvironment();
  Object.defineProperty(globalThis, 'localStorage', { value: window.localStorage, configurable: true, writable: true });
  ensureLoaderRegistered();
  globalThis.location = window.location; globalThis.history = window.history; globalThis.getComputedStyle = window.getComputedStyle.bind(window);
  window.history.replaceState(null, '', '/next/');
  const calls = [];
  const state = { removed: false };
  globalThis.fetch = async (url, options = {}) => {
    const u = String(url);
    const method = (options.method || 'GET').toUpperCase();
    calls.push(`${method} ${u.replace(/^.*\/api\//, '')}`);
    const ok = (b) => ({ ok: true, status: 200, json: async () => b });
    if (method === 'GET' && /\/api\/start(\?|$)/.test(u)) return ok({ cards: [head], unread: [], unread_words: [], scope_words: 'x' });
    if (method === 'GET' && /\/api\/start\/filesystem\/localgit$/.test(u)) return ok(cardNow(state));
    if (method === 'DELETE' && /\/api\/investigations\/inv-1\/members\/filesystem\/localgit$/.test(u)) { state.removed = true; return ok([]); }
    return ok({});
  };
  const api = await import('/static/re-api.js');
  api.clearCache();
  const sv = await import('/static/next/start-view.js');
  const host = document.createElement('div');
  document.body.appendChild(host);
  const opened = [];
  const ctl = sv.mountStart(host, { onOpen: (l) => opened.push(l), onAdd: () => {}, flightMs: 0, listMs: 0, filters: { state: 'all' }, onFilters: () => {} });
  await ctl.ready;
  await tick(60);
  return { host, document, calls, opened };
}
const cardEl = (host) => host.querySelector('[data-start-card="filesystem/localgit"]');

test('the refusal is one plain line; the whole server text is behind "Why?", closed until asked', async () => {
  const { host } = await mount(() => card(TAKE_OUT));
  const c = cardEl(host);
  assert.equal(text(c.querySelector('[data-start-last-failed]')), TAKE_OUT.line);
  const more = c.querySelector('[data-start-why-more]');
  assert.ok(more && !more.open, 'closed until asked');
  assert.equal(text(more.querySelector('summary')), 'Why?');
  assert.equal(text(more.querySelector('[data-start-why-text]')), WHY);
  assert.doesNotMatch(text(c.querySelector('[data-start-last-failed]')), /creator-only|nothing was written|by owner1/);
});

test('"Take it out of the investigation" asks first, removes the member, and the card is read again', async () => {
  const { host, document, calls } = await mount((s) => card(s.removed ? AFTER : TAKE_OUT));
  const b = cardEl(host).querySelector('[data-start-take-out]');
  assert.equal(text(b), 'Take it out of the investigation');
  b.click();
  await tick(60);
  const dialog = document.querySelector('[data-confirm-dialog]');
  assert.ok(dialog, 'asked first');
  assert.match(text(dialog), /private investigation 'Mine'/);
  assert.ok(!calls.some((c) => c.startsWith('DELETE')), 'nothing removed before the answer');
  dialog.querySelector('[data-confirm-yes]').click();
  await tick(200);
  assert.ok(calls.includes('DELETE investigations/inv-1/members/filesystem/localgit'));
  const c = cardEl(host);
  assert.equal(text(c.querySelector('[data-start-last-failed]')), AFTER.line);
  assert.equal(c.querySelector('[data-start-take-out]'), null);
});

test('saying no to the question removes nothing', async () => {
  const { host, document, calls } = await mount(() => card(TAKE_OUT));
  cardEl(host).querySelector('[data-start-take-out]').click();
  await tick(60);
  document.querySelector('[data-confirm-dialog] [data-confirm-no]').click();
  await tick(100);
  assert.ok(!calls.some((c) => c.startsWith('DELETE')));
});

test('any other failure offers the workbench; a card with no problem object keeps the old line', async () => {
  const { host, opened } = await mount(() => card(AFTER));
  cardEl(host).querySelector('[data-start-problem-open]').click();
  assert.deepEqual(opened.at(-1), { type: 'filesystem', resource: 'localgit' });
  const old = await mount(() => card(null));
  assert.equal(text(cardEl(old.host).querySelector('[data-start-last-failed]')), `The last run failed: ${WHY}`);
});

test('a failure\'s link lands on the survey card of the stage it ran on, not on Describe', async () => {
  const { document } = await mount(() => card(AFTER));
  const sv = await import('/static/next/start-view.js');
  const box = document.createElement('div');
  box.innerHTML = '<div id="fs-folder-survey" data-fs-card></div>';
  document.body.appendChild(box);
  assert.equal(await sv.scrollToSection(document, 'survey-card', { tries: 1, intervalMs: 0 }), true);
});
