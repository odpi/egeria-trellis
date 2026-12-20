/** Behavior: T71-8a, a missing step runs first (SYNTHETIC data only). Real start-view.js, re-api.js and the stage words
 *  against a jsdom DOM; only fetch is stubbed. What is pinned, on BrainBox's shape (a file system walked by RE with no
 *  data-file profiles):
 *    - Start's button names the step actually needed: "Profile data files, then Match data classes · 2 steps";
 *    - pressing it says what Profile reads before it starts, then sends ONE request (with-prerequisites) and follows the
 *      run to its end: the card ends matched, with no Match request of its own;
 *    - a run that did not finish names the step, and the card names the next action; never "Nothing needs you";
 *    - the done line names the steps that did not finish, never only a count. */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { makeDomEnvironment, ensureLoaderRegistered } from './dom-harness.mjs';

const tick = (ms = 30) => new Promise((r) => setTimeout(r, ms));
const text = (el) => (el ? el.textContent.replace(/\s+/g, ' ').trim() : '');
const num = (label, state, value = null) => ({ label, state, value, words: state === 'counted' ? String(value) : 'not matched yet' });
const head = { kind: 'filesystem', slug: 'brainbox', name: 'BrainBox', owner: null, owner_words: 'no owner recorded', last_looked_at: null,
  described: true, workbench: { type: 'filesystem', resource: 'brainbox' } };
const STEPS = [{ id: 'profile', label: 'Profile data files', kind: 'press', press: 'profile' },
  { id: 'match', label: 'Match data classes', kind: 'press', press: 'match-classes' }];
const card = (over = {}) => ({ kind: 'filesystem', slug: 'brainbox', status: [{ words: 'surveyed', at: '2026-12-13T10:00:00' }],
  status_words: 'surveyed', numbers: [num('files', 'counted', 120), num('data files', 'counted', 9), num('kinds of data found', 'not_matched')],
  needs_you: [], in_flight: false, in_flight_words: '', last_activity_at: null, published: true, last_run_failed: '',
  button: { state: 'match', words: 'Profile data files, then Match data classes · 2 steps', enabled: true, in_flight: false,
    run: 'filesystem_match', steps: STEPS, prerequisites: true,
    reads: 'Profile data files reads file contents: reads at most 50.0 MB of each data file · not measured yet' }, ...over });

async function mount({ cardNow, chainEnd }) {
  delete globalThis.localStorage;
  const { document, window } = makeDomEnvironment();
  Object.defineProperty(globalThis, 'localStorage', { value: window.localStorage, configurable: true, writable: true });
  ensureLoaderRegistered();
  globalThis.location = window.location; globalThis.history = window.history; globalThis.getComputedStyle = window.getComputedStyle.bind(window);
  window.history.replaceState(null, '', '/next/');
  const posts = [];
  let finished = false;
  globalThis.fetch = async (url, options = {}) => {
    const u = String(url);
    const method = (options.method || 'GET').toUpperCase();
    const ok = (b) => ({ ok: true, status: 200, json: async () => b });
    if (method === 'GET' && /\/api\/start(\?|$)/.test(u)) return ok({ cards: [head], unread: [], unread_words: [], scope_words: 'x' });
    if (method === 'GET' && /\/api\/start\/filesystem\/brainbox$/.test(u)) return ok(cardNow(finished));
    if (method === 'POST') {
      posts.push({ url: u.replace(/^.*\/api\//, ''), body: options.body ? JSON.parse(options.body) : undefined });
      if (/\/with-prerequisites$/.test(u)) return ok({ status: 'started', activity_id: 'act-pm', words: 'Profile data files, then Match data classes · 2 steps' });
      return ok({});
    }
    if (/\/api\/activity\/act-pm$/.test(u)) { finished = true; return ok(chainEnd); }
    return ok({});
  };
  const api = await import('/static/re-api.js');
  api.clearCache();
  const sv = await import('/static/next/start-view.js');
  const host = document.createElement('div');
  document.body.appendChild(host);
  const ctl = sv.mountStart(host, { onOpen: () => {}, onAdd: () => {}, flightMs: 0, listMs: 0, filters: { state: 'all' }, onFilters: () => {} });
  await ctl.ready;
  await tick(60);
  return { host, document, posts };
}
const cardEl = (host) => host.querySelector('[data-start-card="filesystem/brainbox"]');

test('BrainBox: Start names both steps; the press says what Profile reads, runs ONE chain, and the card ends matched', async () => {
  const matched = card({ numbers: [num('files', 'counted', 120), num('data files', 'counted', 9), num('kinds of data found', 'counted', 3)],
    button: { state: 'up_to_date', words: 'Up to date', enabled: false, in_flight: false } });
  const { host, document, posts } = await mount({
    cardNow: (finished) => (finished ? matched : card()),
    chainEnd: { status: 'ok', summary: 'Profile data files, then Match data classes · by me · 2 steps run',
      detail: JSON.stringify({ stage: 'finished', steps_run: 2, failed: [] }) } });
  const b = cardEl(host).querySelector('[data-start-run]');
  assert.equal(text(b), 'Profile data files, then Match data classes · 2 steps');
  assert.match(b.getAttribute('title') || b.dataset.help || b.outerHTML, /^Profiles the data files first, then matches them/);
  b.click();
  await tick(60);
  const dialog = document.querySelector('[data-confirm-dialog]');
  assert.ok(dialog, 'said before it starts');
  // S8e: plain words, "<step> needs <step> to run first. Profile reads …".
  assert.match(text(dialog), /Match data classes needs Profile data files to run first\. Profile reads file contents: reads at most 50\.0 MB of each data file/);
  dialog.querySelector('[data-confirm-yes]').click();
  await tick(1400);
  assert.deepEqual(posts.map((p) => p.url), ['filesystems/brainbox/with-prerequisites'], 'one request, no Match of its own');
  assert.deepEqual(posts[0].body, { press: 'match-classes' });
  const c = cardEl(host);
  assert.equal(c.querySelector('[data-start-error]'), null);
  assert.match(text(c), /3 kinds of data found/, 'ends matched: the card is read again after the run');
});

test('a Profile that did not finish: the line names it, the card names the next action, never "Nothing needs you"', async () => {
  const { host, document } = await mount({
    cardNow: () => card(),
    chainEnd: { status: 'error', summary: 'x', detail: JSON.stringify({ stage: 'finished', steps_run: 1,
      failed: ['Profile data files: refused · the mount cannot be reached', 'Match data classes: not run, because Profile data files did not finish'] }) } });
  cardEl(host).querySelector('[data-start-run]').click();
  await tick(60);
  document.querySelector('[data-confirm-dialog] [data-confirm-yes]').click();
  await tick(1400);
  const c = cardEl(host);
  assert.equal(text(c.querySelector('[data-start-line]')), '1 step run · Profile data files did not finish');
  assert.match(text(c.querySelector('[data-start-error]')), /^Profile data files: refused · the mount cannot be reached · Match data classes: not run/);
  // W2b K-5: the next action is the card's one press; it is not said again as a "Next:" line.
  assert.equal(c.querySelector('[data-start-next]'), null);
  assert.equal(text(c.querySelector('[data-start-press] [data-start-button]')), 'Profile data files, then Match data classes · 2 steps');
  assert.doesNotMatch(text(c), /Nothing needs you/);
});

test('a card whose last run failed names the next action and never says "Nothing needs you"', async () => {
  const { host } = await mount({ cardNow: () => card({ last_run_failed: 'refused · No data-file profiles to match yet',
    needs_attention: true, needs_you: [] }), chainEnd: {} });
  const c = cardEl(host);
  // W2b K-5: one line (the reason) and one press (the next action); the raw words are in the fold.
  assert.match(text(c.querySelector('[data-start-reason="failed"]')), /^The last run failed: refused · No data-file profiles/);
  assert.equal(c.querySelector('[data-start-more] [data-start-last-failed]'), null, 'said once');
  assert.equal(c.querySelector('[data-start-next]'), null);
  assert.equal(text(c.querySelector('[data-start-press] [data-start-button]')), 'Profile data files, then Match data classes · 2 steps');
  assert.doesNotMatch(text(c), /Nothing needs you/);
});

test('the done line names the steps that did not finish', async () => {
  makeDomEnvironment();
  ensureLoaderRegistered();
  const { STAGE_SURVEY_WORDS: W } = await import('/static/next/fs-stage-survey.js');
  assert.equal(W.done(6, []), '6 steps run');
  assert.equal(W.done(6, ['Permissions: refused', 'Duplicate files: broke']), '6 steps run · Permissions, Duplicate files did not finish');
  assert.equal(W.done(1, ['Match data classes: No data-file profiles']), '1 step run · Match data classes did not finish');
});
