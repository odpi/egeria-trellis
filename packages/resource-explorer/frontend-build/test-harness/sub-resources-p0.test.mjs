/** Behavior: W2b part 6 (F-1), Discovery's "Suggested as resources of their own" (SYNTHETIC data only).
 *  The real fs-stage-survey.js and fs-survey.js against a jsdom DOM. Pinned: one line per folder with why and its press, at
 *  most five, the rest under "more"; a group of look-alikes is one line with no press and is not one of the five; made ones
 *  say so; what is missing is said; Analysis has one line to Discovery; the first-view gate holds with many of each. */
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

const line = (i) => ({ locator: `area${i}`, words: `area${i}: holds ${40 - i}% of the bytes (${40 - i}.0 GB)`, signals: ['size'], bytes: 1 });
const grp = (i) => ({ words: `${i + 212} sub-folders under area${i}/* share one layout (cae-run, strong): not offered one by one`, count: i + 212,
  pattern: `area${i}/*`, examples: [`area${i}/a`, `area${i}/b`], signal: 'layout' });
const SECTION = (n, g = 0) => ({ heading: 'Suggested as resources of their own', state: 'listed', words: `${n} folders`, count: n,
  lines: Array.from({ length: Math.min(n, 5) }, (_, i) => line(i)), more: Array.from({ length: Math.max(0, n - 5) }, (_, i) => line(i + 5)),
  groups: Array.from({ length: g }, (_, i) => grp(i)), note: '', children: [] });
const plan = (sub) => ({ lead: 're', threshold_minutes: 10, rule: 'The stage is a suggested order, not a gate.',
  stages: [{ stage: 'discovery', label: 'Discovery', ask: false, estimate: { seconds: null, words: 'not measured yet' }, sub_resources: sub,
    steps: [{ id: 'contents', n: 1, label: 'Kinds of content', kind: 'press', press: 'discovery-contents', cost_words: 'reads', estimate: { words: 'x' } }] }] });

test('Discovery suggests five folders, each with why and its press, the rest under "more"; a group has no press', async () => {
  const { document, st } = await load();
  const host = document.createElement('div');
  host.innerHTML = st.stageSurveyHtml(plan(SECTION(12, 1)), 'discovery');
  const sec = host.querySelector('[data-fs-inner-resources]');
  assert.match(text(sec), /^Suggested as resources of their own 12 folders/);
  const lines = [...sec.querySelectorAll('[data-fs-sub-lines] > [data-fs-sub-line]')];
  assert.equal(lines.length, 5);
  assert.equal(text(lines[0]), 'area0: holds 40% of the bytes (40.0 GB) Make it a resource');
  assert.equal(lines[0].querySelector('[data-fs-sub-promote]').dataset.fsSubPromote, 'area0');
  assert.equal(text(sec.querySelector('[data-fs-sub-more] summary')), '7 more');
  const g = sec.querySelector('[data-fs-sub-group]');
  assert.equal(text(g), '212 sub-folders under area0/* share one layout (cae-run, strong): not offered one by one · e.g. area0/a, area0/b');
  assert.equal(g.querySelector('button'), null);
});

test('a folder already made a resource says so, and is not suggested', async () => {
  const { document, st } = await load();
  const host = document.createElement('div');
  host.innerHTML = st.stageSurveyHtml(plan({ ...SECTION(1), children: [{ slug: 'x', name: 'Docs', locator: 'docs', found: true, words: 'docs: Docs' }] }), 'discovery');
  assert.equal(text(host.querySelector('[data-fs-sub-made]')), 'Already resources of their own: docs: Docs');
  assert.equal(host.querySelector('[data-fs-sub-made] button'), null);
});

test('what is missing is said, never a silent zero', async () => {
  const { document, st } = await load();
  for (const [state, words] of [['no_walk', 'not listed yet: detail every file first'], ['nothing_found', 'no sub-folder looks like a resource of its own'],
    ['not_yet', 'not listed for the newest file detail yet: they are listed when it finishes, so detail every file again']]) {
    const host = document.createElement('div');
    host.innerHTML = st.stageSurveyHtml(plan({ heading: 'Suggested as resources of their own', state, words, lines: [], more: [], groups: [], note: '' }), 'discovery');
    const sec = host.querySelector('[data-fs-inner-resources]');
    assert.equal(sec.dataset.fsSubState, state);
    assert.equal(text(sec.querySelector('[data-fs-sub-words]')), words);
  }
  const host = document.createElement('div');
  host.innerHTML = st.stageSurveyHtml(plan({ ...SECTION(3), note: 'the file detail stopped at a limit, so shares are of the part it reached' }), 'discovery');
  assert.equal(text(host.querySelector('[data-fs-sub-note]')), 'the file detail stopped at a limit, so shares are of the part it reached');
});

test('the first-view gate holds on Discovery with 300 folders and 20 groups', async () => {
  const { document, st } = await load();
  const host = document.createElement('div');
  host.innerHTML = st.stageSurveyHtml(plan(SECTION(300, 20)), 'discovery');
  host.querySelectorAll('details:not([open])').forEach((d) => [...d.children].filter((c) => c.tagName !== 'SUMMARY').forEach((c) => c.remove()));
  const controls = host.querySelectorAll('button, input[type="checkbox"], summary').length;
  assert.ok(controls < 20, `${controls} controls in the first view`);
  assert.equal(host.querySelectorAll('[data-fs-sub-line]').length, 5);
  assert.equal(host.querySelectorAll('[data-fs-sub-group]').length, 3);
});

test('Analysis: one line and a link to Discovery, and no list; nothing when there are none', async () => {
  const { document, st } = await load();
  const host = document.createElement('div');
  const analysis = (hint) => ({ lead: 're', threshold_minutes: 10, rule: '', stages: [{ stage: 'analysis', label: 'Analysis', ask: false,
    estimate: { seconds: null, words: 'not measured yet' }, sub_resources_hint: hint, steps: [] }] });
  host.innerHTML = st.stageSurveyHtml(analysis({ words: 'Suggested as resources of their own: 3 folders', stage: 'discovery' }), 'analysis');
  const h = host.querySelector('[data-fs-sub-hint]');
  assert.equal(text(h), 'Suggested as resources of their own: 3 folders · on Discovery');
  assert.equal(h.querySelector('[data-fs-go-stage]').dataset.fsGoStage, 'discovery');
  assert.equal(host.querySelector('[data-fs-inner-resources]'), null);
  host.innerHTML = st.stageSurveyHtml(analysis(null), 'analysis');
  assert.equal(host.querySelector('[data-fs-sub-hint]'), null);
});
