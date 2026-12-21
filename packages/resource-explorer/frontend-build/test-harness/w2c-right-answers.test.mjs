/** Behavior: W2c, right answers on Assessment. SYNTHETIC data only.
 *
 *  - Duplicate files with no content hashes says what it needs first and offers both, as one chain, after one confirm;
 *  - a step that would say the same again has no Run press, and says why once;
 *  - an earlier walk's capped hash pass still shows its coverage and "Go beyond the limits", and names that walk.
 */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { makeDomEnvironment, ensureLoaderRegistered } from './dom-harness.mjs';

const tick = (ms = 40) => new Promise((r) => setTimeout(r, ms));
const text = (el) => el.textContent.replace(/\s+/g, ' ').trim();

const REACH = { state: 're_only', sentence: 'only Resource Explorer can read this path · checked 2026-12-01', surveyor: 'Resource Explorer', decided: true };
const STEP = (id, label, kind = 'analysis') => ({ id, n: 0, label, kind, cost_words: 'reads the walk', estimate: { words: 'not measured yet' } });
const ASSESSMENT = [STEP('hashes', 'Content hashes', 'press'), STEP('suggest', 'Layout suggestions (from names)'), STEP('layout', 'Layout conformance'),
  { ...STEP('permissions', 'Permissions'), no_run: 'running it again will not change this' },
  { ...STEP('duplicates', 'Duplicate files'), needs_first: { for: 'duplicates', label: 'Content hashes', words: 'Content hashes, then Duplicate files · 2 steps',
    reads: 'Content hashes reads file contents: at most 2.1 GB or 300 s of hashing · not measured yet' } }, STEP('activity', 'File activity')];
const RES = (measure, state, summary, reason = '') => ({ measure, scope: 'tree', state, state_words: state.replace(/_/g, ' '), summary, reason });
const RAN = (id, name, results) => ({ analysis_id: id, step: id, name, description: '', installed: true, missing_reason: '', run: '2026-12-01T09:00:00', results });
// As the walk found them (G-5): both of Duplicate Files' measures, and both of File Permissions', answer in the same words.
const DERIVED = { steps: [
  RAN('fs_activity', 'File Activity', [RES('fs_activity', 'measured', '12 files changed in 30 days'), RES('fs_access_activity', 'not_established', 'no access times', 'the mount keeps no access times')]),
  RAN('fs_duplicates', 'Duplicate Files', [RES('fs_duplicates', 'not_established', 'no content hashes', 'the walk kept no content hashes'),
    RES('fs_duplicates_elsewhere', 'not_established', 'no content hashes', 'the walk kept no content hashes')]),
  RAN('fs_layout_conformance', 'File System Layout Conformance', [RES('fs_layout_conformance', 'not_established', 'no layout profile chosen')]),
  RAN('fs_layout_suggest', 'File System Layout Suggestions', [RES('fs_layout_suggest', 'nothing_found', 'no layout resembles this folder')]),
  RAN('fs_permissions', 'File Permissions', [RES('fs_permissions', 'not_established', 'owners not read over SMB', 'owners not read over SMB')]),
] };
const VIEW = (hashing = { off: true }) => ({ state: 'measured', reach: REACH, leads: REACH.surveyor, surveyor: 'Resource Explorer', surveyed_at: '2026-12-01T08:00:00',
  results: { measured: true, counts: { files: 40 }, times: {}, inaccessible: { count: 0 }, file_types: [], extensions: [] },
  price: { priced: false, words: 'not priced' }, extensions: { rows: { kept: true, files: 40 }, led_by: 're', hashing },
  derived: DERIVED,
  stage_surveys: { rule: 'any survey can run at any stage', threshold_minutes: 10, stages: [
    { stage: 'assessment', label: 'Assessment', default: false, ask: false, estimate: { words: 'about 2 minutes' }, steps: ASSESSMENT }] } });

async function mount(hashing) {
  const { document, window } = makeDomEnvironment();
  const calls = [];
  globalThis.fetch = async (url, options = {}) => {
    const u = String(url);
    const method = (options.method || 'GET').toUpperCase();
    calls.push({ method, url: u, body: options.body ? JSON.parse(options.body) : undefined });
    const ok = (b) => ({ ok: true, status: 200, json: async () => b });
    if (method === 'GET' && /\/folder-survey$/.test(u)) return ok(VIEW(hashing));
    if (method === 'POST' && /\/with-prerequisites$/.test(u)) return ok({ status: 'started', activity_id: 'act-1', run_id: 'r-1' });
    if (method === 'GET' && /hash-beyond-limits$/.test(u)) return ok({ offered: true, can_press: true, files: 4, bytes: 400, what: 'hashes 4 files', estimate: 'not measured here yet; could take hours', source: 'reads from the source; writes nothing', ceiling: 'at most 100.0 GB', confirm: 'One run only.' });
    if (method === 'POST' && /\/stage-survey$/.test(u)) return ok({ status: 'started', activity_id: 'act-1', run_id: 'r-1' });
    if (method === 'GET' && /\/api\/activity\/act-1/.test(u)) return ok({ id: 'act-1', status: 'ok', summary: '1 step run', target: { steps: [] } });
    if (method === 'GET' && /\/api\/activity\/\?/.test(u)) return ok([]);
    return ok({});
  };
  ensureLoaderRegistered();
  globalThis.location = window.location; globalThis.getComputedStyle = window.getComputedStyle.bind(window); globalThis.history = window.history;
  (await import('/static/re-api.js')).clearCache();
  (await import('/static/next/app.js')).state.me = { user_id: 'cora' };
  const fs = await import('/static/next/fs-survey.js');
  const host = document.createElement('div');
  document.body.appendChild(host);
  await fs.mountFolderSurvey(host, 'tree', { stage: 'assessment' });
  await tick(80);
  return { host, calls };
}

test('Duplicate files offers Content hashes first, and runs both as one chain', async () => {
  const { host, calls } = await mount();
  const li = host.querySelector('[data-fs-stage-step="duplicates"]');
  assert.match(text(li), /needs Content hashes first/);
  assert.equal(li.querySelector('[data-fs-step-run]'), null, 'no Run that could only find nothing');
  li.querySelector('[data-fs-step-both]').click();
  await tick();
  const asked = text(document.body);
  assert.match(asked, /Duplicate files needs Content hashes to run first/);
  assert.match(asked, /not measured yet/);
  assert.equal(calls.filter((c) => c.method === 'POST').length, 0, 'nothing starts before the confirm');
  [...document.querySelectorAll('button')].find((b) => text(b) === 'Run both' && !b.dataset.fsStepBoth).click();
  await tick(120);
  const sent = calls.filter((c) => /with-prerequisites$/.test(c.url));
  assert.equal(sent.length, 1);
  assert.equal(sent[0].body.press, 'duplicates');
});

test('a step that would say the same again has no press, and its reason is said once', async () => {
  const { host } = await mount();
  const li = host.querySelector('[data-fs-stage-step="permissions"]');
  assert.equal(li.querySelector('button'), null);
  assert.match(text(li), /running it again will not change this/);
  const said = text(host.querySelector('[data-fs-step="fs_permissions"]'));
  assert.equal(said.split('owners not read over SMB').length - 1, 1, said);
});

test('an earlier capped hash pass still shows, with its walk, after a walk that did not hash', async () => {
  const { host } = await mount({ off: false, hashed_files: 2, limit_bytes: 100, from_walk: '2026-11-30T08:00:00',
    coverage: { state: 'capped', words: 'capped: covers 5% of bytes · hashed 2 of 6 files' } });
  const li = host.querySelector('[data-fs-stage-step="hashes"]');
  assert.match(text(li), /covers 5% of bytes/);
  assert.match(text(li), /from the hash pass of 2026-11-30 08:00 UTC; the walk after it did not hash/);
  assert.ok(li.querySelector('[data-fs-hash-override-act]'), 'Go beyond the limits is offered');
});

test('Home: a card with something waiting offers that thing, never an Up to date tick', async () => {
  const { document } = makeDomEnvironment();
  ensureLoaderRegistered();
  const sv = await import('/static/next/start-view.js');
  const link = { type: 'db', resource: 'x', stage: 'curate', tab: 'curate_describe', section: 'description' };
  const host = document.createElement('div');
  const button = { state: 'attend', words: 'Add a description', link, enabled: true, in_flight: false };
  host.innerHTML = sv.buttonHtml(button);
  const b = host.querySelector('button[data-start-button="attend"]');
  assert.equal(text(b), 'Add a description');
  assert.ok(b.dataset.startLink.includes('description') && b.title);
  assert.equal(host.querySelector('[data-start-up-to-date]'), null);
  assert.equal(sv.cardState({ needs_attention: true, needs_you: [], button }), 'needs');
});

test('By analysis and Questions: a run that found nothing, or could not tell, is not ticked', async () => {
  makeDomEnvironment();
  ensureLoaderRegistered();
  const app = await import('/static/next/app.js');
  const board = (state) => ({ status: 'ok', board: { id: 'x', has_results: true, analyses: [{ analysis_id: 'x', results: { measurement_rows: [{}], ...(state ? { _status: { state } } : {}) } }] } });
  assert.equal(app.boardStateKey(board('nothing_found')), 'nothing');
  assert.equal(app.boardStateKey(board('not_established')), 'not_established');
  assert.equal(app.boardStateKey(board('')), 'measured');
  const env = (...states) => ({ answerable: true, facts: states.map((state) => ({ state, is_known: true })) });
  assert.equal(app.rowState({ kind: 'analysis' }, env('nothing_found')), 'nothing');
  assert.equal(app.rowState({ kind: 'analysis' }, env('nothing_found', 'measured')), 'answered');
});
