/** Behavior: T71-6 S4, a database's rarely used scope presses are on one folded "less often" line (2026-12-12).
 *  Real app.js and router, the scope test kit's stub server. What is pinned:
 *    - "Start a new baseline" and the Re-include presses are on ONE folded line at the END of the scope section, and
 *      nothing of them shows until it is opened; the line says what it holds;
 *    - the new-since words stay where they were, and the manifest still says (in words, with the archived cue) that
 *      the commit would re-include an archived element only on confirmation: nothing is hidden, only the presses move;
 *    - both presses still do what they did: one POST /redeclare; one commit naming the archived GUID;
 *    - with nothing rare to offer, the line is not drawn. */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { baseView, schema, table, setUp, flat, wait, calls } from './scope-test-kit.mjs';

const ARCHIVED = {
  node: 'schema', name: 'sales', archived_guid: 'ad2724e6-40e9-46a9-aaff-e3352c6b04bb', date: '2026-10-09',
  words: 'archived · 2026-10-09', text: 'sales: archived in Egeria · 2026-10-09 · re-including creates a new element',
};
const PREVIEW = (over = {}) => ({
  manifest: { lines: [{ id: 're_publishes', mechanism: 1, text: 'RE publishes the server and database assets.' }] },
  can_commit: false, button: 'Publish · 0 schemas', blockers: ['nothing to commit: choose at least one schema to publish'],
  leave_out: [], refused: [], collisions: [], needs_confirmation: [ARCHIVED], ...over,
});
function viewWithNew({ fresh = true } = {}) {
  const v = baseView({
    declared: { declared: true, by: 'dwolfson', at: '2026-10-04T08:00:00', kind: 'first', baseline_survey_at: '' },
    ...(fresh ? { new_since: { declared: true, schemas: 1, tables: 3, tables_in_known_schemas: 0, schema_names: ['coco_new'],
      text: '1 new schema (3 tables) not in your scope', since: '2026-10-04T08:00:00' } } : {}),
  });
  if (fresh) v.schemas.push(schema('coco_new', [table('coco_new', 'a')], { new_since: true }));
  return v;
}
async function open(view, preview) {
  const ctx = await setUp(view, { beforeOpen: ({ server }) => { server.preview = preview; } });
  const fold = ctx.document.querySelector('[data-scope-collapse]');
  if (fold && fold.getAttribute('aria-expanded') === 'false') { fold.click(); await wait(); }
  await wait();
  return ctx;
}
/** What a person sees: a closed <details> shows its summary only; hidden things are gone. */
function visible(el) {
  const root = el.cloneNode(true);
  root.querySelectorAll('[hidden]').forEach((x) => x.remove());
  root.querySelectorAll('details:not([open])').forEach((d) => [...d.children].filter((c) => c.tagName !== 'SUMMARY').forEach((c) => c.remove()));
  return root;
}

test('the rare presses are on one folded line at the end of the scope section, and say what it holds', async () => {
  const { document } = await open(viewWithNew(), PREVIEW());
  const body = document.querySelector('[data-scope-body]');
  const fold = body.querySelector('[data-scope-less-often]');
  assert.ok(fold, 'the line is drawn');
  assert.equal(body.querySelectorAll('[data-scope-less-often]').length, 1, 'one line');
  assert.equal(body.lastElementChild, fold, 'at the end of the section');
  assert.equal(fold.open, false, 'folded');
  assert.equal(flat(fold.querySelector('summary')), 'less often ▸ start a new baseline · 1 to re-include');
  assert.ok(fold.querySelector('[data-scope-redeclare]'), 'Start a new baseline is on it');
  assert.ok(fold.querySelector('[data-scope-reinclude="sales"] [data-scope-reinclude-btn]'), 'Re-include is on it');
  const seen = visible(body);
  assert.equal(seen.querySelector('[data-scope-redeclare]'), null, 'not shown until the line is opened');
  assert.equal(seen.querySelector('[data-scope-reinclude-btn]'), null, 'not shown until the line is opened');
});

test('nothing is hidden: the new-since words stay, and the manifest says the archived element needs confirmation', async () => {
  const { document } = await open(viewWithNew(), PREVIEW());
  assert.match(flat(document.querySelector('[data-scope-new-since]')), /^1 new schema \(3 tables\) not in your scope/);
  const note = document.querySelector('[data-scope-commit-panel] [data-scope-reinclude-note="sales"]');
  assert.ok(note, 'the manifest keeps a line for it');
  assert.ok(note.querySelector('[data-cue="archived"]'), 'with the archived cue');
  assert.match(flat(note), /re-included only on confirmation/);
  assert.equal(note.querySelector('button'), null, 'words, not a second press');
});

test('both presses still do what they did', async () => {
  {
    const ctx = await open(viewWithNew(), PREVIEW());
    ctx.document.querySelector('[data-scope-reinclude-btn]').click();
    await wait(80);
    const posts = calls(ctx.server, 'POST', '/commit').filter((c) => c.url.endsWith('/commit'));
    assert.equal(posts.length, 1);
    assert.deepEqual(posts[0].body.confirm_reinclude, [{ node: 'schema', name: 'sales', archived_guid: ARCHIVED.archived_guid }]);
  }
  {
    const ctx = await open(viewWithNew(), PREVIEW({ needs_confirmation: [] }));
    ctx.document.querySelector('[data-scope-redeclare]').click();
    await wait();
    assert.equal(calls(ctx.server, 'POST', '/redeclare').length, 1);
  }
});

test('with nothing rare to offer the line is not drawn', async () => {
  const { document } = await open(viewWithNew({ fresh: false }), PREVIEW({ needs_confirmation: [] }));
  const fold = document.querySelector('[data-scope-less-often]');
  assert.ok(!fold || fold.hidden, 'no empty "less often" line');
});

test('only the archived rows: the line says just that', async () => {
  const { document } = await open(viewWithNew({ fresh: false }), PREVIEW());
  const fold = document.querySelector('[data-scope-less-often]');
  assert.equal(fold.hidden, false);
  assert.equal(flat(fold.querySelector('summary')), 'less often ▸ 1 to re-include');
});
