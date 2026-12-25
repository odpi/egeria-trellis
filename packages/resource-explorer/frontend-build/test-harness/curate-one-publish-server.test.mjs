/** Behavior: T71-6 S3b, the one Publish runs on the server. Real app.js and router, the shared T71-6 stub servers, with
 *  the publish-all route and the run's own activity row answered here. What is pinned:
 *    - the press sends ONE request (publish-all, with the commit's part) and then only reads the run's row: the page
 *      runs no part itself (no report, commit or architecture request);
 *    - the summary line follows the row's words, and says the run's final words when it ends;
 *    - leaving Curate mid-run and coming back stops nothing and starts nothing: the line still follows the same run;
 *    - a page loaded while the run is going (a reload) finds it from its row and follows it, with no press;
 *    - another person's Publish is never said as this person's own, whether the page finds it or a press meets it;
 *    - where the server cannot queue it (`not_queued`), the page runs the parts itself, as S3 did, and says so. */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { wait, mount } from './curate-kinds-kit.mjs';

const norm = (el) => (el ? el.textContent.replace(/\s+/g, ' ').trim() : '');
const ok = (body) => ({ ok: true, status: 200, json: async () => body });
const summary = (document) => document.querySelector('[data-curate-tab-summary="curate_describe"]');
const sequence = (document) => norm(summary(document)?.querySelector('[data-summary-sequence]'));
const press = (document) => summary(document).querySelector('[data-summary-press]');
const ROW = 'act-chain-1';

/** A server holding one Publish run: `row.status`/`row.summary` are what GET /api/activity/<id> answers now. */
function server({ queued = true, listed = false, by = '', refused = '' } = {}) {
  const row = { id: ROW, status: 'running', summary: 'Publish · by me · queued',
    detail: JSON.stringify({ press_id: 'repo-publish', stage: 'queued', queued_at: new Date().toISOString() }) };
  const posts = [];
  const route = async (u, method, opts) => {
    if (method === 'POST' && /\/api\/egeria\/[^/]+\/publish-all$/.test(u)) {
      posts.push({ what: 'publish-all', body: JSON.parse(opts.body || '{}') });
      if (refused) return { ok: false, status: 409, json: async () => ({ detail: refused }), text: async () => JSON.stringify({ detail: refused }) };
      return ok(queued ? { status: 'started', activity_id: ROW, run_id: 'r1' } : { status: 'not_queued', words: 'runs in this page: test' });
    }
    if (method === 'POST' && /publish-report|\/curate\/commit|\/architecture\/publish$/.test(u)) { posts.push({ what: u.replace(/^.*\/api\//, '') }); return ok({}); }
    if (method === 'GET' && u.includes(`/api/activity/${ROW}`)) return ok(row);
    if (method === 'GET' && /\/api\/activity\/\?/.test(u) && u.includes('status=running')) return ok(listed && row.status === 'running' ? [row] : []);
    return undefined;
  };
  const step = (summaryWords, detail = {}) => { row.summary = `Publish · by me · ${summaryWords}`; row.detail = JSON.stringify({ press_id: 'repo-publish', by, stage: 'started', ...detail }); };
  const finish = (words, extra = {}) => {
    row.status = extra.failed_part ? 'error' : 'ok';
    row.summary = `Publish · by me · ${words}`;
    row.detail = JSON.stringify({ press_id: 'repo-publish', by, stage: 'finished', words, parts: {}, ...extra });
  };
  return { route, posts, step, finish, row };
}

test('the press sends one request and the page runs no part itself; the line follows the run to its end', async () => {
  const srv = server();
  const { document } = await mount('repository', { route: srv.route });
  press(document).click();
  await wait(300);
  assert.deepEqual(srv.posts.map((p) => p.what), ['publish-all'], 'one request: the server runs the parts');
  assert.ok('commit' in srv.posts[0].body, 'the commit part is sent with it');
  srv.step('report sent · contents publishing…');
  await wait(1300);
  assert.equal(sequence(document), 'report sent · contents publishing…', 'the line says where the run is');
  assert.ok(press(document).disabled, 'the press is held while it runs');
  srv.finish('report sent · contents published · architecture: 1 written');
  await wait(1500);
  assert.equal(sequence(document), 'report sent · contents published · architecture: 1 written');
  assert.ok(!press(document).disabled, 'released at the end');
  assert.deepEqual(srv.posts.map((p) => p.what), ['publish-all'], 'still nothing else written by the page');
});

test('leaving Curate mid-run and coming back stops nothing and starts nothing', async () => {
  const srv = server();
  const { document, app } = await mount('repository', { route: srv.route });
  press(document).click();
  await wait(300);
  srv.step('report publishing…');
  document.querySelector('#intent-nav button[data-stage="understanding"]').click();   // leave Curate
  await wait(600);
  assert.equal(summary(document), null, 'Curate is not on the page');
  srv.step('report sent · contents publishing…');
  await wait(1200);
  document.querySelector('#intent-nav button[data-stage="curate"]').click();          // come back
  await wait(1300);
  assert.equal(app.state.stage, 'curate');
  assert.equal(sequence(document), 'report sent · contents publishing…', 'the same run, where it is now');
  assert.ok(press(document).disabled, 'still held: a second press cannot start another');
  srv.finish('report sent · contents published · architecture: 1 written');
  await wait(1500);
  assert.equal(sequence(document), 'report sent · contents published · architecture: 1 written');
  assert.deepEqual(srv.posts.map((p) => p.what), ['publish-all'], 'one run, one request; nothing re-run on return');
});

test('a page loaded while the run is going finds it from its row and follows it, with no press', async () => {
  const srv = server({ listed: true });
  srv.step('report sent · contents publishing…');
  const { document } = await mount('repository', { route: srv.route });
  await wait(1300);
  assert.equal(sequence(document), 'report sent · contents publishing…', 'picked up from its own row');
  assert.ok(press(document).disabled, 'held while it runs');
  srv.finish('report not finished · contents and architecture not run', { failed_part: 'report' });
  await wait(1500);
  assert.equal(sequence(document), 'report not finished · contents and architecture not run', 'which part failed, and what did not run');
  assert.deepEqual(srv.posts, [], 'nothing sent: the page only followed');
});

test("someone else's Publish is followed under their name, and its failure is not offered as this person's to retry", async () => {
  const srv = server({ listed: true, by: 'ann' });
  srv.step('report publishing…');
  const { document } = await mount('repository', { route: srv.route });
  await wait(1300);
  assert.equal(sequence(document), "ann's Publish: report publishing…");
  srv.finish('report needs a project · contents and architecture not run', { failed_part: 'report', report_gate: 'context_required' });
  await wait(1500);
  assert.match(sequence(document), /^ann's Publish: report needs a project .* your own rating and notes, go only with your own Publish$/);
  assert.equal(document.querySelector('[data-publish-gate-panel]'), null, "the project question is theirs");
  assert.ok(!press(document).disabled, 'this person can now press');
  assert.deepEqual(srv.posts, []);
});

test("a press that meets someone else's Publish says it was not sent, and runs nothing in the page", async () => {
  const words = "ann's Publish is already going on this repository. Yours was not sent.";
  const srv = server({ refused: words });
  const { document } = await mount('repository', { route: srv.route });
  press(document).click();
  await wait(900);
  assert.ok(sequence(document).includes('Yours was not sent'), sequence(document));
  assert.deepEqual(srv.posts.map((p) => p.what), ['publish-all']);
  assert.ok(!press(document).disabled, 'released, to press again');
});

test('a run lost to a restart is said as not finished', async () => {
  const srv = server({ listed: true });
  srv.step('contents publishing…');
  const { document } = await mount('repository', { route: srv.route });
  await wait(300);
  srv.row.status = 'interrupted';
  srv.row.summary = 'Publish · by me · no longer running: the Resource Explorer process running it stopped';
  await wait(1500);
  assert.match(sequence(document), /^did not finish · /);
  assert.ok(!press(document).disabled);
});

test('where the server cannot queue it, the page runs the parts itself, as before', async () => {
  const srv = server({ queued: false });
  const { document } = await mount('repository', { route: srv.route });
  press(document).click();
  await wait(800);
  assert.deepEqual(srv.posts.map((p) => p.what).slice(0, 2), ['publish-all', 'egeria/egeria_git/publish-report'], 'asked first, then the report from the page');
});
