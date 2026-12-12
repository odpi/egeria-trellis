/** Behavior: T71-6 S3, one Publish for a repository (owner decision 1 and the A sequence, 2026-12-12). Real app.js and
 *  router, the shared T71-6 stub servers (curate-kinds-kit.mjs), with the publish routes answered here so the order
 *  of the requests can be read. What is pinned:
 *    - the one press on the Describe summary runs the report, then the commit, then the architecture, in that order,
 *      each with the request its own press sends, and never two at once;
 *    - a step with nothing to do or blocked is skipped and said; a failed step stops the rest, and the line says so;
 *    - the summary says what the press sends; Contents and Structure have no press of their own, only a link to it;
 *    - the press is held (disabled) while the sequence runs. */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { wait, mount, panelOf } from './curate-kinds-kit.mjs';

const norm = (el) => (el ? el.textContent.replace(/\s+/g, ' ').trim() : '');
const PLAN = { components: { to_write: [{ path: 'packages/x', name: 'x' }] }, blueprints: { to_write: [] }, label: 'Publish 1 component' };

/** Mount, then answer the publish routes here and record every POST and architecture read, in order. */
async function repo({ reportStatus = 200, archPlan = PLAN, archStatus = 200, gate = null } = {}) {
  const r = await mount('repository');
  const inner = globalThis.fetch;
  const calls = [];
  let release = null;
  globalThis.fetch = async (url, opts = {}) => {
    const u = String(url); const method = opts.method || 'GET';
    const ok = (body) => ({ ok: true, status: 200, json: async () => body });
    const bad = (status) => ({ ok: false, status, statusText: 'down', json: async () => ({ detail: 'down' }) });
    if (method === 'POST' && u.includes('/publish-report')) {
      calls.push('report');
      if (gate) await new Promise((res) => { release = res; });
      return reportStatus === 200 ? ok({}) : bad(reportStatus);
    }
    if (u.includes('/architecture/publish-plan')) { calls.push('arch-plan'); return ok(archPlan); }
    if (method === 'POST' && u.includes('/architecture/publish')) { calls.push('arch'); return archStatus === 200 ? ok({}) : bad(archStatus); }
    if (method === 'POST' && u.includes('/curate/commit')) { calls.push('commit'); return ok({ curation: { id: 'c1', steps: [] }, activity_id: '' }); }
    return inner(url, opts);
  };
  return { ...r, calls, release: () => release && release() };
}
const summary = (document) => document.querySelector('[data-curate-tab-summary="curate_describe"]');
const press = (document) => summary(document).querySelector('[data-summary-press]');

test('the summary says what the one press sends', async () => {
  const { document } = await repo();
  const goes = summary(document).querySelector('[data-summary-goes]');
  assert.ok(goes, 'a "sends" part on the Describe line');
  assert.match(norm(goes), /^sends the report with tags, group and feedback/);
  assert.match(norm(goes), /the accepted components and blueprints$/, 'the architecture is named before Structure is read');
  assert.ok(press(document), 'the one press is on the line');
});

test('the press runs the report, then (the commit skipped and said) the architecture, in order', async () => {
  const { document, calls } = await repo();
  press(document).click();
  await wait(600);
  assert.deepEqual(calls.filter((c) => c !== 'arch-plan'), ['report', 'arch'], 'report first, then the architecture; nothing else written');
  assert.ok(calls.indexOf('arch-plan') > calls.indexOf('report'), 'the architecture plan is read only after the report went');
  const words = norm(summary(document).querySelector('[data-summary-sequence]'));
  assert.match(words, /^report sent · contents skipped/, 'the blocked commit is said, not hidden');
  assert.match(words, /architecture: 1 written$/);
});

test('a report that fails stops the rest, and the line says what did not run', async () => {
  const { document, calls } = await repo({ reportStatus: 500 });
  press(document).click();
  await wait(600);
  assert.deepEqual(calls, ['report'], 'no architecture read or write after a failed report');
  assert.equal(norm(summary(document).querySelector('[data-summary-sequence]')), 'report not published · contents and architecture not run');
});

test('with nothing accepted waiting, the architecture step is skipped and said', async () => {
  const { document, calls } = await repo({ archPlan: { components: { to_write: [] }, blueprints: { to_write: [] } } });
  press(document).click();
  await wait(600);
  assert.equal(calls.includes('arch'), false);
  assert.match(norm(summary(document).querySelector('[data-summary-sequence]')), /architecture: nothing accepted waiting$/);
});

test('a failed architecture write is said', async () => {
  const { document } = await repo({ archStatus: 500 });
  press(document).click();
  await wait(600);
  assert.match(norm(summary(document).querySelector('[data-summary-sequence]')), /architecture not published · /);
});

test('the press is held while the sequence runs, and a second press sends nothing', async () => {
  const { document, calls, release } = await repo({ gate: true });
  press(document).click();
  await wait(100);
  assert.equal(press(document).disabled, true, 'held while the report runs');
  press(document).click();
  document.querySelector('[data-curate-tab-panel] [data-publish-go]')?.click();
  await wait(100);
  assert.deepEqual(calls, ['report'], 'one report only');
  release();
  await wait(600);
  assert.equal(press(document).disabled, false, 'free again once the last step answered');
});

test('Contents and Structure have no press of their own: each links to the one Publish', async () => {
  const { document } = await repo();
  const commit = document.querySelector('[data-curate-go]');
  assert.ok(commit, 'the commit control is still in the page (its handler is step 2)');
  assert.equal(commit.hidden, true, 'and hidden');
  const link = commit.parentElement.querySelector('[data-one-publish-goto]');
  assert.match(norm(link), /sent by Publish on Describe/);
  document.querySelector('[data-subtab="curate_structure"]').click();
  await wait(500);
  const arch = document.querySelector('[data-architecture-go]');
  assert.ok(arch && arch.hidden, 'the architecture press is hidden');
  assert.ok(arch.parentElement.querySelector('[data-one-publish-goto]'));
  assert.match(norm(summary(document).querySelector('[data-summary-goes]')), /1 component$/, 'once read, the summary counts it');
  arch.parentElement.querySelector('[data-one-publish-goto]').click();
  await wait(200);
  assert.equal(panelOf(document, 'curate_describe').hidden, false, 'the link goes to Describe');
  assert.equal(panelOf(document, 'curate_structure').hidden, true);
});

test('the sequence: a failed commit stops the architecture; a done one goes on (one-publish.js)', async () => {
  await mount('repository');
  const { registerCommitStep, runAfterReport } = await import('/static/next/stages/one-publish.js');
  const order = [];
  const architecture = async () => { order.push('arch'); return { state: 'done', word: 'architecture: 1 written' }; };
  registerCommitStep('s', async () => { order.push('commit'); return { state: 'failed', word: 'contents not finished' }; });
  assert.equal(await runAfterReport('s', { state: 'done', word: 'report sent' }, { architecture }),
    'report sent · contents not finished · architecture not run');
  assert.deepEqual(order, ['commit']);
  order.length = 0;
  registerCommitStep('s', async () => { order.push('commit'); return { state: 'done', word: 'contents published' }; });
  assert.equal(await runAfterReport('s', { state: 'done', word: 'report sent' }, { architecture }),
    'report sent · contents published · architecture: 1 written');
  assert.deepEqual(order, ['commit', 'arch']);
  order.length = 0;
  registerCommitStep('other', async () => { order.push('commit'); return { state: 'done', word: 'x' }; });
  await runAfterReport('s', { state: 'done', word: 'report sent' }, { architecture });
  assert.deepEqual(order, ['arch'], "another resource's commit is never run");
});
