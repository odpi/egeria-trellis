/** Behavior: "Survey & Results" for repositories. SYNTHETIC data only.
 *  The stage's own survey is on top; under it each results board of the stage is one whole row, never split or shortened, with a
 *  line saying which of the survey's steps feed it; a step with no result of its own says only when it was last tried. */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { makeDomEnvironment, loadAppModule } from './dom-harness.mjs';

const norm = (el) => (el ? el.textContent.replace(/\s+/g, ' ').trim() : '');
const wait = (ms = 0) => new Promise((r) => setTimeout(r, ms));
async function until(ok) { for (let i = 0; i < 200 && !ok(); i += 1) await wait(5); assert.ok(ok(), 'it was drawn'); }
const A = (analysis_id) => ({ analysis_id, name: `Name of ${analysis_id}` });
const STEP = (name, own, also = [], last_ran_at = '') => ({ qualified_name: `S::${name}`, display_name: name, re_analysis_step: `repo_${name}`, analyses: { own, also }, last_ran_at });
const SURVEY = { qualified_name: 'GovActionProcess::RepoAssessmentSurvey', display_name: 'Assessment Survey', survey_kind: 'assessment', description: 'The scored pass.', steps: [
  STEP('Scan — Repo Git statistics', [], [], '2026-12-20T10:00:00Z'), STEP('Homepage', []),
  STEP('Security', [A('security_scan')]), STEP('CI quality', [A('ci_quality')]),
  STEP('Documentation', [A('documentation_coverage')]), STEP('Text index', [], [A('rag_ingestion')])] };
const FOLDED = { qualified_name: 'GovActionProcess::RepoComplianceSurvey', display_name: 'Compliance Survey', survey_kind: 'assessment', steps: [] };
const BOARDS = [{ id: 'security_overview', title: 'Security overview', description: 'does security', analysis_ids: ['security_scan', 'ci_quality', 'cve_scan'] },
  { id: 'documentation_conventions', title: 'Documentation', description: 'does docs', analysis_ids: ['documentation_coverage'] },
  { id: 'health_maturity', title: 'Health', description: 'does health', analysis_ids: ['maturity'] }];
const DATA = (id, word = 'found') => { const b = BOARDS.find((x) => x.id === id); return { ...b, has_results: true, result_state: 'has_results', last_run_at: '2026-12-20T10:00:00Z',
  analyses: b.analysis_ids.map((a) => ({ analysis_id: a, headline: { label: `${word} by ${a}` }, results: { items: 12 } })) }; };

let lastApp = null;
async function pane({ candidates = [SURVEY, FOLDED], stage = 'assessment', word = () => 'found' } = {}) {
  // Each test has its own copy of the app: an earlier one that still reads must stop before the page is swapped under it.
  if (lastApp) lastApp.state.selectedSlug = '';
  const env = makeDomEnvironment();
  globalThis.CSS ||= { escape: (s) => String(s) };
  const asked = [];
  const json = (data) => ({ ok: true, status: 200, headers: { get: () => null }, json: async () => data, text: async () => JSON.stringify(data) });
  globalThis.fetch = async (url) => {
    const u = String(url); asked.push(u);
    if (u.includes('board_id=')) return json({ dashboards: [DATA(new URL(u, 'http://x').searchParams.get('board_id'), word())] });
    if (u.includes('/candidates')) return json({ candidates, phase: stage, technology_type: 'Git Repository' });
    if (/boards/.test(u)) return json({ boards: BOARDS });
    if (u.includes('/analyses-index')) return json({ analyses: [], counts: {} });
    if (u.includes('/definitions')) return json([]);
    return json({});
  };
  const app = await loadAppModule();
  lastApp = app;
  env.document.body.innerHTML = readFileSync(new URL('../../resource_explorer/web/static/next/index.html', import.meta.url), 'utf8')
    .split(/<body[^>]*>/)[1].split('</body>')[0].replace(/<script[\s\S]*?<\/script>/g, '');
  Object.assign(app.state, { resourceType: 'repo', selectedSlug: 'tool', stage, subTab: 'survey',
    projects: [{ slug: 'tool', name: 'tool' }], analyses: ['cve_scan', 'maturity'].map((id) => ({ id, name: `Name of ${id}`, intent: stage })) });
  await app.loadSurveyPane();
  const root = env.document.getElementById('content');
  await until(() => root.querySelectorAll('[data-by-analysis-card]').length && !/still reading/.test(norm(root.querySelector('#by-analysis-contents'))));
  return { app, root, asked };
}
const card = (root, id) => root.querySelector(`[data-by-analysis-card="${id}"]`);

test('the survey is on top, and every board is one whole row under it with the steps that feed it', async () => {
  const { root } = await pane();
  assert.match(norm(root.querySelector('[data-stage-survey]')), /Assessment Survey/);
  assert.equal(root.querySelectorAll('[data-stage-survey] [data-run-survey]').length, 1);
  assert.ok(root.querySelector('[data-survey-more] [data-def-row="GovActionProcess::RepoComplianceSurvey"]'), 'the other survey is in the fold');
  assert.deepEqual([...root.querySelectorAll('[data-by-analysis-card]')].map((c) => c.dataset.byAnalysisCard), BOARDS.map((b) => b.id));
  for (const b of BOARDS) {
    assert.equal(card(root, b.id).closest('[data-survey-more]'), null);
    assert.deepEqual([...card(root, b.id).querySelectorAll('[data-measure]')].map((n) => n.dataset.measure).filter((x, i, l) => l.indexOf(x) === i).sort(), [...b.analysis_ids].sort(), `${b.id}: every analysis on it`);
  }
  const from = [...root.querySelectorAll('[data-board-from]')].map(norm);
  assert.deepEqual(from, ['From this survey: Name of security_scan, Name of ci_quality · not from this survey: Name of cve_scan', 'From this survey: Name of documentation_coverage',
    'Not from this survey: Name of maturity']);
  assert.match(norm(root.querySelector('#by-analysis-contents')), /^3 results shown here · 3 ran/);
});

test('a step with no result of its own says only when it was last tried, because a failed one is on record too; results that are not shown here are named', async () => {
  const { root } = await pane();
  const quiet = norm(root.querySelector('[data-quiet-steps]'));
  assert.match(quiet, /^The survey also runs steps with no result of their own: Git statistics \(last tried .+\), Homepage \(no run recorded\)$/);
  assert.doesNotMatch(quiet, /nothing found/i);
  assert.equal(norm(root.querySelector('[data-step-also]')), 'The survey also refreshes, with no results shown here: Name of rag_ingestion');
});

test('the survey is not in this Egeria: said, and the boards still show', async () => {
  const { root } = await pane({ candidates: [FOLDED] });
  assert.match(norm(root.querySelector('[data-no-main-survey]')), /The Assessment Survey isn't in this Egeria yet/);
  assert.equal(root.querySelectorAll('[data-by-analysis-card]').length, 3);
  assert.equal(root.querySelectorAll('[data-board-from], [data-quiet-steps]').length, 0);
});

test('a survey whose definition could not be read says nothing about which results are its own', async () => {
  const { root } = await pane({ candidates: [{ ...SURVEY, steps: [], error: 'the definition could not be read' }, FOLDED] });
  assert.equal(root.querySelectorAll('[data-by-analysis-card]').length, 3);
  assert.equal(root.querySelectorAll('[data-board-from], [data-quiet-steps]').length, 0);
});

test('one tab holds both, and an old link to By analysis opens it', async () => {
  const { app } = await pane();
  const { tabThatHolds, JOINED_STAGES } = await import('/static/next/stages/stage-tabs.js');
  for (const s of JOINED_STAGES) assert.equal(tabThatHolds('by_analysis', s, 'repo'), 'survey');
  assert.equal(tabThatHolds('by_analysis', 'curate', 'repo'), 'by_analysis');
  const tabs = app.visibleSubTabs().map((t) => t.id);
  assert.ok(tabs.includes('survey') && !tabs.includes('by_analysis'));
});

test('when a run ends the boards are read again', async () => {
  let word = 'OLD';
  const { app, root } = await pane({ word: () => word });
  assert.match(norm(card(root, 'health_maturity')), /OLD by maturity/);
  word = 'NEW';
  const { noteFollowed } = await import('/static/re-api.js');
  noteFollowed('a3');
  await app.showEndedRuns([{ id: 'a3' }], app.watchedResource());
  await until(() => BOARDS.every((b) => /NEW/.test(norm(card(root, b.id)))));
});
