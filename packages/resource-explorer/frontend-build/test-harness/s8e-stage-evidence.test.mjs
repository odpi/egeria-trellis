/** Behavior: S8e, each stage shows its own evidence (2026-12-14).
 *
 *  Real fs-survey.js, fs-stage-survey.js, fs-layout-profiles.js, start-view.js and app.js against a jsdom DOM; only fetch
 *  is stubbed.
 *
 *  - a stage page draws its own result sections in full (the table, SECTION_HOME) and every other stage's under one
 *    folded "From other stages…", one line each with a link to the stage that owns it;
 *  - the full layout profile list folds under "Choose layouts…" on a stage page, below the chosen ones; W2b part 3
 *    (F-3): the layout block has one home, Assessment, and Discovery keeps a one-line pointer;
 *  - each stage's survey says what it runs;
 *  - a fold a person opened stays open across two poll redraws;
 *  - the prerequisite confirm and the scope line are plain words;
 *  - Home: while a run is in flight, one running line and no "Nothing needs you"; the head's dates agree with the body.
 */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { makeDomEnvironment, ensureLoaderRegistered } from './dom-harness.mjs';

ensureLoaderRegistered();
const text = (el) => el.textContent.replace(/\s+/g, ' ').trim();

const REACH = { state: 're_only', sentence: 'only Resource Explorer can read this path · checked 2026-12-01', surveyor: 'Resource Explorer', decided: true };
const STEP = (analysisId, over = {}) => ({ analysis_id: analysisId, step: analysisId, name: analysisId.replace(/_/g, ' '), description: '',
  installed: true, missing_reason: '', run: '2026-12-01T09:00:00',
  results: [{ measure: `${analysisId}_m`, state: 'measured', state_words: 'measured', summary: `${analysisId} summary` }], ...over });
const PROFILES = Array.from({ length: 17 }, (_, i) => ({ id: `profile-${i}`, ok: true, source: 'shipped', words: `layout ${i}` }));
const PLAN = (stage, labels) => ({ stage, label: stage[0].toUpperCase() + stage.slice(1), default: stage === 'scouting', ask: false,
  estimate: { seconds: null, words: 'not measured yet' },
  steps: labels.map((label, i) => ({ id: `${stage}-${i}`, n: i + 1, label, kind: 'step', cost_words: 'cheap', estimate: { words: 'not measured yet' } })) });

/** A file system every stage has run on: walk, measures, narratives, profiles, class match, layouts, derived. */
const VIEW = () => ({
  state: 'measured', reach: REACH, leads: REACH.surveyor, surveyor: 'Resource Explorer', surveyed_at: '2026-12-01T08:00:00',
  results: { measured: true, counts: { files: 40, subdirectories: 3, total_size_bytes: 1000, file_types: 2 }, times: {},
    inaccessible: { count: 0 }, file_types: [{ name: 'CSV Data File', count: 30 }], extensions: [] },
  price: { priced: false, words: 'not priced' },
  extensions: { rows: { kept: true, files: 40 }, led_by: 're', surveyed_at: '2026-12-01T08:00:00',
    folders: { deepest_folder_depth: 2, folders_with_files: 3, largest_folders: [], depth_histogram: [] }, hashing: { off: true }, owners: {}, narratives: [] },
  narrative_docs: { price: { priced: true, files: 2, words: 'reads 2 narrative files in full' },
    run: { ran_at: '2026-12-01T09:00:00', words: '2 files, 5 passages', stale: false, stated: '' }, kept: '' },
  file_profiles: { price: { walk: true, words: '30 data files' },
    run: { run_id: 'r1', counts: { files: 30, profiled: 30, by_egeria: 0, by_re: 30 }, words: '30 files profiled', files: [], files_not_shown: 0, publish: { complete: true } } },
  class_match: { price: { priced: true, columns: 12, files: 3, words: 'matches 12 columns' },
    run: { ran_at: '2026-12-01T09:10:00', words: '12 columns examined', matches: [], name_signals: [], name_signal_files: 0, stale: false, rule: '' } },
  layout_profiles: { available: PROFILES, chosen: ['profile-3'], changed_at: '2026-12-01T09:00:00' },
  derived: { steps: [STEP('fs_activity'), STEP('fs_duplicates'), STEP('fs_layout_signals'), STEP('fs_change_rates')] },
  stage_surveys: { stages: [PLAN('scouting', ['Check the path', 'Detail every file (names, sizes and times only)']),
    PLAN('discovery', ['Kinds of content', 'Narrative files (heads only)']), PLAN('assessment', ['Hash the files']),
    PLAN('analysis', ['Profile data files', 'Match data classes'])] },
});

async function setUp(views = [VIEW()]) {
  const { document, window } = makeDomEnvironment();
  let v = 0;
  globalThis.fetch = async (url, options = {}) => {
    const u = String(url);
    const ok = (b) => ({ ok: true, status: 200, json: async () => b });
    if ((options.method || 'GET').toUpperCase() === 'GET' && /\/folder-survey$/.test(u)) return ok(views[Math.min(v++, views.length - 1)]);
    return ok({});
  };
  globalThis.location = window.location;
  globalThis.getComputedStyle = window.getComputedStyle.bind(window);
  globalThis.history = window.history;
  const api = await import('/static/re-api.js');
  api.clearCache();
  const app = await import('/static/next/app.js');
  app.state.me = { user_id: 'alice' };
  window.localStorage.clear();
  const fs = await import('/static/next/fs-survey.js');
  const host = document.createElement('div');
  document.body.appendChild(host);
  return { host, fs, app, window, document };
}

/** What the card draws in full: its section keys, the narrative block, and each derived step drawn as a step row. */
function drawnInFull(host) {
  const keys = [...host.querySelectorAll('details[data-fs-section]')].map((d) => d.dataset.fsSection);
  if (host.querySelector('[data-fs-narr]')) keys.push('narrative');
  const steps = [...host.querySelectorAll('[data-fs-step]')].map((li) => li.dataset.fsStep);
  return { keys: [...new Set(keys)].sort(), steps: steps.sort() };
}

test('S8e table: each stage draws its own sections in full, and no other stage\'s', async () => {
  const { host, fs } = await setUp();
  const want = {
    scouting: { keys: ['files', 'measures'], steps: [] },
    discovery: { keys: [], steps: [] },            // W2b part 3: layouts are Assessment's alone
    assessment: { keys: ['derived', 'layout'], steps: ['fs_activity', 'fs_duplicates'] },
    analysis: { keys: ['classes', 'derived', 'narrative', 'profiles'], steps: ['fs_change_rates', 'fs_layout_signals'] },
  };
  for (const [stage, w] of Object.entries(want)) {
    host.innerHTML = fs.folderSurveyCardHtml(VIEW(), { stage });
    assert.deepEqual(drawnInFull(host), w, stage);
  }
  // The mapping itself: every section key has a home, and every home is one of the four stages.
  for (const [k, homes] of Object.entries(fs.SECTION_HOME)) {
    assert.ok(homes.length >= 1 && homes.every((h) => fs.STAGE_ACTS[h]), k);
  }
});

test('S8e: with no stage the card draws every section, as before', async () => {
  const { host, fs } = await setUp();
  host.innerHTML = fs.folderSurveyCardHtml(VIEW());
  assert.deepEqual(drawnInFull(host).keys, ['classes', 'derived', 'files', 'layout', 'measures', 'narrative', 'profiles']);
  assert.equal(drawnInFull(host).steps.length, 4, 'every derived step, once');
  assert.equal(host.querySelector('[data-fs-other-stages]'), null);
});

test('S8e: another stage\'s sections are one folded line each, with a link to the owning stage', async () => {
  const { host, fs } = await setUp();
  host.innerHTML = fs.folderSurveyCardHtml(VIEW(), { stage: 'scouting' });
  const fold = host.querySelector('details[data-fs-other-stages]');
  assert.ok(fold, 'the fold is there');
  assert.equal(fold.open, false, 'folded');
  assert.match(text(fold.querySelector('summary')), /^From other stages…$/);
  const lines = [...fold.querySelectorAll('[data-fs-other-line]')];
  assert.deepEqual([...new Set(lines.map((l) => l.dataset.fsOtherLine))].sort(), ['analysis', 'assessment']);
  for (const l of lines) {
    const go = l.querySelector('[data-fs-go-stage]');
    assert.equal(go.dataset.fsGoStage, l.dataset.fsOtherLine, 'the link goes to the stage that owns the line');
    assert.equal(l.querySelectorAll('table, details, input').length, 0, 'one line: no table, fold or control');
  }
  assert.ok(lines.some((l) => /Narrative/i.test(text(l))), 'the narrative section has its line');
});

test('S8e: the link on a folded line asks the page to open that stage', async () => {
  const { host, fs } = await setUp();
  const went = [];
  await fs.mountFolderSurvey(host, 'tree', { stage: 'scouting', onGoStage: (s) => went.push(s) });
  host.querySelector('[data-fs-go-stage="analysis"]').click();
  assert.deepEqual(went, ['analysis']);
});

test('S8e: on a stage page the 17 layout profiles fold under "Choose layouts…", below the chosen ones', async () => {
  const { host, fs } = await setUp();
  for (const stage of ['assessment']) {
    host.innerHTML = fs.folderSurveyCardHtml(VIEW(), { stage, layout: { foldList: true } });
    const choose = host.querySelector('details[data-fs-layout-choose]');
    assert.ok(choose, stage);
    assert.equal(choose.open, false, `${stage}: folded`);
    assert.equal(choose.querySelectorAll('[data-fs-layout-profile-row]').length, 17, `${stage}: the list is inside the fold`);
    assert.match(text(host.querySelector('[data-fs-layout-chosen]')), /^chosen: profile-3$/);
  }
  // W2b part 3 (F-3): drawn once. Discovery has its one-line pointer, not the block.
  host.innerHTML = fs.folderSurveyCardHtml(VIEW(), { stage: 'discovery', layout: { foldList: true } });
  assert.equal(host.querySelector('[data-fs-layout-section]'), null);
  assert.match(text(host.querySelector('[data-fs-other-line="assessment"]')), /^Layout profiles · 1 chosen/);
  // Nothing chosen: said once, in the section's answer; the body is the choice.
  host.innerHTML = fs.folderSurveyCardHtml({ ...VIEW(), layout_profiles: { ...VIEW().layout_profiles, chosen: [] } }, { stage: 'assessment', layout: { foldList: true } });
  assert.equal(host.querySelector('[data-fs-layout-chosen]'), null);
  assert.equal(text(host.querySelector('[data-fs-layout-section] [data-fs-section-answer]')), '· no layout profile chosen');
  host.innerHTML = fs.folderSurveyCardHtml(VIEW());
  assert.equal(host.querySelector('[data-fs-layout-choose]'), null, 'no stage: the list as before');
});

test('W2c D5: each stage lists its own steps, and says how many have a result, so the surveys visibly differ', async () => {
  const { host, fs } = await setUp();
  const said = {};
  for (const stage of ['scouting', 'discovery', 'analysis']) {
    host.innerHTML = fs.folderSurveyCardHtml(VIEW(), { stage });
    said[stage] = [...host.querySelectorAll('[data-fs-stage-step]')].map((li) => text(li));
    assert.match(text(host.querySelector('[data-fs-stage-summary]')), new RegExp(`^${said[stage].length} steps? · `));
  }
  assert.match(said.scouting[0], /Check the path/);
  assert.match(said.discovery[0], /Kinds of content/);
  assert.notDeepEqual(said.scouting, said.discovery);
});

test('S8e: a fold a person opened stays open across two poll redraws', async () => {
  const view = VIEW();
  Object.assign(view.stage_surveys.stages[0].steps[0], { id: 'check', kind: 'check' });
  const { host, fs, window } = await setUp([view]);
  const repaint = await fs.mountFolderSurvey(host, 'tree', { stage: 'scouting' });
  const toggle = (d, open) => { d.open = open; d.dispatchEvent(new window.Event('toggle')); };
  toggle(host.querySelector('details[data-fs-step-row]'), true);
  toggle(host.querySelector('details[data-fs-other-stages]'), true);
  repaint();
  repaint();
  assert.equal(host.querySelector('details[data-fs-step-row]').open, true, 'a step\'s row');
  assert.equal(host.querySelector('details[data-fs-other-stages]').open, true, '"From other stages…"');
  toggle(host.querySelector('details[data-fs-step-row]'), false);
  repaint();
  assert.equal(host.querySelector('details[data-fs-step-row]').open, false, 'closing it is kept too');
});

test('S8e: the prerequisite confirm says which step needs which, in plain words', async () => {
  await setUp();
  const { STAGE_SURVEY_WORDS: W } = await import('/static/next/fs-stage-survey.js');
  const said = W.prereqAsk('Profile data files reads file contents: about 2 minutes', 'Profile data files, then Match data classes · 2 steps');
  assert.equal(said, 'Match data classes needs Profile data files to run first. Profile reads file contents: about 2 minutes.');
  assert.doesNotMatch(W.prereqAsk('', ''), /The step Match needs/);
  assert.equal(W.prereqAsk('', ''), 'Match data classes needs Profile data files to run first.');
});

test('S8e / W2b part 5 (F-5): Assessment with no survey marked for it shows no scope box and no retry, and is not red', async () => {
  const { app } = await setUp();
  app.state.resourceType = 'filesystem';
  assert.equal(app.scopeBoxHtml({ scoping: 'full-scan', scoping_reason: 'none_resolved' }, [1], 'assessment'), '');
  assert.match(app.scopeBoxHtml({ scoping: 'question' }, [1], 'discovery'), /data-scope-box/);
  assert.equal(app.scopeIsWarning({ scoping: 'full-scan', scoping_reason: 'none_resolved' }, [1]), false);
});

test('S8e Home: while a run is in flight, one running line and no "Nothing needs you"', async () => {
  const { document } = await setUp();
  const sv = await import('/static/next/start-view.js');
  const card = { kind: 'filesystem', slug: 'tree', numbers: [], needs_you: [], status: [], button: { words: 'Run', enabled: false },
    in_flight: true, in_flight_words: 'Running…', in_flight_since: new Date(Date.now() - 60_000).toISOString() };
  const el = document.createElement('div');
  el.innerHTML = sv.cardBodyHtml(card, { line: 'Running…', busy: true });
  assert.doesNotMatch(text(el), /Nothing needs you/);
  assert.equal((text(el).match(/Running/g) || []).length, 1, `one running line: ${text(el)}`);
  assert.match(text(el.querySelector('[data-start-inflight]')), /^Running: a run · started /);
  el.innerHTML = sv.cardBodyHtml({ ...card, in_flight_words: 'Detail every file' }, {});
  assert.match(text(el.querySelector('[data-start-inflight]')), /^Running: Detail every file · started /);
  el.innerHTML = sv.cardBodyHtml({ ...card, in_flight: false }, {});
  assert.match(text(el), /Nothing needs you right now/, 'once settled, the line is back');
});

test('S8e: Personal or sensitive data is on Assessment, with Match\'s press while Match has not run; not on Analysis', async () => {
  const { host, fs } = await setUp();
  const v = VIEW();
  const sensitive = { state: 'needs_match', words: 'needs Match data classes (Analysis)', press: 'with-prerequisites',
    label: 'Profile data files, then Match data classes', reads: '' };
  v.stage_surveys.stages.find((s) => s.stage === 'assessment').sensitive = sensitive;
  host.innerHTML = fs.folderSurveyCardHtml(v, { stage: 'assessment' });
  const line = host.querySelector('[data-fs-stage-sensitive]');
  assert.ok(line, 'drawn on Assessment');
  assert.match(text(line), /needs Match data classes \(Analysis\)/);
  assert.equal(line.querySelector('[data-fs-stage-act]').dataset.fsStageAct, 'with-prerequisites', 'the step\'s press');
  host.innerHTML = fs.folderSurveyCardHtml(v, { stage: 'analysis' });
  assert.equal(host.querySelector('[data-fs-stage-sensitive]'), null, 'not on Analysis');
});
