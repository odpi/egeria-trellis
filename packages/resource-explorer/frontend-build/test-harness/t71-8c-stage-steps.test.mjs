/** Behavior: T71-8c, one vocabulary, and each stage shows its own steps (SYNTHETIC data only).
 *  The real fs-survey.js card against a jsdom DOM; only fetch is stubbed. Pinned:
 *    - each stage's one survey press reads "Run the <Stage> survey", and the walk's press is "Walk the folders";
 *    - each stage page shows the card's presses of that stage only; every other step is under "Run one step…";
 *    - the fold is remembered per viewer and file system, as a section is (sections.js);
 *    - with no stage, the card is one row as before, with no fold. */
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
const fold = (host) => host.querySelector('[data-fs-one-step]');

const EXPECT = {
  scouting: { own: ['check', 'survey'], rest: ['profile', 'derive', 'read-narratives', 'match-classes'] },
  discovery: { own: [], rest: ['check', 'survey', 'profile', 'derive', 'read-narratives', 'match-classes'] },
  assessment: { own: ['derive'], rest: ['check', 'survey', 'profile', 'read-narratives', 'match-classes'] },
  analysis: { own: ['profile', 'derive', 'read-narratives', 'match-classes'], rest: ['check', 'survey'] },
};

for (const [stage, want] of Object.entries(EXPECT)) {
  test(`${stage}: its own survey press and its own steps; every other step is under "Run one step…"`, async () => {
    globalThis.localStorage?.clear?.();
    const host = await mount(stage);
    const label = stage[0].toUpperCase() + stage.slice(1);
    assert.equal(text(host.querySelector(`[data-fs-stage-run="${stage}"]`)), `Run the ${label} survey`);
    assert.deepEqual(acts(ownRow(host)), want.own);
    const f = fold(host);
    assert.ok(f && !f.open, 'folded until asked');
    assert.equal(text(f.querySelector('summary')), 'Run one step…');
    assert.deepEqual(acts(f), want.rest);
    assert.equal(acts(host).length, new Set(acts(host)).size, 'each step once');
  });
}

test('the walk is a step named for what it does', async () => {
  globalThis.localStorage?.clear?.();
  const host = await mount('scouting');
  assert.equal(text(host.querySelector('[data-fs-act="survey"]')), 'Walk the folders');
  assert.match(host.querySelector('[data-fs-act="survey"]').title, /^Walks every file's name, size and time/);
});

test('the fold is remembered for this viewer and file system', async () => {
  globalThis.localStorage?.clear?.();
  let host = await mount('analysis');
  const store = globalThis.localStorage;
  const f = fold(host);
  f.open = true;
  f.dispatchEvent(new globalThis.window.Event('toggle'));
  await tick();
  assert.equal(localStorage.getItem('re-next.section.viewer1.lab.one-step'), 'open');
  host = await mount('analysis', { store });
  assert.ok(fold(host).open, 'opens as it was left');
});

test('with no stage, the card is one row as before, with no fold', async () => {
  globalThis.localStorage?.clear?.();
  const host = await mount('');
  assert.equal(fold(host), null);
  assert.deepEqual(acts(ownRow(host)).sort(), ['check', 'derive', 'match-classes', 'profile', 'read-narratives', 'survey']);
});
