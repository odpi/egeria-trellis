/** Behavior: T71-8c, one vocabulary, and each stage shows its own steps (SYNTHETIC data only).
 *  The real fs-survey.js card against a jsdom DOM; only fetch is stubbed. Pinned:
 *    - each stage's one survey press reads "Run the <Stage> survey", and the walk's press is "Detail every file";
 *    - each stage page shows the card's presses of that stage only. W2b part 3 (F-2): every other stage's press is one
 *      line under "From other stages…" with a link to the stage that owns it (the "Run one step…" fold of buttons is
 *      gone: it drew the same row on Discovery and Assessment, only reordered);
 *    - with no stage, the card is one row as before. */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { makeDomEnvironment, ensureLoaderRegistered } from './dom-harness.mjs';

const tick = (ms = 40) => new Promise((r) => setTimeout(r, ms));
const text = (el) => (el ? el.textContent.replace(/\s+/g, ' ').trim() : '');
const RE = { state: 're_only', sentence: 'only Resource Explorer can read this path', checked_date: '2026-12-02', surveyor: 'Resource Explorer', why: '', decided: true, path: '/x/tree' };
const plan = (stage, label) => ({ stage, label, default: stage === 'scouting', ask: false, estimate: { seconds: null, words: 'not measured yet' }, steps: [] });
const VIEW = { state: 'none', reach: RE, leads: RE.surveyor, surveyor: '', results: null, price: { priced: false, words: 'not priced' },
  extensions: { rows: { kept: 40 } },
  file_profiles: { price: { walk: true }, run: null },
  narrative_docs: { price: { files: 3 } },
  class_match: { price: { columns: 12 } },
  derived: { steps: [{ analysis_id: 'fs_permissions', installed: true }] },
  stage_surveys: { lead: 're', threshold_minutes: 10, rule: 'The stage is a suggested order, not a gate.',
    stages: [plan('scouting', 'Scouting'), plan('discovery', 'Discovery'), plan('assessment', 'Assessment'), plan('analysis', 'Analysis')] } };

async function mount(stage, { store = null } = {}) {
  const { document, window } = makeDomEnvironment();
  if (store) globalThis.localStorage = store;       // the same viewer's browser, across a reload
  globalThis.fetch = async (url) => {
    const u = String(url);
    const ok = (b) => ({ ok: true, status: 200, json: async () => b });
    if (/\/folder-survey$/.test(u)) return ok(VIEW);
    if (/\/layout-profiles$/.test(u)) return ok({ slug: 'lab', chosen: [], available: [], changed_at: '' });
    if (/\/api\/activity\/\?/.test(u)) return ok([]);
    return ok({});
  };
  ensureLoaderRegistered();
  globalThis.location = window.location; globalThis.getComputedStyle = window.getComputedStyle.bind(window); globalThis.history = window.history;
  const api = await import('/static/re-api.js');
  api.clearCache();
  const app = await import('/static/next/app.js');
  app.state.me = { user_id: 'viewer1' };
  const fs = await import('/static/next/fs-survey.js');
  const host = document.createElement('div');
  document.body.appendChild(host);
  await fs.mountFolderSurvey(host, 'lab', { stage });
  await tick();
  return host;
}
const acts = (el) => [...(el ? el.querySelectorAll('[data-fs-act]') : [])].map((b) => b.dataset.fsAct);
const ownRow = (host) => host.querySelector('[data-fs-stage-steps-row]');
const others = (host) => [...host.querySelectorAll('[data-fs-other-press]')].map((li) => [li.dataset.fsOtherPress,
  li.querySelector('[data-fs-go-stage]').dataset.fsGoStage]);
// Each other press and the stage it links to (its home in STAGE_ACTS; Derive's first home is Assessment).
const HOME = { check: 'scouting', survey: 'scouting', profile: 'analysis', derive: 'assessment', 'read-narratives': 'analysis', 'match-classes': 'analysis', 'suggest-terms': 'analysis' };
const EXPECT = {
  scouting: { own: ['check', 'survey'], rest: ['profile', 'derive', 'read-narratives', 'match-classes', 'suggest-terms'] },
  discovery: { own: [], rest: ['check', 'survey', 'profile', 'derive', 'read-narratives', 'match-classes', 'suggest-terms'] },
  assessment: { own: ['derive'], rest: ['check', 'survey', 'profile', 'read-narratives', 'match-classes', 'suggest-terms'] },
  analysis: { own: ['profile', 'derive', 'read-narratives', 'match-classes', 'suggest-terms'], rest: ['check', 'survey'] },
};

for (const [stage, want] of Object.entries(EXPECT)) {
  test(`${stage}: its own survey press and its own steps; every other stage's step is one line with a link`, async () => {
    globalThis.localStorage?.clear?.();
    const host = await mount(stage);
    const label = stage[0].toUpperCase() + stage.slice(1);
    assert.equal(text(host.querySelector(`[data-fs-stage-run="${stage}"]`)), `Run the ${label} survey`);
    assert.deepEqual(acts(ownRow(host)), want.own);
    assert.equal(host.querySelector('[data-fs-one-step]'), null, 'no "Run one step…" fold');
    assert.deepEqual(acts(host).filter((a) => !a.startsWith('layout-')), want.own, 'only this stage\'s presses are buttons');
    const lines = host.querySelector('details[data-fs-other-stages]');
    assert.ok(lines && !lines.open, 'under "From other stages…", folded');
    assert.deepEqual(others(host), want.rest.map((a) => [a, HOME[a]]));
  });
}

test('the walk is a step named for what it does', async () => {
  globalThis.localStorage?.clear?.();
  const host = await mount('scouting');
  assert.equal(text(host.querySelector('[data-fs-act="survey"]')), 'Detail every file');
  assert.match(host.querySelector('[data-fs-act="survey"]').title, /^Lists every file's name, size and time/);
});

test('W2b part 3: Discovery and Assessment show different press sets', async () => {
  globalThis.localStorage?.clear?.();
  const pressSet = (host) => [...host.querySelectorAll('[data-fs-act], [data-fs-stage-act], [data-fs-step-run]')]
    .map((b) => b.dataset.fsAct || b.dataset.fsStageAct || b.dataset.fsStepRun).filter((a) => !a.startsWith('layout-')).sort().join(',');
  const discovery = pressSet(await mount('discovery'));
  const assessment = pressSet(await mount('assessment'));
  assert.notEqual(discovery, assessment);
  assert.equal(discovery, '', 'nothing of Discovery\'s can run on this file system yet: no other stage\'s button stands in');
  assert.equal(assessment, 'derive');
});

test('with no stage, the card is one row as before, with no fold', async () => {
  globalThis.localStorage?.clear?.();
  const host = await mount('');
  assert.equal(host.querySelector('[data-fs-one-step]'), null);
  assert.equal(host.querySelector('[data-fs-other-press]'), null);
  assert.deepEqual(acts(ownRow(host)).sort(), ['check', 'derive', 'match-classes', 'profile', 'read-narratives', 'suggest-terms', 'survey']);
});
