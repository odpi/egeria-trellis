/** Behavior: P0, Analysis lists folders that may be resources of their own, as clusters (SYNTHETIC data only).
 *  The real fs-stage-survey.js and fs-survey.js against a jsdom DOM. Pinned: one line per cluster, at most five, the rest
 *  under "more"; no press on any line; what is missing is said; the first-view gate holds with 300 candidates. */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { makeDomEnvironment, ensureLoaderRegistered } from './dom-harness.mjs';

const text = (el) => (el ? el.textContent.replace(/\s+/g, ' ').trim() : '');

async function load() {
  const { document, window } = makeDomEnvironment();
  globalThis.fetch = async () => ({ ok: true, status: 200, headers: new Map(), json: async () => ({}), text: async () => '{}' });
  globalThis.location = window.location; globalThis.history = window.history;
  ensureLoaderRegistered();
  return { document, st: await import('/static/next/fs-stage-survey.js'), fs: await import('/static/next/fs-survey.js') };
}

const line = (i) => ({ words: `${i + 2} sub-folders under area${i}/* share one layout (cae-run, strong)`, count: i + 2,
  pattern: `area${i}/*`, examples: [`area${i}/a`, `area${i}/b`], signal: 'layout' });
const SECTION = (n) => ({ heading: 'Folders that may be resources of their own', state: 'listed', words: '300 folders that may be resources of their own', count: 300,
  lines: Array.from({ length: Math.min(n, 5) }, (_, i) => line(i)), more: Array.from({ length: Math.max(0, n - 5) }, (_, i) => line(i + 5)), note: '' });
const plan = (sub) => ({ lead: 're', threshold_minutes: 10, rule: 'The stage is a suggested order, not a gate.',
  stages: [{ stage: 'analysis', label: 'Analysis', ask: false, estimate: { seconds: null, words: 'not measured yet' }, sub_resources: sub,
    steps: [{ id: 'profile', n: 1, label: 'Profile data files', kind: 'press', press: 'profile', cost_words: 'reads', estimate: { words: 'x' } }] }] });

test('Analysis shows the clusters: five lines, the rest under "more", and no press on any line', async () => {
  const { document, st } = await load();
  const host = document.createElement('div');
  host.innerHTML = st.stageSurveyHtml(plan(SECTION(12)), 'analysis');
  const sec = host.querySelector('[data-fs-inner-resources]');
  assert.ok(sec, 'the section is drawn');
  assert.match(text(sec), /^Folders that may be resources of their own 300 folders that may be resources of their own/);
  assert.equal(sec.querySelectorAll('[data-fs-sub-lines] > [data-fs-sub-line]').length, 5);
  assert.equal(text(sec.querySelector('[data-fs-sub-more] summary')), '7 more');
  assert.equal(sec.querySelectorAll('button').length, 0, 'P0 lists; "Make it a resource" comes in P1');
  assert.match(text(sec.querySelector('[data-fs-sub-line]')), /2 sub-folders under area0\/\* share one layout \(cae-run, strong\) · e\.g\. area0\/a, area0\/b/);
});

test('what is missing is said, never a silent zero', async () => {
  const { document, st } = await load();
  for (const [state, words] of [['no_walk', 'not listed yet: detail every file first'], ['nothing_found', 'no sub-folder looks like a resource of its own'],
    ['not_yet', 'not listed for the newest file detail yet: they are listed when it finishes, so detail every file again']]) {
    const host = document.createElement('div');
    host.innerHTML = st.stageSurveyHtml(plan({ heading: 'Folders that may be resources of their own', state, words, lines: [], more: [], note: '' }), 'analysis');
    const sec = host.querySelector('[data-fs-inner-resources]');
    assert.equal(sec.dataset.fsSubState, state);
    assert.equal(text(sec.querySelector('[data-fs-sub-words]')), words);
  }
  const host = document.createElement('div');
  host.innerHTML = st.stageSurveyHtml(plan({ ...SECTION(3), note: 'ranked 200 of 1,240 folders, largest first; the rest were not ranked' }), 'analysis');
  assert.equal(text(host.querySelector('[data-fs-sub-note]')), 'ranked 200 of 1,240 folders, largest first; the rest were not ranked');
});

test('the first-view gate holds on Analysis with 300 candidates', async () => {
  const { document, st } = await load();
  const host = document.createElement('div');
  host.innerHTML = st.stageSurveyHtml(plan(SECTION(300)), 'analysis');
  host.querySelectorAll('details:not([open])').forEach((d) => [...d.children].filter((c) => c.tagName !== 'SUMMARY').forEach((c) => c.remove()));
  const controls = host.querySelectorAll('button, input[type="checkbox"], summary').length;
  assert.ok(controls < 20, `${controls} controls in the first view`);
  assert.equal(host.querySelectorAll('[data-fs-sub-line]').length, 5);
});

test('Discovery: one line with the count and a link to Analysis; nothing when there are none', async () => {
  const { document, st } = await load();
  const host = document.createElement('div');
  const discovery = (hint) => ({ lead: 're', threshold_minutes: 10, rule: '', stages: [{ stage: 'discovery', label: 'Discovery', ask: false,
    estimate: { seconds: null, words: 'not measured yet' }, sub_resources_hint: hint, steps: [] }] });
  host.innerHTML = st.stageSurveyHtml(discovery({ words: '3 folders that may be resources of their own', stage: 'analysis' }), 'discovery');
  const h = host.querySelector('[data-fs-sub-hint]');
  assert.equal(text(h), '3 folders that may be resources of their own · on Analysis');
  assert.equal(h.querySelector('[data-fs-go-stage]').dataset.fsGoStage, 'analysis');
  host.innerHTML = st.stageSurveyHtml(discovery(null), 'discovery');
  assert.equal(host.querySelector('[data-fs-sub-hint]'), null);
});
