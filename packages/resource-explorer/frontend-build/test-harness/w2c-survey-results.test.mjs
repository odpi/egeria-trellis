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
  for (const a of ['fs_permissions', 'fs_duplicates', 'fs_activity']) assert.equal(host.querySelectorAll(`[data-fs-step="${a}"]`).length, 1, `${a} once`);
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
  assert.equal(t.tabThatHolds('by_analysis', 'assessment', 'db'), 'by_analysis');
  assert.equal(t.tabThatHolds('questions', 'assessment', 'filesystem'), 'questions');
});
