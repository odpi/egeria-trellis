/** Behavior: W2b part 4, absence is not an answer (H-6, F-9, G-4). SYNTHETIC data only.
 *
 *  Real start-view.js, fs-survey.js, fs-stage-survey.js, publish-table.js and app.js against a jsdom DOM.
 *  - a resource whose newest match predates its newest survey says "not matched since the last survey", and is not
 *    "Up to date";
 *  - a capped hash pass says "covers N%" on the survey line, on the content-hash step and in the Publish table;
 *  - a reading whose answer is "there are none" is ∅ nothing found, never a ✓.
 */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { makeDomEnvironment, ensureLoaderRegistered } from './dom-harness.mjs';

ensureLoaderRegistered();
const text = (el) => el.textContent.replace(/\s+/g, ' ').trim();

async function dom() {
  const { document, window } = makeDomEnvironment();
  globalThis.location = window.location; globalThis.getComputedStyle = window.getComputedStyle.bind(window); globalThis.history = window.history;
  globalThis.fetch = async () => ({ ok: true, status: 200, json: async () => ({}) });
  (await import('/static/next/app.js')).state.me = { user_id: 'cora' };
  const host = document.createElement('div');
  document.body.appendChild(host);
  return host;
}

// The server's card for a database matched 60 days ago and surveyed 45 days ago (start_summary: MATCH_OLDER, matched
// false, so the button is Match).
const OLDER = {
  kind: 'db', slug: 'sales', status: [], status_words: '', in_flight: false, in_flight_words: '', published: true, stale: { stale: false },
  numbers: [{ label: 'tables', state: 'counted', value: 71, words: '71' }, { label: 'columns', state: 'counted', value: 486, words: '486' },
    { label: 'kinds of data found', state: 'match_older', value: null, words: 'not matched since the last survey' }],
  needs_you: [], needs_attention: true,
  button: { state: 'match', words: 'Match data classes', enabled: true, in_flight: false, run: 'database_class_match', steps: [] },
};

test('H-6: a match older than the newest survey says so, and the resource is not "Up to date"', async () => {
  const host = await dom();
  const sv = await import('/static/next/start-view.js');
  assert.deepEqual(sv.cardReasons(OLDER).map((r) => [r.kind, r.words]), [['not_matched', 'not matched since the last survey']]);
  host.innerHTML = sv.cardBodyHtml(OLDER, {}, 'list');
  assert.equal(text(host.querySelector('[data-start-reason]')), 'not matched since the last survey');
  assert.equal(host.querySelector('[data-start-up-to-date]'), null);
  assert.equal(text(host.querySelector('[data-start-press] button')), 'Match data classes');
  const kinds = host.querySelector('[data-start-number="kinds of data found"]');
  assert.equal(kinds.dataset.numberState, 'match_older');
  assert.ok(!/none found/.test(text(host)), 'never "none found"');
});

const CAPPED = { state: 'capped', percent_bytes: '5%', words: 'capped: covers 5% of bytes · hashed 120 of 2,400 files' };
const STEP = (id, label, kind = 'analysis', content = '') => ({ id, n: 0, label, kind, content, cost_words: 'reads every file', estimate: { words: 'not measured yet' } });
const VIEW = { state: 'measured', reach: { state: 're_only', sentence: 'only Resource Explorer can read this path', surveyor: 'Resource Explorer', decided: true },
  surveyor: 'Resource Explorer', results: { measured: true, counts: { files: 2400 }, times: {}, inaccessible: { count: 0 }, file_types: [], extensions: [] },
  price: { priced: false, words: 'not priced' }, derived: { steps: [] },
  extensions: { rows: { kept: true, files: 2400 }, led_by: 're', hashing: { off: false, coverage: CAPPED } },
  stage_surveys: { rule: 'any survey can run at any stage', threshold_minutes: 10, stages: [
    { stage: 'assessment', label: 'Assessment', ask: false, estimate: { words: 'about 11–12 minutes, as its last run here' },
      steps: [STEP('hashes', 'Content hashes', 'press', 'hashes'), STEP('duplicates', 'Duplicate files')] },
    { stage: 'analysis', label: 'Analysis', ask: false, estimate: { words: 'about 2 minutes' }, steps: [STEP('profile', 'Profile data files', 'press')] }] } };

test('G-4: a capped hash pass says its coverage as the result of the content-hash step, and on Duplicate files', async () => {
  const host = await dom();
  const fs = await import('/static/next/fs-survey.js');
  host.innerHTML = fs.folderSurveyCardHtml(VIEW, { stage: 'assessment' });
  const line = host.querySelector('[data-fs-stage-cost]').parentElement;
  assert.match(text(line), /before it starts: about 11–12 minutes, as its last run here/);
  assert.equal(host.querySelector('[data-fs-stage-step="hashes"]').dataset.fsStepResultState, 'part');
  assert.match(text(host.querySelector('[data-fs-stage-step="hashes"] [data-fs-step-result]')), /covers 5% of bytes/);
  // A survey that does not hash says nothing about hashes.
  host.innerHTML = fs.folderSurveyCardHtml(VIEW, { stage: 'analysis' });
  assert.doesNotMatch(text(host.querySelector('[data-fs-stage-survey]')), /covers 5% of bytes/);
});

test('G-4: the Publish table carries the same words, so a capped zero is never a plain zero', async () => {
  await dom();
  const pt = await import('/static/next/stages/publish-table.js');
  const row = { analysis_id: 'fs_duplicates', analysis: 'Duplicate Files', measure: 'fs_duplicates', locator: 'fs_duplicates:fs_duplicates',
    unit: 'count', value: 0, value_words: '0', state: 'nothing_found', as_of: '2026-12-14', confidence: { form: 'exact', words: 'exact' },
    scope: 'resource', writes_as: { route: 'generic', words: 'generic measure', writable: true }, choice: null, published: null,
    coverage: 'compared 120 of 2,400 files (5% of bytes)' };
  const host = document.createElement('table');
  host.innerHTML = pt.rowHtml(row, true, 'filesystem');
  assert.equal(text(host.querySelector('[data-publish-coverage]')), 'compared 120 of 2,400 files (5% of bytes)');
  host.innerHTML = pt.rowHtml({ ...row, coverage: '' }, true, 'filesystem');
  assert.equal(host.querySelector('[data-publish-coverage]'), null, 'a full comparison adds nothing');
});

test('F-9: a reading whose answer is "there are none" is ∅ nothing found, never ✓', async () => {
  await dom();
  const app = await import('/static/next/app.js');
  const board = (results) => ({ status: 'done', board: { has_results: true, result_state: 'has_results', analyses: [{ analysis_id: 'narrative_heads', results }] } });
  assert.equal(app.boardStateKey(board({ run_at: '2026-12-14', files_read: 0, folders_with_narrative: 0, state: 'nothing_found' })), 'nothing');
  assert.equal(app.boardStateKey(board({ run_at: '2026-12-14', files_read: 4, folders_with_narrative: 2 })), 'measured');
});
