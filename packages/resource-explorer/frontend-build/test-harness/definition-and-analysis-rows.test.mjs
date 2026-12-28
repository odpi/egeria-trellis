/** Brief sections 8 and 9 (owner, 2026-10-07): on a database's Survey pane the definition row and the
 *  analyses rows say what they do. 8: the two "re-run →" buttons did different things; the analyses
 *  row says which credential it uses, and (owner-approved) offers its own credential dialog.
 *  9: the definition row counts the analyses it runs, and every analyses row names its definition.
 *
 *  Real app.js module, rows rendered from the server's shapes.
 */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { makeDomEnvironment, loadAppModule } from './dom-harness.mjs';

const SCAN = 'Database Scouting Scan';
const cov = (over = {}) => ({ runs_in: [], also_in: [], not_in: [], ...over });
const row = (over = {}) => ({
  analysis_id: 'schema_inventory', name: 'Schema Inventory', tier: 'scouting', runnable: true, runnable_reason: '',
  last_run_at: '', last_run_status: '', questions: [], serves: 'question', cost: null,
  uses_credential: 'stored', definitions: cov(), last_run_ran_as: null, last_run_not_retried: '', ...over,
});

async function render(r) {
  const { document } = makeDomEnvironment();
  const app = await loadAppModule();
  const box = document.createElement('div');
  document.body.appendChild(box);
  box.innerHTML = app.analysisIndexRowHtml(r);
  return { box, app, document };
}

test('section 8: the definition row opens a dialog, so its word ends in an ellipsis; the analyses row keeps "Re-run →"', async () => {
  const { document } = makeDomEnvironment();
  const app = await loadAppModule();
  const box = document.createElement('div');
  document.body.appendChild(box);
  box.innerHTML = app.surveyRowHtml({ display_name: SCAN, qualified_name: 'GovActionProcess::X', steps: [], last_run_at: '2026-09-28T03:15:42Z' });
  assert.equal(box.querySelector('[data-run-survey]').textContent.trim(), 'Re-run…');
  box.innerHTML = app.analysisIndexRowHtml(row({ last_run_at: '2026-09-28T03:15:42Z' }));
  assert.equal(box.querySelector('[data-analysis-run]').textContent.trim(), 'Re-run →');
});

test('section 8: every runnable database analysis row says which credential it uses, with the sentence on hover', async () => {
  const { box } = await render(row());
  const w = box.querySelector('[data-analysis-credential="stored"]');
  assert.ok(w, 'the credential word must be on the row');
  assert.equal(w.textContent.trim(), 'uses stored credential');
  assert.match(w.getAttribute('title'), /runs in the background with the credential saved for this database/);
});

test('section 8: a zero-fetch analysis does not claim a stored credential (it opens no connection)', async () => {
  const { box } = await render(row({ analysis_id: 'db_classification', uses_credential: 'none' }));
  assert.equal(box.querySelector('[data-analysis-credential="stored"]'), null);
  assert.equal(box.querySelector('[data-analysis-credential="none"]').textContent.trim(), 'needs no credential');
  assert.equal(box.querySelector('[data-analysis-override]'), null, 'no override offered where no credential is used');
});

test('designer Q5: "Re-run →" is a button; "with options…" beside it is a quiet link, on a stored-credential row only', async () => {
  const { box } = await render(row());
  const link = box.querySelector('[data-analysis-override]');
  assert.equal(link.textContent.trim(), 'with options…');
  assert.ok(/\bborder-0\b/.test(link.className) && /\bunderline\b/.test(link.className) && /text-ink-muted/.test(link.className),
    'muted, underlined, no border: a link, not a twin button');
  assert.ok(/\bborder\b/.test(box.querySelector('[data-analysis-run]').className.replace('border-accent', '')) ||
    box.querySelector('[data-analysis-run]').className.includes('border-accent'), 'the run control keeps its border');
  const none = await render(row({ runnable: false, runnable_reason: 'no step' }));
  assert.equal(none.box.querySelector('[data-analysis-override]'), null);
});

test('section 8 (optional slice): an override run reads "ran as <user> (this run)" and "not retried", from the row\'s record', async () => {
  const { box } = await render(row({
    last_run_at: '2026-10-07T10:00:00Z', last_run_status: 'ok',
    last_run_ran_as: { user: 'one_off_user', scope: 'this run' },
    last_run_not_retried: 'not retried · credential was for this run only' }));
  const t = box.querySelector('[data-analysis-ran-as]').textContent.replace(/\s+/g, ' ');
  assert.match(t, /ran as one_off_user \(this run\)/);
  assert.match(t, /not retried · credential was for this run only/);
  const plain = await render(row({ last_run_at: '2026-10-07T10:00:00Z' }));
  assert.equal(plain.box.querySelector('[data-analysis-ran-as]'), null, 'a stored-credential run claims no ran-as');
});

test('section 8 (optional slice): the dialog sends the credential only on Run once, and a password alone is refused', async () => {
  const { document } = makeDomEnvironment();
  const app = await loadAppModule();
  const sent = [];
  app.openAnalysisOverrideDialog(row(), 'laz_local_adventureworks', (c) => sent.push(c));
  const body = document.querySelector('#wl-detail-body');
  const user = body.querySelector('[data-run-override-user]');
  const pw = body.querySelector('[data-run-override-password]');
  assert.equal(pw.getAttribute('value'), null, 'a password is never an attribute');
  pw.value = 'fake-not-real';
  body.querySelector('[data-act="go"]').click();
  await new Promise((r) => setTimeout(r, 10));
  assert.deepEqual(sent, [], 'a password with no user sends nothing');
  assert.match(body.querySelector('[data-run-override-error]').textContent, /Type both a database user and a password/);
  user.value = 'one_off_user';
  body.querySelector('[data-act="go"]').click();
  await new Promise((r) => setTimeout(r, 10));
  assert.deepEqual(sent, [{ user: 'one_off_user', password: 'fake-not-real' }]);
});

test('section 9: the five scouting rows name the Scan and their step', async () => {
  const steps = { schema_inventory: 'postgres_schema_and_stats', db_activity_signals: 'postgres_operations',
    credential_capability: 'credential_capability' };
  for (const [aid, step] of Object.entries(steps)) {
    const { box } = await render(row({ analysis_id: aid, definitions: cov({ runs_in: [{ display_name: SCAN, step }] }) }));
    const cov1 = box.querySelector('[data-analysis-coverage]');
    assert.equal(cov1.textContent.replace(/\s+/g, ' ').trim(), `in ${SCAN}`, aid);
    assert.equal(cov1.querySelector('[title]').title, `step ${step}`, 'the step is on hover');
  }
});

test('section 9: the bundle side-effects under "Other stages" say they also run when the Scan runs', async () => {
  const { box } = await render(row({ analysis_id: 'db_external_dependencies', tier: 'analysis',
    definitions: cov({ also_in: [{ display_name: SCAN, step: 'postgres_operations' }] }) }));
  assert.match(box.querySelector('[data-analysis-coverage]').textContent.replace(/\s+/g, ' '),
    /also runs when Database Scouting Scan runs$/);
});

test('section 9: an analysis a definition no longer covers says it runs on its own', async () => {
  const { box } = await render(row({ definitions: cov({ not_in: [{ display_name: SCAN, step: '' }] }) }));
  assert.match(box.querySelector('[data-analysis-coverage]').textContent.replace(/\s+/g, ' '),
    /not part of Database Scouting Scan · runs on its own/);
});

test('section 9: several definitions are counted, with the list one gesture away', async () => {
  const { box } = await render(row({ definitions: cov({ runs_in: [
    { display_name: 'A', step: 's1' }, { display_name: 'B', step: 's1' }] }) }));
  const d = box.querySelector('[data-analysis-coverage] details');
  assert.match(d.querySelector('summary').textContent.replace(/\s+/g, ' '), /in 2 definitions/);
  assert.deepEqual([...d.querySelectorAll('[title="step s1"]')].map((x) => x.textContent), ['A', 'B']);
});

test('section 9: the definition row says "3 steps · runs 7 analyses", every one its steps produce, the list one gesture away; no claim when the server did not say', async () => {
  const { document } = makeDomEnvironment();
  const app = await loadAppModule();
  const box = document.createElement('div');
  document.body.appendChild(box);
  const a = (id) => ({ analysis_id: id, name: id });
  box.innerHTML = app.surveyRowHtml({ display_name: SCAN, qualified_name: 'GovActionProcess::X',
    steps: [1, 2, 3].map((i) => ({ qualified_name: `s${i}` })),
    runs_analyses: { own: ['a', 'b', 'c', 'd', 'e'].map(a), also: [a('f'), a('g')] } });
  const t = box.textContent.replace(/\s+/g, ' ');
  assert.match(t, /3 steps/);
  assert.match(t, /runs 7 analyses/);
  assert.equal(box.querySelectorAll('[data-runs-analyses] ul')[0].querySelectorAll('li').length, 5);
  assert.match(box.querySelector('[data-runs-analyses]').textContent, /for other stages, from the same steps/);
  box.innerHTML = app.surveyRowHtml({ display_name: SCAN, qualified_name: 'GovActionProcess::X', steps: [] });
  assert.equal(box.querySelector('[data-runs-analyses]'), null);
});

test('a definition whose steps are not known never says "0 steps", nor that it produces nothing', async () => {
  const { document } = makeDomEnvironment();
  const app = await loadAppModule();
  const box = document.createElement('div');
  document.body.appendChild(box);
  const words = (over) => {
    box.innerHTML = app.surveyRowHtml({ display_name: SCAN, qualified_name: 'GovActionProcess::X', steps: [], ...over });
    return box.textContent.replace(/\s+/g, ' ');
  };
  const failed = words({ error: 'unsupported' });
  assert.match(failed, /its steps could not be read/);
  assert.doesNotMatch(failed, /0 steps|nothing declared/);
  assert.match(words({}), /step count not known.*produces · not stated/);
  assert.match(words({ step_count: 0 }), /0 steps/, 'a real zero stays');
  assert.match(words({ steps: [{ annotation_types: [] }] }), /1 step.*produces · its steps declare no result types/);
  assert.match(words({ steps: [{ annotation_types: [] }], unregistered_steps: ['x'] }), /produces · not stated/);
  assert.match(words({ steps: [{ executes_at: 'egeria' }] }), /produces · not stated/);
});

test('a file system row shows what the analysis found, not that its run ended', async () => {
  const { document } = makeDomEnvironment();
  const app = await loadAppModule();
  const ran = { last_run_at: '2026-12-14T10:00:00Z', last_run_status: 'success' };
  const { RESULT_GLYPH } = await import('/static/next/fs-step-results.js');
  for (const st of ['found', 'part', 'none', 'cannot']) {
    const g = app.analysisRowGlyph({ ...ran, result_state: st });
    assert.deepEqual([g.glyph, g.said], RESULT_GLYPH[st], st);
  }
  assert.equal(app.analysisRowGlyph({ ...ran }).glyph, '✓', 'no result known: the run, as before');
  assert.notEqual(app.analysisRowGlyph({ ...ran, last_run_status: 'error', result_state: 'found' }).glyph, '✓', 'a failed run is never ticked');
  const box = document.createElement('div');
  box.innerHTML = app.analysisIndexRowHtml(row({ last_run_at: '', result_state: 'found', cost: { basis: 'declared', declared: 'fast' } }));
  assert.match(box.textContent, /read from what is already stored/);
  assert.match(box.textContent, /usually fast, not timed yet/);
  assert.doesNotMatch(box.textContent, /not yet run|declared/);
  box.innerHTML = app.analysisIndexRowHtml(row({ last_run_at: '', result_state: 'failed' }));
  assert.match(box.textContent, /\?[\s\S]*its result could not be read/);
  // A repository's result stored when it was indexed, with no run of its own.
  const kept = { last_run_at: '', result_state: '', stored_result: true, stored_at: new Date(Date.now() - 3 * 86400000).toISOString() };
  box.innerHTML = app.analysisIndexRowHtml(row(kept));
  assert.match(box.textContent, /result stored 3d ago/);
  assert.match(app.analysisIndexRowHtml(row({ ...kept, stored_at: '' })), /read from what is already stored/);
  assert.doesNotMatch(box.textContent, /not yet run/);
  assert.equal(app.analysisRowGlyph({ ...ran, ...kept }).glyph, '✓');
  // A missing security policy is a gap, never a tick.
  const card = document.createElement('div');
  card.innerHTML = app.byAnalysisCardHtml('s', 'security', 'Security', '', { status: 'done', board: { id: 'security', has_results: true,
    analyses: [{ analysis_id: 'repo_conventions', results: { findings: [
      { check_name: 'security_policy_content', label: 'not_found', summary: 'No SECURITY.md-style file found.' }] } }] } }, new Set(), true);
  const finding = card.querySelector('[data-check="security_policy_content"]');
  assert.match(finding.textContent, /⚠/);
  assert.doesNotMatch(finding.textContent, /✓/);
});

test('a definition whose steps ran on their own says so; its names for builders are under "technical details"', async () => {
  const { document } = makeDomEnvironment();
  const app = await loadAppModule();
  const words = (steps_run) => app.lastRunHtml({ steps_run }).replace(/<[^>]*>/g, '').replace(/\s+/g, ' ');
  const newest = new Date(Date.now() - 3 * 86400000).toISOString();
  assert.match(words({ ran: 7, of: 7, newest }), /^not run as one survey · all 7 of its steps have run on their own, the newest 3d ago$/);
  assert.match(words({ ran: 1, of: 3, newest }), /1 of its 3 steps has run on their own/);
  assert.equal(words(undefined), 'not yet run');
  const box = document.createElement('div');
  box.innerHTML = app.surveyRowHtml({ display_name: 'S', qualified_name: 'GovActionProcess::S', steps: [{ annotation_types: ['ResourceMeasureAnnotation'] }] });
  const fold = box.querySelector('[data-def-technical]');
  assert.equal(fold.open, false);
  assert.match(fold.textContent, /GovActionProcess::S[\s\S]*ResourceMeasureAnnotation/);
  fold.remove();
  assert.doesNotMatch(box.textContent, /GovActionProcess|Annotation/);
});
