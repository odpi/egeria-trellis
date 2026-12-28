/** Behavior: W2b part 3, stages own their steps (F-2, G-2, G-5, F-7). SYNTHETIC data only.
 *
 *  Real fs-survey.js and fs-stage-survey.js against a jsdom DOM; only fetch is stubbed.
 *  - Assessment's own steps are shown open, each with its own Run press; Duplicate files can run on its own, and the
 *    press posts the stage survey with that one step (not the whole survey);
 *  - "Derived from the file detail" says each step once: two measures that answer in the same words are one line, and the
 *    header's counts add up to the steps it lists.
 *  The other part 3 pins live beside what they change: the press sets (t71-8c-stage-steps), the override offer on the
 *  capped steps (s8g-c2-hash-override), the layout block once (s8e-stage-evidence, fs-layout-profiles).
 */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { makeDomEnvironment, ensureLoaderRegistered } from './dom-harness.mjs';

const tick = (ms = 40) => new Promise((r) => setTimeout(r, ms));
const text = (el) => el.textContent.replace(/\s+/g, ' ').trim();

const REACH = { state: 're_only', sentence: 'only Resource Explorer can read this path · checked 2026-12-01', surveyor: 'Resource Explorer', decided: true };
const STEP = (id, label, kind = 'analysis') => ({ id, n: 0, label, kind, cost_words: 'reads the walk', estimate: { words: 'not measured yet' } });
const ASSESSMENT = [STEP('hashes', 'Content hashes', 'press'), STEP('suggest', 'Layout suggestions (from names)'), STEP('layout', 'Layout conformance'),
  STEP('permissions', 'Permissions'), STEP('duplicates', 'Duplicate files'), STEP('activity', 'File activity')];
const RES = (measure, state, summary, reason = '') => ({ measure, scope: 'tree', state, state_words: state.replace(/_/g, ' '), summary, reason });
const RAN = (id, name, results) => ({ analysis_id: id, step: id, name, description: '', installed: true, missing_reason: '', run: '2026-12-01T09:00:00', results });
// As the walk found them (G-5): both of Duplicate Files' measures, and both of File Permissions', answer in the same words.
const DERIVED = { steps: [
  RAN('fs_activity', 'File Activity', [RES('fs_activity', 'measured', '12 files changed in 30 days'), RES('fs_access_activity', 'not_established', 'no access times', 'the mount keeps no access times')]),
  RAN('fs_duplicates', 'Duplicate Files', [RES('fs_duplicates', 'not_established', 'no content hashes', 'the walk kept no content hashes'),
    RES('fs_duplicates_elsewhere', 'not_established', 'no content hashes', 'the walk kept no content hashes')]),
  RAN('fs_layout_conformance', 'File System Layout Conformance', [RES('fs_layout_conformance', 'not_established', 'no layout profile chosen')]),
  RAN('fs_layout_suggest', 'File System Layout Suggestions', [RES('fs_layout_suggest', 'nothing_found', 'no layout resembles this folder')]),
  RAN('fs_permissions', 'File Permissions', [RES('fs_permissions', 'not_established', 'owners not read over SMB', 'the mount does not report owners'),
    RES('world_readable_sensitive', 'not_established', 'owners not read over SMB', 'the mount does not report owners')]),
] };
const VIEW = () => ({ state: 'measured', reach: REACH, leads: REACH.surveyor, surveyor: 'Resource Explorer', surveyed_at: '2026-12-01T08:00:00',
  results: { measured: true, counts: { files: 40 }, times: {}, inaccessible: { count: 0 }, file_types: [], extensions: [] },
  price: { priced: false, words: 'not priced' }, extensions: { rows: { kept: true, files: 40 }, led_by: 're', hashing: { off: true } },
  derived: DERIVED,
  stage_surveys: { rule: 'any survey can run at any stage', threshold_minutes: 10, stages: [
    { stage: 'assessment', label: 'Assessment', default: false, ask: false, estimate: { words: 'about 2 minutes' }, steps: ASSESSMENT }] } });

async function mount() {
  const { document, window } = makeDomEnvironment();
  const calls = [];
  globalThis.fetch = async (url, options = {}) => {
    const u = String(url);
    const method = (options.method || 'GET').toUpperCase();
    calls.push({ method, url: u, body: options.body ? JSON.parse(options.body) : undefined });
    const ok = (b) => ({ ok: true, status: 200, json: async () => b });
    if (method === 'GET' && /\/folder-survey$/.test(u)) return ok(VIEW());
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

test('Assessment\'s six steps are listed, each with its own Run press', async () => {
  const { host } = await mount();
  const list = host.querySelector('[data-fs-stage-steps]');
  const rows = [...list.querySelectorAll('[data-fs-stage-step]')];
  assert.deepEqual(rows.map((li) => li.dataset.fsStageStep), ASSESSMENT.map((s) => s.id));
  for (const li of rows) {
    const b = li.querySelectorAll('[data-fs-step-run]');
    assert.equal(b.length, 1, li.dataset.fsStageStep);
    assert.equal(text(b[0]), 'Run');
    assert.equal(b[0].disabled, false);
  }
  assert.match(host.querySelector('[data-fs-step-run="duplicates"]').title, /^Runs only "Duplicate files"/);
});

test('Duplicate files runs on its own: its press posts the Assessment survey with that one step', async () => {
  const { host, calls } = await mount();
  host.querySelector('[data-fs-step-run="duplicates"]').click();
  await tick(120);
  const posts = calls.filter((c) => c.method === 'POST' && /\/stage-survey$/.test(c.url));
  assert.equal(posts.length, 1);
  assert.deepEqual(posts[0].body, { stage: 'assessment', step: 'duplicates' });
});

test('a step the survey would skip says what its own Run does, and asks first by its own cost', async () => {
  const hashes = ASSESSMENT[0];
  const kept = hashes.estimate;
  const alone = { words: 'the survey uses the file detail of 08:00 UTC · Run hashes the files again (about 2 hours)', cost: 'about 2 hours', ask: true };
  hashes.estimate = { words: 'uses the file detail of 08:00 UTC · the files are not listed again', reused: true, seconds: 0, alone };
  try {
    const { host, calls } = await mount();
    const row = host.querySelector('[data-fs-stage-step="hashes"]');
    assert.equal(text(row.querySelector('[data-fs-stage-estimate]')), alone.words);
    row.querySelector('[data-fs-step-run="hashes"]').click();
    await tick(120);
    assert.equal(calls.filter((c) => c.method === 'POST' && /\/stage-survey$/.test(c.url)).length, 0, 'nothing starts before the answer');
    const page = text(host.ownerDocument.body);
    assert.match(page, /Run Content hashes\?/);
    assert.match(page, /This step's measured cost is about 2 hours, above the 10-minute mark/);
  } finally { hashes.estimate = kept; }
});

test('"Derived from the file detail" says each step once, and its header counts add up to the steps', async () => {
  const { host } = await mount();
  const sec = host.querySelector('details[data-fs-section="derived"]');
  const steps = [...sec.querySelectorAll('[data-fs-step]')];
  assert.equal(steps.length, 5);
  assert.equal(steps.filter((s) => /Duplicate Files/.test(text(s))).length, 1);
  assert.equal(host.querySelectorAll('[data-fs-step="fs_duplicates"] [data-fs-result]').length, 1, 'the same words, said once');
  assert.equal(host.querySelectorAll('[data-fs-step="fs_permissions"] [data-fs-result]').length, 1);
  assert.equal(host.querySelectorAll('[data-fs-step="fs_activity"] [data-fs-result]').length, 2, 'different answers are both said');
  const answer = text(sec.querySelector('[data-fs-section-answer]'));
  assert.equal(answer, '· 5 steps · 1 measured · 1 nothing found · 3 not established · derived · 2026-12-01');
  const counted = [...answer.matchAll(/(\d+) (?:measured|nothing found|not established|not applicable|not yet run|not installed)/g)]
    .reduce((n, m) => n + Number(m[1]), 0);
  assert.equal(counted, steps.length, 'the counts add up to the rows');
});
