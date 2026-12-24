/** Behavior: W2c D5, "Survey & Results" for file systems. SYNTHETIC data only.
 *  Each step is listed once with its last result, date and press; what it opened to before is inside its row; a run that
 *  found nothing, could not tell or was never made is never ticked; the old By analysis link opens this tab. */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { makeDomEnvironment, ensureLoaderRegistered } from './dom-harness.mjs';

const text = (el) => (el ? el.textContent.replace(/\s+/g, ' ').trim() : '');
const STEP = (id, label, kind = 'analysis', more = {}) => ({ id, n: 0, label, kind, cost_words: 'stored', estimate: { words: 'not measured yet' }, ...more });
const PLAN = (stage, steps, more = {}) => ({ rule: '', threshold_minutes: 10, stages: [{ stage, label: stage, estimate: { words: 'not measured yet' }, steps, ...more }] });
const REACH = { state: 're_only', sentence: 'only Resource Explorer can read this path · checked 2026-12-14', checked_date: '2026-12-14', surveyor: 'Resource Explorer' };
const D = (analysis_id, run, results = []) => ({ step: analysis_id, analysis_id, name: analysis_id, installed: true, run, results });
const R = (state, summary) => ({ measure: 'm', state, state_words: state, summary });
const BASE = { state: 'none', reach: REACH, leads: REACH.surveyor, results: null, extensions: null, derived: { steps: [] } };
const ASSESS = [STEP('permissions', 'Permissions', 'analysis', { analysis_id: 'fs_permissions' }), STEP('duplicates', 'Duplicate files', 'analysis', { analysis_id: 'fs_duplicates' }),
  STEP('activity', 'File activity', 'analysis', { analysis_id: 'fs_activity' }), STEP('layout', 'Layout conformance', 'analysis', { analysis_id: 'fs_layout_conformance' })];
const ASSESS_VIEW = { ...BASE, stage_surveys: PLAN('assessment', ASSESS), layout_profiles: { chosen: [], available: [] }, derived: { steps: [
  D('fs_permissions', '2026-12-14T15:23:00', [R('not_established', 'owners not read')]), D('fs_duplicates', '2026-12-13T09:00:00', [R('nothing_found', '0 copies')]),
  D('fs_activity', '2026-12-14T15:23:00', [R('not_applicable', 'no'), R('measured', '3 changed this month')]), D('fs_layout_conformance', '')] } };

async function dom() {
  const { document, window } = makeDomEnvironment();
  ensureLoaderRegistered();
  globalThis.location = window.location; globalThis.getComputedStyle = window.getComputedStyle.bind(window); globalThis.history = window.history;
  const fs = await import('/static/next/fs-survey.js');
  const host = document.createElement('div');
  document.body.appendChild(host);
  return { host, fs };
}
const row = (host, id) => host.querySelector(`[data-fs-stage-step="${id}"]`);

test('each step once: result, date and press; only an answer is ticked', async () => {
  const { host, fs } = await dom();
  host.innerHTML = fs.folderSurveyCardHtml(ASSESS_VIEW, { stage: 'assessment' });
  const seen = Object.fromEntries(ASSESS.map((s) => [s.id, [row(host, s.id).dataset.fsStepResultState, text(row(host, s.id).querySelector('.font-glyph'))]]));
  assert.deepEqual(seen, { permissions: ['cannot', '–'], duplicates: ['none', '–'], activity: ['found', '✓'], layout: ['not_run', '○'] });
  assert.match(text(row(host, 'activity')), /3 changed this month 2026-12-14 15:23 UTC/);
  assert.match(text(row(host, 'layout')), /choose a layout first/);
  assert.equal(text(host.querySelector('[data-fs-stage-summary]')), '4 steps · 2 have a result · from different days: each row gives its own');
  // What could not be measured, or found nothing, is said by its closed line only: nothing under it repeats the sentence.
  for (const [a, k] of [['fs_permissions', 0], ['fs_duplicates', 0], ['fs_activity', 1]]) assert.equal(host.querySelectorAll(`[data-fs-step="${a}"]`).length, k, a);
  assert.equal(host.querySelector('[data-fs-act="derive"]'), null, 'no second press for the same steps');
});

test('a derived step the stage does not name still shows, with its press', async () => {
  const { host, fs } = await dom();
  const view = { ...ASSESS_VIEW, stage_surveys: PLAN('assessment', ASSESS.slice(0, 3)) };
  host.innerHTML = fs.folderSurveyCardHtml(view, { stage: 'assessment' });
  assert.equal(host.querySelectorAll('[data-fs-step="fs_layout_conformance"]').length, 1);
});

test('a walk that read no README says so, and its file detail counts as its result', async () => {
  const { host, fs } = await dom();
  const view = { ...BASE, state: 'none', results: null, stage_surveys: PLAN('scouting', [STEP('walk', 'Detail every file', 'press', { press: 'survey' })]),
    extensions: { surveyed_at: '2026-12-14T15:23:00', rows: { kept: true, files: 32 }, narratives: [], narratives_summary: { heads_read: false } } };
  host.innerHTML = fs.folderSurveyCardHtml(view, { stage: 'scouting' });
  assert.equal(row(host, 'walk').dataset.fsStepResultState, 'found');
  assert.match(text(row(host, 'walk')), /32 files 2026-12-14 15:23 UTC/);
  assert.match(text(row(host, 'walk')), /README-type files not read by this walk/);
  assert.doesNotMatch(text(row(host, 'walk')), /no README-type file found/);
});

test('README heads read by an earlier walk stay the result after a walk that read none', async () => {
  const { host, fs } = await dom();
  const plan = PLAN('discovery', [STEP('heads', 'README heads', 'press', { press: 'survey' })]);
  const view = { ...BASE, stage_surveys: plan, narrative_heads: { at: '2026-12-10T08:00:00', files_read: 1, folders: 1, not_shown: 0,
    entries: [{ folder: 'a', file: 'README.md', title: 'About a', stated_by: 'README.md' }] } };
  host.innerHTML = fs.folderSurveyCardHtml(view, { stage: 'discovery' });
  assert.match(text(row(host, 'heads')), /read the start of 1 file in 1 folder 2026-12-10 08:00 UTC/);
  assert.match(text(row(host, 'heads')), /About a/);
  host.innerHTML = fs.folderSurveyCardHtml({ ...view, narrative_heads: null }, { stage: 'discovery' });
  assert.equal(row(host, 'heads').dataset.fsStepResultState, 'not_run');
});

test('a view from an older server, without the new facts, still draws', async () => {
  const { host, fs } = await dom();
  const plan = PLAN('discovery', [STEP('heads', 'README heads', 'press', { press: 'survey' }), STEP('contents', 'Kinds of content', 'press', { press: 'discovery-contents' })]);
  host.innerHTML = fs.folderSurveyCardHtml({ ...BASE, stage_surveys: plan, discovery_contents: { ready: true } }, { stage: 'discovery' });
  assert.deepEqual(['heads', 'contents'].map((i) => row(host, i).dataset.fsStepResultState), ['not_run', 'not_run']);
  assert.equal(text(host.querySelector('[data-fs-stage-summary]')), '2 steps · none has a result yet');
});

test('the tab: joined on a file system\'s four stages only, and an old link opens it', async () => {
  await dom();
  const t = await import('/static/next/stages/stage-tabs.js');
  assert.equal(t.tabThatHolds('by_analysis', 'assessment', 'filesystem'), 'survey');
  assert.equal(t.tabThatHolds('dashboard', 'scouting', 'filesystem'), 'survey');
  assert.equal(t.tabThatHolds('by_analysis', 'enrichment', 'filesystem'), 'by_analysis');
  assert.equal(t.tabThatHolds('by_analysis', 'assessment', 'db'), 'survey');
  assert.equal(t.tabThatHolds('by_analysis', 'assessment', 'repo'), 'by_analysis');
  assert.equal(t.tabThatHolds('questions', 'assessment', 'filesystem'), 'questions');
});

const MATCH = (m) => ({ class_match: { run: { words: 'words of the run', columns: 4, files: 2, catalog: { available: true }, verdicts: {}, matched: 0, ran_at: '2026-12-14T15:23:00', ...m } } });
const PROFILE = (counts) => ({ file_profiles: { run: { words: 'words of the run', run_id: '2026-12-14T15:23:00', counts } } });
const READ = (outcomes) => ({ narrative_docs: { run: { words: 'words of the run', ran_at: '2026-12-14T15:23:00', outcomes } } });
const HASHED = (h) => ({ extensions: { surveyed_at: '2026-12-14T15:23:00', hashing: h } });
const LOOKED = (d) => ({ discovery_contents: { ready: true, at: '2026-12-14T15:23:00', ...d } });
for (const [id, name, view, state, words] of [
  ['match', "Egeria's data classes could not be read", MATCH({ catalog: { available: false, unavailable_reason: "Egeria's data classes could not be read" } }), 'cannot', /^Egeria's data classes could not be read$/],
  ['match', 'no column matched', MATCH({ verdicts: { no_match: 4 } }), 'none'],
  ['match', 'every column was inconclusive', MATCH({ verdicts: { inconclusive: 4 } }), 'cannot'],
  ['match', 'there was no column', MATCH({ columns: 0 }), 'none', /no column to match/],
  ['match', 'a column matched', MATCH({ matched: 1 }), 'found'],
  ['match', 'a column matched, then the files changed', MATCH({ matched: 1, stale: true }), 'old', /the files changed since/],
  ['profile', 'four files could not be read', PROFILE({ files: 4, profiled: 0, not_read: 4 }), 'cannot'],
  ['profile', 'Egeria has not answered', PROFILE({ files: 4, profiled: 0, submitted: 4 }), 'cannot', /4 files sent to Egeria, not answered yet/],
  ['profile', 'there was no data file', PROFILE({ files: 0, profiled: 0 }), 'none', /no data file to profile/],
  ['profile', 'files were profiled', PROFILE({ files: 4, profiled: 3 }), 'found'],
  ['narratives', 'every file was too large', READ({ read: 0, too_large: 2 }), 'cannot'],
  ['narratives', 'there was nothing to read', READ({}), 'none'],
  ['narratives', 'files were read', READ({ read: 2 }), 'found'],
  ['contents', 'the walk found no files', LOOKED({ files: 0 }), 'none'],
  ['contents', 'the answer could not be read', LOOKED({ at: '', error: 'could not read the kinds of content: OSError: x' }), 'failed', /could not read the kinds of content/],
  ['hashes', 'every file was unreadable', HASHED({ hashed_files: 0, unreadable_files: 3, coverage: { state: 'full', files: 3, words: 'full: 3 unreadable' } }), 'cannot', /3 unreadable/],
  ['hashes', 'every file was unreadable, saved by an older version', HASHED({ hashed_files: 0, unreadable_files: 3 }), 'cannot'],
  ['hashes', 'there was no file', HASHED({ hashed_files: 0, coverage: { state: 'full', files: 0, words: 'full' } }), 'none'],
  ['hashes', 'the time ran out before the first file', HASHED({ hashed_files: 0, over_budget_files: 9, coverage: { state: 'capped', files: 1200, files_hashed: 0, percent_bytes: '0%', words: 'x' } }), 'cannot', /^stopped at its limit · hashed 0 of 1,200 files, 0% of the bytes$/],
  ['hashes', 'some files were hashed', HASHED({ hashed_files: 2, unreadable_files: 1 }), 'found'],
  ['heads', 'the walk stopped at its limit', { narrative_heads: { at: '2026-12-14T15:23:00', files_read: 1000, folders: 9, stopped: true } }, 'part', /stopped at its read limit/],
]) {
  test(`${id}: ${name} is "${state}"`, async () => {
    await dom();
    const { stepResult, summaryWords, HAS_RESULT } = await import('/static/next/fs-step-results.js');
    const got = stepResult(view, { id, kind: 'press' });
    assert.equal(got.state, state);
    if (words) assert.match(got.words, words);
    assert.equal(/1 has a result/.test(summaryWords([got])), HAS_RESULT.has(state));
    assert.equal(HAS_RESULT.has('cannot') || HAS_RESULT.has('failed'), false);
  });
}

test('Duplicate files says to run Content hashes first when there is none to compare', async () => {
  await dom();
  const { stepResult } = await import('/static/next/fs-step-results.js');
  const step = STEP('duplicates', 'Duplicate files', 'analysis', { analysis_id: 'fs_duplicates' });
  const dup = (run, hashing) => ({ derived: { steps: [D('fs_duplicates', run, run ? [R('not_established', 'an older wording')] : [])] }, extensions: { hashing } });
  assert.deepEqual(stepResult(dup('2026-12-14T15:23:00', { off: true }), step), { state: 'cannot', words: 'not compared yet · run Content hashes first', at: '2026-12-14T15:23:00' });
  assert.equal(stepResult(dup('', { off: true }), step).words, 'not run · run Content hashes first');
  assert.equal(stepResult(dup('2026-12-14T15:23:00', { hashed_files: 0 }), step).words, 'not compared yet · run Content hashes first');
  assert.equal(stepResult(dup('2026-12-14T15:23:00', { hashed_files: 5 }), step).words, 'an older wording');
});

test('a step that found nothing and could not establish another measure says both', async () => {
  await dom();
  const { stepResult } = await import('/static/next/fs-step-results.js');
  const view = { derived: { steps: [D('fs_duplicates', '2026-12-14T15:23:00', [R('nothing_found', 'no copies here'), R('not_established', 'nothing to compare with')])] } };
  assert.equal(stepResult(view, STEP('duplicates', 'Duplicate files', 'analysis', { analysis_id: 'fs_duplicates' })).words, 'no copies here · another measure could not be established');
});
