/** Publish is kept in view at the top of Contents: a bar that copies the state of the commit panel at the foot of the
 *  section and presses the panel's own buttons. */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { baseView, setUp, flat, wait, calls } from './scope-test-kit.mjs';

const ARCHIVED = {
  node: 'schema', name: 'sales', archived_guid: 'ad2724e6-0', archived_at: '2026-10-09T01:28:08', date: '2026-10-09',
  words: 'archived · 2026-10-09', text: 'sales: archived in Egeria · re-including creates a new element',
};
const PREVIEW = (over = {}) => ({
  manifest: { lines: [{ id: 're_publishes', mechanism: 1, text: 'RE publishes the server and database assets.' }] },
  can_commit: true, button: 'Publish · 1 schema', blockers: [], leave_out: [], refused: [], collisions: [], needs_confirmation: [], ...over,
});
const declared = () => baseView({ declared: { declared: true, by: 'me', at: '2026-10-04T08:00:00', kind: 'declare', baseline_survey_at: '' } });
const q = (ctx, s) => ctx.document.querySelector(s);
const line = (ctx) => flat(q(ctx, '[data-publish-bar-line]'));
const top = (ctx) => q(ctx, '[data-publish-bar-btn]');
const commits = (ctx) => calls(ctx.server, 'POST', '/commit').filter((c) => c.url.endsWith('/commit'));
async function until(what, ok) {
  for (let i = 0; i < 100; i += 1) { if (ok()) return; await wait(20); }
  assert.fail(`never happened: ${what}`);
}
async function open(preview, opts = {}, view = declared()) {
  const ctx = await setUp(view, { ...opts, beforeOpen: ({ server }) => { server.preview = preview; } });
  const fold = q(ctx, '[data-scope-collapse]');
  if (fold.getAttribute('aria-expanded') === 'false') fold.click();
  await until('the panel is drawn', () => q(ctx, '[data-scope-commit-panel]'));
  await wait(20);
  return ctx;
}

test('the bar is the first thing in the section, above the list, and stays in view', async () => {
  const ctx = await open(PREVIEW());
  const bar = q(ctx, '[data-publish-bar]');
  assert.ok(bar.classList.contains('sticky') && bar.style.top === '-18px');
  const FOLLOWING = 4;
  assert.ok(bar.compareDocumentPosition(q(ctx, '[data-scope-tree]')) & FOLLOWING);
  assert.equal(bar, bar.parentElement.firstElementChild);
});

test('ready: the same words on the button as below, and one press sends one commit', async () => {
  const ctx = await open(PREVIEW());
  assert.equal(line(ctx), 'Ready to publish');
  assert.equal(flat(top(ctx)), 'Publish · 1 schema');
  assert.equal(top(ctx).disabled, false);
  let release; ctx.server.holdCommit = new Promise((r) => { release = r; });
  top(ctx).click();
  await until('the bar says it is sending', () => flat(top(ctx)) === 'sending…');
  assert.equal(top(ctx).disabled, true);
  top(ctx).click();
  release();
  await until('the bar says it was sent', () => line(ctx) === 'sent · waiting for Egeria');
  assert.equal(commits(ctx).length, 1);
  assert.ok(!(commits(ctx)[0].body.confirm_reinclude || []).length, 'Publish never confirms a re-include');
});

test('while Egeria is read the bar says so and Publish is off', async () => {
  const { commitCheckingHtml, publishBarState } = await import('/static/next/stages/curate-scope.js');
  const ctx = await open(PREVIEW());
  q(ctx, '[data-scope-commit]').innerHTML = commitCheckingHtml();
  await wait(20);
  assert.match(line(ctx), /^Checking in Egeria what Publish would do/);
  assert.equal(top(ctx).disabled, true);
  assert.equal(publishBarState(q(ctx, '[data-publish-bar]').parentElement).jump, false);
});

test('when Publish is off the bar gives the reason', async () => {
  const ctx = await open(PREVIEW({ can_commit: false, button: 'Publish · 0 schemas', blockers: ['nothing to commit: choose at least one schema to publish'] }));
  assert.match(line(ctx), /nothing chosen: include at least one schema/);
  assert.equal(top(ctx).disabled, true);
});

test('signed out: Publish and Re-include are both off in the bar', async () => {
  const ctx = await open(PREVIEW({ needs_confirmation: [ARCHIVED] }), { signedIn: false });
  assert.equal(top(ctx).disabled, true);
  assert.equal(q(ctx, '[data-publish-bar-reinclude-btn]').disabled, true);
});

test('an archived schema is named in the bar, and Re-include there confirms exactly that one', async () => {
  const other = { ...ARCHIVED, name: 'archive', archived_guid: 'bbbb-1', text: 'archive: archived in Egeria' };
  const ctx = await open(PREVIEW({ needs_confirmation: [ARCHIVED, other] }));
  const row = q(ctx, '[data-publish-bar-archived="archive"]');
  assert.equal(flat(row), 'archive is archived in Egeria, so Publish leaves it out. Re-include archive');
  assert.equal(row.querySelector('button').getAttribute('title'), other.text);
  row.querySelector('button').click();
  await until('one commit is sent', () => commits(ctx).length === 1);
  assert.deepEqual(commits(ctx)[0].body.confirm_reinclude, [{ node: 'schema', name: 'archive', archived_guid: 'bbbb-1' }]);
});

const closed = async (ctx) => { q(ctx, '[data-scope-collapse]').click(); await wait(20); };
const press = (ctx, detail) => top(ctx).dispatchEvent(new ctx.window.MouseEvent('click', { bubbles: true, cancelable: true, detail }));

for (const [what, prepare] of [['with its panel already drawn', () => {}], ['with no panel drawn', (ctx) => { q(ctx, '[data-scope-commit]').innerHTML = ''; }]]) {
  test(`closed ${what}: the bar only offers the check, and pressing it never publishes`, async () => {
    const ctx = await open(PREVIEW());
    await closed(ctx);
    prepare(ctx);
    await wait(20);
    assert.equal(line(ctx), 'What Publish would do has not been checked yet');
    assert.equal(flat(top(ctx)), 'Check what Publish would do');
    assert.equal(top(ctx).disabled, false);
    assert.equal(q(ctx, '[data-publish-bar-jump]').hidden, true, 'nothing on screen to go to');
    press(ctx, 1);
    assert.equal(q(ctx, '[data-scope-body]').hidden, false);
    await until('the panel is on screen', () => q(ctx, '[data-scope-commit-panel]') && flat(top(ctx)) === 'Publish · 1 schema');
    assert.equal(commits(ctx).length, 0);
  });

  test(`closed ${what}: a double-click, or Enter held down, opens and does not publish; a later press does`, async () => {
    const { setPublishBarHoldMs } = await import('/static/next/stages/curate-scope.js');
    setPublishBarHoldMs(200);
    const ctx = await open(PREVIEW());               // the check is read once here, so the panel is drawn at once below
    const reads = calls(ctx.server, 'GET', '/commit-preview').length;
    await closed(ctx);
    prepare(ctx);
    press(ctx, 1);
    await until('the panel is drawn', () => q(ctx, '[data-scope-commit-panel]'));
    await wait(10);
    assert.equal(calls(ctx.server, 'GET', '/commit-preview').length, reads, 'the check already read is used');
    assert.equal(top(ctx).disabled, true, 'Publish is off just after opening');
    press(ctx, 2);
    press(ctx, 0);
    await wait(30);
    assert.equal(commits(ctx).length, 0);
    await until('Publish comes on', () => !top(ctx).disabled);
    press(ctx, 2);
    assert.equal(commits(ctx).length, 0, 'the second click of a double-click never publishes');
    press(ctx, 1);
    await until('one commit is sent', () => commits(ctx).length === 1);
    setPublishBarHoldMs(900);
  });
}

test('while a choice is being saved, Publish and Re-include are off above and below, and come back', async () => {
  const ctx = await open(PREVIEW({ needs_confirmation: [ARCHIVED] }));
  const below = () => q(ctx, '[data-scope-commit-btn]');
  let release; ctx.server.holdPut = new Promise((r) => { release = r; });
  ctx.document.querySelector('[data-scope-act="set"][data-scope-schema="archive"]').click();
  await wait(20);
  assert.equal(line(ctx), 'saving your choice…');
  for (const b of [below(), top(ctx), q(ctx, '[data-scope-reinclude-btn]'), q(ctx, '[data-publish-bar-reinclude-btn]')]) assert.equal(b.disabled, true);
  press(ctx, 1); below().click();
  await wait(20);
  assert.equal(commits(ctx).length, 0);
  release();
  await until('ready again, on a new check', () => !top(ctx).disabled && line(ctx) === 'Ready to publish');
  assert.equal(q(ctx, '[data-publish-bar-reinclude-btn]').disabled, false);
});

test('a choice that could not be saved gives Publish back', async () => {
  const ctx = await open(PREVIEW());
  ctx.server.failPut = 'no';
  ctx.document.querySelector('[data-scope-act="set"][data-scope-schema="archive"]').click();
  await until('the row says it was not saved', () => q(ctx, '[data-scope-not-saved]'));
  await until('Publish is on again', () => !top(ctx).disabled && line(ctx) === 'Ready to publish');
  assert.equal(q(ctx, '[data-scope-commit-btn]').disabled, false);
  assert.equal(q(ctx, '[data-scope-commit-held]'), null);
});

test('an archived database stops Publish, and the bar says that, not that it is left out', async () => {
  const db = { node: 'database', name: 'adventureworks', archived_guid: 'cccc-2', words: 'archived · 2026-10-09', text: 'the database: archived in Egeria' };
  const ctx = await open(PREVIEW({ can_commit: false, blockers: ['the database is archived · 2026-10-09 · confirm Re-include'], needs_confirmation: [db] }));
  assert.equal(top(ctx).disabled, true);
  const row = q(ctx, '[data-publish-bar-archived]');
  assert.match(flat(row), /^The database is archived in Egeria, so Publish is off until you re-include it\./);
  row.querySelector('button').click();
  await until('one commit is sent', () => commits(ctx).length === 1);
  assert.deepEqual(commits(ctx)[0].body.confirm_reinclude, [{ node: 'database', name: 'adventureworks', archived_guid: 'cccc-2' }]);
});

test('a preview that could not be read leaves Publish off and says so', async () => {
  const ctx = await open(PREVIEW());
  q(ctx, '[data-scope-commit]').innerHTML = '<div data-scope-commit-error>could not be read</div>';
  await wait(20);
  assert.equal(line(ctx), 'Egeria could not be checked, so Publish is off');
  assert.equal(top(ctx).disabled, true);
});
