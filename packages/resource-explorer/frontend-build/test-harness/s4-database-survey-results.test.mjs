/** Behavior: "Survey & Results" for databases. SYNTHETIC data only.
 *  The stage's own survey is on top with one press; under it each analysis of the stage has one row, under the step that
 *  feeds it; a step says what else it refreshes; every result still opens in full; a survey that is not in this Egeria, and a
 *  catalog that cannot be read, are said and the stored results still show; a second press shows the run already going. */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { makeDomEnvironment, loadAppModule } from './dom-harness.mjs';

const norm = (el) => (el ? el.textContent.replace(/\s+/g, ' ').trim() : '');
const A = (analysis_id, name = analysis_id) => ({ analysis_id, name });
const STEP = (key, own, also = []) => ({ qualified_name: `S::${key}`, display_name: `Scan — ${key}`, re_analysis_step: key, analyses: { own, also } });
const SCAN = { qualified_name: 'GovActionProcess::DatabaseScoutingSurvey', display_name: 'Database Scouting Scan', survey_kind: 'scouting', description: 'The fast pass.',
  steps: [STEP('postgres_schema_and_stats', [A('schema_inventory'), A('row_count_snapshot')]),
    STEP('postgres_operations', [A('db_resilience')], [A('privilege_audit', 'Privilege audit'), A('db_external_dependencies', 'External links')]),
    STEP('credential_capability', [A('credential_capability')])] };
const OTHER = { qualified_name: 'GovActionProcess::Other', display_name: 'Another scouting survey', survey_kind: 'scouting', steps: [] };
const CATALOG = ['schema_inventory', 'row_count_snapshot', 'db_resilience', 'credential_capability', 'lone_wolf']
  .map((id) => ({ id, name: `Name of ${id}`, intent: 'scouting', description: `does ${id}` }));
const BOARD = (id, more = {}) => ({ id, title: id, has_results: true, result_state: 'has_results', last_run_at: '2026-12-20T10:00:00Z',
  analyses: [{ analysis_id: id, headline: { label: `found by ${id}` }, results: { tables: 12 } }], ...more });
const BOARDS = { credential_capability: BOARD('credential_capability', { has_results: false, result_state: 'no_results_view', analyses: [] }) };
const wait = (ms = 0) => new Promise((r) => setTimeout(r, ms));
async function until(ok) { for (let i = 0; i < 200 && !ok(); i += 1) await wait(5); assert.ok(ok(), 'it was drawn'); }

let lastApp = null;
async function pane({ candidates = [SCAN, OTHER], stage = 'scouting', run = null, catalog = null, hold = null, index = [], unchecked = [], board = null, activity = null, wait: waitForIt = true } = {}) {
  const env = makeDomEnvironment();
  globalThis.CSS ||= { escape: (s) => String(s) };
  const asked = [];
  let reading = 0; let most = 0;
  const json = (data, status = 200) => ({ ok: status < 400, status, headers: { get: () => null }, json: async () => data, text: async () => JSON.stringify(data) });
  globalThis.fetch = async (url, opts = {}) => {
    const u = String(url);
    asked.push(`${opts.method || 'GET'} ${u}`);
    if (u.includes('board_id=')) {
      const id = new URL(u, 'http://x').searchParams.get('board_id');
      reading += 1; most = Math.max(most, reading);
      await wait(2);
      reading -= 1;
      if (board) return json({ dashboards: [await board(id)] });
      return json({ dashboards: [BOARDS[id] || BOARD(id)] });
    }
    if (u.includes('/candidates') && hold) await hold;
    if (u.includes('/candidates')) return candidates ? json({ candidates: typeof candidates === 'function' ? candidates() : candidates, unchecked_definitions: unchecked, phase: stage, technology_type: 'PostgreSQL Database' }) : json({ detail: 'no Egeria' }, 503);
    if (opts.method === 'POST' && u.includes('/run')) return run();
    if (activity && /\/activity\/a\d/.test(u)) return json(activity());
    if (u.includes('/analyses-index')) return index ? json({ analyses: index, counts: {} }) : json({ detail: 'the list is away' }, 500);
    if (u.includes('/definitions')) return json([]);
    return json({});
  };
  const app = await loadAppModule();
  if (lastApp) lastApp.state.selectedSlug = '';       // each test has its own copy of the app: an earlier one that still follows a run must not draw here
  lastApp = app;
  env.document.body.innerHTML = readFileSync(new URL('../../resource_explorer/web/static/next/index.html', import.meta.url), 'utf8')
    .split(/<body[^>]*>/)[1].split('</body>')[0].replace(/<script[\s\S]*?<\/script>/g, '');
  Object.assign(app.state, { resourceType: 'db', selectedSlug: 'shop', stage, subTab: 'survey', analyses: catalog || CATALOG.map((a) => ({ ...a, intent: stage })) });
  const loading = app.loadSurveyPane();
  if (waitForIt) await loading;
  const root = env.document.getElementById('content');
  return { app, root, loading, asked, most: () => most };
}
const done = (root) => () => root.querySelectorAll('[data-by-analysis-card]').length && !/still reading/.test(norm(root.querySelector('#by-analysis-contents')));

test('the survey on top, and each analysis once under the step that feeds it', async () => {
  const { root, most } = await pane();
  await until(done(root));
  const top = root.querySelector('[data-stage-survey]');
  assert.match(norm(top), /Database Scouting Scan/);
  assert.equal(top.querySelectorAll('[data-run-survey]').length, 1, 'one press');
  assert.equal(root.querySelectorAll('[data-def-row="GovActionProcess::DatabaseScoutingSurvey"]').length, 1, 'not listed again in the fold');
  assert.ok(root.querySelector('[data-survey-more] [data-def-row="GovActionProcess::Other"]'), 'the other surveys are in the fold');
  const groups = [...root.querySelectorAll('[data-survey-step-group]')].map((g) => [norm(g.querySelector('h3')), [...g.querySelectorAll('[data-by-analysis-card]')].map((c) => c.dataset.byAnalysisCard)]);
  assert.deepEqual(groups, [
    ['Tables, columns and row counts', ['schema_inventory', 'row_count_snapshot']],
    ['The server: activity, backups, access and links to other systems', ['db_resilience']],
    ['Steps with one result each', ['credential_capability']],
    ['Not part of this survey', ['lone_wolf']]]);
  assert.equal(norm(root.querySelector('[data-step-also]')), 'Also refreshes, for other stages: Privilege audit, External links');
  assert.match(norm(root.querySelector('#by-analysis-contents')), /5 analyses shown here · 4 ran · 1 no results view yet/);
  assert.ok(most() <= 3, 'three reads at a time');
});

test('a row says its result closed, and opens to the full one; no stored result is never "nothing found"', async () => {
  const { root } = await pane();
  await until(done(root));
  const kept = Object.keys(globalThis.localStorage).filter((k) => /row:/.test(k));
  assert.deepEqual(kept, [], 'nothing is remembered as opened until someone opens it');
  const row = (id) => root.querySelector(`[data-by-analysis-card="${id}"]`);
  assert.equal(row('schema_inventory').open, false);
  assert.match(norm(row('schema_inventory').querySelector('summary')), /Name of schema_inventory found by schema_inventory run /);
  assert.match(norm(row('schema_inventory')), /does schema_inventory/);
  assert.match(norm(row('schema_inventory')), /tables/i, 'the counts are inside');
  assert.match(norm(row('credential_capability')), /runs as a step · no results view yet/);
  assert.doesNotMatch(norm(row('credential_capability')), /nothing found/i);
});

test('a survey that is not in this Egeria is said, and the results still show', async () => {
  const { root } = await pane({ candidates: [OTHER], stage: 'discovery' });
  await until(done(root));
  assert.match(norm(root.querySelector('[data-no-main-survey]')), /The Database Discovery survey isn't in this Egeria yet/);
  assert.equal(root.querySelectorAll('[data-stage-survey] [data-run-survey]').length, 0);
  const again = await pane({ candidates: [OTHER], stage: 'discovery', unchecked: ['GovActionProcess::DatabaseDiscoverySurvey'] });
  await until(done(again.root));
  assert.match(norm(again.root.querySelector('[data-no-main-survey]')), /Couldn't check whether this Egeria has the Database Discovery survey/);
  assert.doesNotMatch(norm(again.root), /isn't in this Egeria/);
  assert.equal(again.root.querySelectorAll('[data-by-analysis-card]').length, 5);
  assert.doesNotMatch(norm(again.root), /Not part of this survey/, 'there is no survey for them to be outside of');
});

test('a catalog that cannot be read still leaves the stored results', async () => {
  const { root } = await pane({ candidates: null });
  await until(done(root));
  assert.match(norm(root), /The survey catalog could not be read/);
  assert.equal(root.querySelectorAll('[data-by-analysis-card]').length, 5);
});

test('a second press shows the run already going', async () => {
  let live = false;
  const body = { detail: 'Database Scouting Scan is already running on shop, started by pat.example', error: 'run_in_flight', run: { activity_id: 'a1' } };
  const { app, root } = await pane({
    candidates: () => [live ? { ...SCAN, last_run_at: '2026-12-23T10:00:00Z', last_run_status: 'running', last_run_activity_id: 'a1' } : SCAN],
    run: () => { live = true; return { ok: false, status: 409, headers: { get: () => null }, json: async () => body, text: async () => JSON.stringify(body) }; },
  });
  await until(done(root));
  await app.launchSurvey('shop', SCAN.qualified_name);
  assert.match(norm(root.querySelector('#survey-note')), /already running on shop, started by pat\.example/);
  assert.match(norm(root.querySelector('[data-stage-survey]')), /running/i);
  await until(done(root));
});

test('the tab: databases have it on the four survey stages, Curate does not', async () => {
  const { app, root } = await pane();
  await until(done(root));
  const t = await import('/static/next/stages/stage-tabs.js');
  for (const s of t.JOINED_STAGES) assert.equal(t.tabThatHolds('by_analysis', s, 'db'), 'survey');
  assert.equal(t.tabThatHolds('by_analysis', 'curate', 'db'), 'by_analysis');
  const ids = app.visibleSubTabs().map((x) => [x.id, x.label]);
  assert.ok(ids.some(([id, label]) => id === 'survey' && label === 'Survey & Results') && !ids.some(([id]) => id === 'by_analysis'));
});

test('an analysis two steps feed is listed once, and a step that feeds only other stages still says so', async () => {
  const { root } = await pane();
  await until(done(root));
  const { groupBySteps } = await import('/static/next/db-stage-survey.js');
  const boards = [{ id: 'q' }, { id: 'r' }];
  const got = groupBySteps({ steps: [STEP('one', [A('q'), A('r')]), STEP('two', [A('q')]), STEP('three', [], [A('z', 'Zed')])] }, boards);
  assert.deepEqual(got.map((g) => [g.title, g.boards.map((b) => b.id), g.also]), [['one', ['q', 'r'], []], ['three', [], ['Zed']]]);
});

test('the stored results do not wait for the survey catalog, and are grouped once it answers without being read again', async () => {
  let answer;
  const { root, asked, loading } = await pane({ hold: new Promise((r) => { answer = r; }), wait: false });
  await until(done(root));
  assert.equal(root.querySelectorAll('[data-by-analysis-card]').length, 5);
  assert.match(norm(root), /Reading the survey catalog/);
  assert.equal(root.querySelectorAll('[data-survey-step-group] h3').length, 0);
  answer();
  await loading;
  assert.equal(root.querySelectorAll('[data-survey-step-group] h3').length, 4);
  assert.equal(root.querySelectorAll('[data-by-analysis-card]').length, 5);
  assert.equal(asked.filter((a) => a.includes('board_id=')).length, 5, 'each result was read once');
});

test('a slow catalog answer for a stage the person has left draws nothing', async () => {
  let answer;
  const { app, root, loading } = await pane({ hold: new Promise((r) => { answer = r; }), wait: false });
  await until(done(root));
  app.state.stage = 'assessment';
  root.innerHTML = '<p>another pane</p>';
  answer();
  await loading;
  assert.equal(norm(root), 'another pane');
});

test('an analysis whose last run failed is said above the fold, and opens there', async () => {
  const row = (analysis_id, last_run_status) => ({ analysis_id, name: analysis_id, tier: 'scouting', last_run_at: '2026-12-20T10:00:00Z', last_run_status,
    questions: [], serves: 'chat-only', cost: { basis: 'unknown' }, runnable: true, uses_credential: 'none', definitions: {} });
  const { root } = await pane({ index: [row('schema_inventory', 'failed'), row('db_resilience', 'success')] });
  await until(() => root.querySelector('[data-stage-need-you] button'));
  const line = root.querySelector('[data-stage-need-you] button');
  assert.equal(norm(line), "1 analysis's last run failed ›");
  assert.equal(line.closest('details'), null);
  line.click();
  assert.equal(root.querySelector('[data-survey-more]').open, true);
  await until(done(root));
});

const INDEX_ROW = (analysis_id, last_run_status = 'success') => ({ analysis_id, name: analysis_id, tier: 'scouting', last_run_at: '2026-12-20T10:00:00Z', last_run_status,
  questions: [], serves: 'chat-only', cost: { basis: 'unknown' }, runnable: true, uses_credential: 'none', definitions: {} });
const summaryOf = (root, id) => norm(root.querySelector(`[data-by-analysis-card="${id}"] summary`));

/** The pane with results that change when `ran.now` is set, and one row whose new result is held back. */
async function changing(more = {}) {
  const ran = { now: false }; let letGo; const held = new Promise((r) => { letGo = r; });
  const got = await pane({ index: [INDEX_ROW('row_count_snapshot')], ...more,
    board: async (id) => {
      const fresh = ran.now;
      if (fresh && id === 'db_resilience') await held;
      return BOARD(id, { analyses: [{ analysis_id: id, headline: { label: `${fresh ? 'NEW' : 'OLD'} ${id}` }, results: { tables: 12 } }] });
    } });
  await until(done(got.root));
  return { ...got, ran, letGo };
}

test('one analysis run from the fold: its row and the others show the new results, and the old one stays until then', async () => {
  let ran;
  const got = await changing({ activity: () => ({ id: 'a1', status: 'ok' }),
    run: () => { ran.now = true; return { ok: true, status: 200, headers: { get: () => null }, json: async () => ({ activity_id: 'a1' }), text: async () => '' }; } });
  ran = got.ran; const { app, root, asked, most } = got;
  await until(() => root.querySelector('[data-analysis-run="row_count_snapshot"]'));
  assert.match(summaryOf(root, 'row_count_snapshot'), /OLD row_count_snapshot/);
  const before = asked.length;
  root.querySelector('[data-analysis-run="row_count_snapshot"]').click();
  await until(() => /NEW/.test(summaryOf(root, 'row_count_snapshot')) && /NEW/.test(summaryOf(root, 'schema_inventory')));
  assert.match(summaryOf(root, 'db_resilience'), /OLD db_resilience reading the new result/);
  got.letGo();
  await until(() => /NEW db_resilience run /.test(summaryOf(root, 'db_resilience')));
  const reads = asked.slice(before).filter((a) => a.includes('board_id='));
  assert.match(reads[0], /board_id=row_count_snapshot/, 'the one that ran is read first');
  assert.equal(reads.length, 5, 'each row once');
  assert.ok(most() <= 3);
  await app.showEndedRuns([{ id: 'a1' }], app.watchedResource());
  await wait(20);
  assert.equal(asked.slice(before).filter((a) => a.includes('board_id=')).length, 5, 'the watcher does not read them a second time');
});

test('a run started elsewhere, and the survey on top: when they end the rows show the new results', async () => {
  const got = await changing(); const { app, root, ran } = got;
  got.letGo(); ran.now = true;
  await app.showEndedRuns([{ id: 'a7' }], app.watchedResource());
  await until(() => /NEW/.test(summaryOf(root, 'row_count_snapshot')) && /NEW/.test(summaryOf(root, 'db_resilience')));
  await until(done(root));

  let again;
  const two = await changing({ activity: () => { again.now = true; return { id: 'a2', status: 'ok', detail: { steps: [] } }; },
    run: () => ({ ok: true, status: 200, headers: { get: () => null }, json: async () => ({ activity_id: 'a2' }), text: async () => '' }) });
  again = two.ran; two.letGo();
  await two.app.launchSurvey('shop', SCAN.qualified_name);
  await until(() => /NEW/.test(summaryOf(two.root, 'row_count_snapshot')));
  await until(done(two.root));
});

test('a run this page watched here and that ends later still brings the new results', async () => {
  const got = await changing(); const { app, root, ran } = got;
  const { noteFollowed } = await import('/static/re-api.js');
  noteFollowed('a8'); got.letGo(); ran.now = true;
  await app.showEndedRuns([{ id: 'a8' }], app.watchedResource());
  await until(() => /NEW/.test(summaryOf(root, 'row_count_snapshot')) && !/reading/.test(norm(root.querySelector('#by-analysis-cards'))));
});

test('a result asked for before the run ended is not put over the new one', async () => {
  let answerOld; const old = new Promise((r) => { answerOld = r; }); const ran = { now: false };
  const { app, root } = await pane({ index: [], board: async (id) => {
    const fresh = ran.now;
    if (!fresh && id === 'row_count_snapshot') await old;
    return BOARD(id, { analyses: [{ analysis_id: id, headline: { label: `${fresh ? 'NEW' : 'OLD'} ${id}` }, results: {} }] });
  } });
  await until(() => /OLD/.test(summaryOf(root, 'schema_inventory')));
  ran.now = true;
  const { noteFollowed } = await import('/static/re-api.js');
  noteFollowed('a9');
  await app.showEndedRuns([{ id: 'a9' }], app.watchedResource());
  await until(() => /NEW/.test(summaryOf(root, 'schema_inventory')));
  answerOld();
  await until(() => /NEW/.test(summaryOf(root, 'row_count_snapshot')));
  await wait(20);
  assert.match(summaryOf(root, 'row_count_snapshot'), /NEW/);
});

test('an analyses list that cannot be read is said above the fold', async () => {
  const { root } = await pane({ index: null });
  await until(() => norm(root.querySelector('[data-stage-need-you]')));
  const line = root.querySelector('[data-stage-need-you]');
  assert.match(norm(line), /^Couldn't check whether any analysis's last run failed: .*the list is away/);
  assert.equal(line.closest('details'), null);
  await until(done(root));
});

test('the launch note is beside the press: under the survey on top, or in the row of one pressed in the fold', async () => {
  const refuse = () => ({ ok: false, status: 409, headers: { get: () => null }, json: async () => ({ detail: 'already going' }), text: async () => '{"detail":"already going"}' });
  const { app, root } = await pane({ run: refuse });
  await until(done(root));
  const note = () => root.querySelector('#survey-note');
  await app.launchSurvey('shop', SCAN.qualified_name);
  assert.equal(note().closest('[data-survey-more]'), null);
  root.querySelector('[data-survey-more]').open = true;
  root.querySelector(`[data-def-row="${OTHER.qualified_name}"]`).closest('details').open = true;
  await app.launchSurvey('shop', OTHER.qualified_name);
  assert.equal(root.querySelectorAll('#survey-note').length, 1);
  assert.match(norm(note()), /already going/);
  assert.equal(note().closest('[data-def-row]')?.dataset.defRow, OTHER.qualified_name, 'after the page was read again too');
  assert.equal(root.querySelector('[data-survey-more]').open, true);
  await until(done(root));
});

/** The database analyses of the real catalog, as the page gets them: {id, name, intent}. */
function realCatalog() {
  const text = readFileSync(new URL('../../resource_explorer/configdata/analysis_catalog.yaml', import.meta.url), 'utf8');
  return text.split(/^  - id: /m).slice(1).filter((e) => /^    resource_types: .*\bdatabase\b/m.test(e))
    .map((e) => ({ id: e.split('\n')[0].trim(), name: `Name of ${e.split('\n')[0].trim()}`, intent: (/^    intent: (\w+)/m.exec(e) || [])[1], description: '' }));
}

test('nothing lost: every database analysis of each stage has one row, and its result opens in full from it', async () => {
  const catalog = realCatalog();
  assert.ok(catalog.length >= 30, `the real catalog was read (${catalog.length})`);
  const { STAGE_MAIN_SURVEY } = await import('/static/next/db-stage-survey.js');
  for (const stage of ['scouting', 'discovery', 'assessment', 'analysis']) {
    const ids = catalog.filter((a) => a.intent === stage).map((a) => a.id);
    assert.ok(ids.length, stage);
    // A survey that feeds only the first of them: the rest must still be there. And no survey at all.
    const main = { ...SCAN, qualified_name: STAGE_MAIN_SURVEY[stage].ref, steps: [STEP('one', [A(ids[0])], [A('elsewhere')])] };
    for (const candidates of [[main], []]) {
      const { root } = await pane({ stage, catalog, candidates });
      await until(done(root));
      const cards = [...root.querySelectorAll('[data-by-analysis-card]')];
      assert.deepEqual(cards.map((c) => c.dataset.byAnalysisCard).sort(), [...ids].sort(), stage);
      for (const c of cards) {
        assert.equal(c.closest('[data-survey-more]'), null, 'above the fold');
        if (BOARDS[c.dataset.byAnalysisCard]) continue;
        c.open = true;
        assert.match(norm(c), new RegExp(`found by ${c.dataset.byAnalysisCard}`));
        assert.ok(c.querySelector('[data-measure]'), `${c.dataset.byAnalysisCard}: the full result is behind the row`);
      }
    }
  }
});
