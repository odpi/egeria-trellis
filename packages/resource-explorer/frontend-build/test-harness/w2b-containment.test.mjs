/** Behavior: W2b part 2, containment (G-1). SYNTHETIC data only.
 *
 *  Real fs-survey.js, fs-stage-survey.js and sections.js against a jsdom DOM. What belongs to something sits visibly
 *  inside it, under one shared left rule (sections.js CONTAINED):
 *  - on a stage page the stage survey block CONTAINS its steps, the stage's presses and its result sections (they
 *    were its peers: "Assessment survey" over "Assessment steps");
 *  - a step contains its details and results;
 *  - a result section contains its rows.
 */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { makeDomEnvironment, ensureLoaderRegistered } from './dom-harness.mjs';

ensureLoaderRegistered();
const text = (el) => el.textContent.replace(/\s+/g, ' ').trim();

const REACH = { state: 're_only', sentence: 'only Resource Explorer can read this path · checked 2026-12-01', surveyor: 'Resource Explorer', decided: true };
// Assessment's steps as filesystem_stage_surveys.STEPS gives them where Resource Explorer leads (six).
const ASSESSMENT = ['Content hashes', 'Layout suggestions (from names)', 'Layout conformance', 'Permissions', 'Duplicate files', 'File activity'];
const PLAN = (stage, labels) => ({ stage, label: stage[0].toUpperCase() + stage.slice(1), default: false, ask: false,
  estimate: { seconds: 690, words: 'about 11–12 minutes, as its last run here' },
  steps: labels.map((label, i) => ({ id: `${stage}-${i}`, n: i + 1, label, kind: 'step', cost_words: 'reads every file', estimate: { words: 'not measured yet' } })) });
const STEP = (id, name, results) => ({ analysis_id: id, step: id, name, description: '', installed: true, missing_reason: '',
  run: '2026-12-01T09:00:00', results });
const VIEW = () => ({
  state: 'measured', reach: REACH, leads: REACH.surveyor, surveyor: 'Resource Explorer', surveyed_at: '2026-12-01T08:00:00',
  results: { measured: true, counts: { files: 40, subdirectories: 3, total_size_bytes: 1000, file_types: 2 }, times: {},
    inaccessible: { count: 0 }, file_types: [{ name: 'CSV Data File', count: 30 }], extensions: [] },
  price: { priced: false, words: 'not priced' },
  derived: { steps: [
    STEP('fs_permissions', 'File Permissions', [{ measure: 'world_writable', state: 'measured', state_words: 'measured', summary: '0 world-writable files' }]),
    STEP('fs_duplicates', 'Duplicate Files', [{ measure: 'duplicate_groups', state: 'not_established', state_words: 'not established',
      summary: 'no content hashes', reason: 'the walk kept no content hashes' }]),
    STEP('fs_activity', 'File Activity', [{ measure: 'recent_files', state: 'measured', state_words: 'measured', summary: '12 files changed in 30 days' }]),
    { ...STEP('fs_layout_conformance', 'Layout Conformance', []), run: null },
  ] },
  stage_surveys: { rule: 'any survey can run at any stage', stages: [PLAN('scouting', ['Check', 'Detail every file (names, sizes and times only)']),
    PLAN('assessment', ASSESSMENT)] },
});

async function card(opts) {
  const { document } = makeDomEnvironment();
  globalThis.fetch = async () => ({ ok: true, status: 200, json: async () => ({}) });
  const app = await import('/static/next/app.js');
  app.state.me = { user_id: 'alice' };
  const fs = await import('/static/next/fs-survey.js');
  const host = document.createElement('div');
  document.body.appendChild(host);
  host.innerHTML = fs.folderSurveyCardHtml(VIEW(), opts);
  return { host, sections: await import('/static/next/sections.js') };
}
const ruled = (el, CONTAINED) => CONTAINED.split(' ').every((c) => el.classList.contains(c));

test('on Assessment, the six steps sit inside the survey block, and each step\'s details sit inside the step', async () => {
  const { host, sections } = await card({ stage: 'assessment' });
  const survey = host.querySelector('[data-fs-stage-survey="assessment"]');
  assert.ok(survey);
  assert.deepEqual([...survey.querySelectorAll('[data-fs-stage-steps] li')].map(text).map((t) => t.split(' · ')[0]), ASSESSMENT);
  assert.ok(ruled(survey.querySelector('[data-fs-stage-steps] ol').parentElement, sections.CONTAINED), 'the step list is under the rule');
  // The stage's presses and its results are inside the survey block, under its rule: no longer its peers.
  const inner = survey.querySelector(':scope > [data-fs-stage-inner]');
  assert.ok(inner && ruled(inner, sections.CONTAINED));
  assert.ok(inner.querySelector('[data-fs-stage-steps-row="assessment"]'), 'the "Assessment steps" row is inside');
  assert.ok(inner.querySelector('details[data-fs-section="derived"]'), 'the results are inside');
  assert.equal(host.querySelectorAll('#fs-folder-survey > *').length, 1, 'the card holds one block: the survey');
  // Each step that ran holds its results; the reason a result is absent sits inside the result.
  for (const id of ['fs_permissions', 'fs_duplicates', 'fs_activity']) {
    const step = host.querySelector(`[data-fs-step="${id}"]`);
    const body = step.querySelector(':scope > [data-fs-step-body]');
    assert.ok(body && ruled(body, sections.CONTAINED), id);
    assert.ok(body.querySelector('[data-fs-result]'), `${id}: its result is inside the step`);
  }
  assert.match(text(host.querySelector('[data-fs-step="fs_duplicates"] [data-fs-result]')), /the walk kept no content hashes/);
  assert.equal(host.querySelector('[data-fs-step="fs_layout_conformance"] [data-fs-step-body]'), null, 'nothing run, nothing to hold');
});

test('a result section contains its rows, under the same rule', async () => {
  const { host, sections } = await card({ stage: 'assessment' });
  for (const d of host.querySelectorAll('details[data-fs-section]')) {
    const body = d.querySelector(':scope > [data-fs-section-body]');
    assert.ok(body && ruled(body, sections.CONTAINED), d.dataset.fsSection);
    assert.equal([...d.children].filter((c) => c.tagName !== 'SUMMARY').length, 1, `${d.dataset.fsSection}: everything under its heading is inside`);
  }
});

test('with no stage (the card on its own) nothing is wrapped in a survey block', async () => {
  const { host } = await card({});
  assert.equal(host.querySelector('[data-fs-stage-survey]'), null);
  assert.equal(host.querySelector('[data-fs-stage-inner]'), null);
  assert.ok(host.querySelector('#fs-folder-survey > [data-fs-stage-steps-row]'));
});
