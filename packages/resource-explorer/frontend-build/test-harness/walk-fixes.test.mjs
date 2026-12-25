/** Behavior: what a walk through a file system found on the pages. Home never opens empty; a card's reason is the one its
 *  button acts on; a link to the patterned columns opens their list; the analyses list offers no run that is no use; a step
 *  with nothing hashed has no result; the Publish table says plain words. SYNTHETIC data only. */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { makeDomEnvironment, ensureLoaderRegistered, loadAppModule } from './dom-harness.mjs';

const text = (el) => (el ? el.textContent.replace(/\s+/g, ' ').trim() : null);
async function start() {
  const { document } = makeDomEnvironment(); ensureLoaderRegistered();
  return { document, sv: await import('/static/next/start-view.js') };
}
const item = (slug, state, facts = {}) => ({ head: { kind: 'filesystem', slug, name: slug }, state, detail: null, facts });
const page = (sv, document, items, f = {}, opts = {}) => {
  const filters = { ...sv.DEFAULT_FILTERS, state: 'needs', kind: 'all', q: '', ...f };
  const a = sv.arrange(items, filters);
  const el = document.createElement('div');
  el.innerHTML = sv.sectionsHtml(a, filters, new Set(), opts);
  return { a, el, said: text(el.querySelector('[data-start-nothing-needs]')) };
};

test('Home with nothing that needs you says so and shows the resources', async () => {
  const { document, sv } = await start();
  const { a, el, said } = page(sv, document, [item('a', 'up_to_date'), item('b', 'stale', { stale: true })]);
  assert.equal(said, 'Nothing needs you.');
  assert.equal(a.rest.length, 2);
  assert.ok(el.querySelector('[data-start-section="rest"]'));
  assert.equal(page(sv, document, [item('a', 'needs'), item('b', 'up_to_date')]).said, null, 'something needs you');
});

test('Home never says nothing needs you when it could not tell, or while it is still reading', async () => {
  const { document, sv } = await start();
  const unknown = /^Nothing found that needs you, but some resources could not be read\.$/;
  assert.match(page(sv, document, [item('a', 'up_to_date'), item('b', 'could_not_read', { could_not_read: true })]).said, unknown);
  assert.match(page(sv, document, [item('a', 'up_to_date')], {}, { unlisted: true }).said, unknown);
  assert.equal(page(sv, document, [item('a', 'up_to_date'), item('b', 'reading')]).said, null);
  assert.equal(page(sv, document, [item('a', 'up_to_date'), item('b', 'needs')], { q: 'a' }).said, 'Nothing here needs you.', 'a search hides the rest');
  assert.match(text(page(sv, document, [], {}, { unlisted: true }).el), /^No resource could be listed/);
});

test('a card whose button is Match gives that as its reason, after a failure', async () => {
  const { sv } = await start();
  const card = { button: { state: 'match', words: 'Match' }, stale: { stale: true, why: 'surveyed 40 days ago' }, numbers: [{ state: 'match_older' }], needs_you: [] };
  assert.equal(sv.cardReasons(card)[0].words, 'not matched since the last survey');
  assert.deepEqual(sv.cardReasons({ ...card, last_run_failed: 'x' }).map((r) => r.kind), ['failed', 'not_matched', 'stale']);
});

test('for every button, the first reason is the one that button answers; only a failure comes before it', async () => {
  const { sv } = await start();
  const n = (words, more = {}) => ({ words, counts: true, link: null, ...more });
  const needs = (mine) => [n('x could not be read', { could_not_read: true }), n('2 to review'), n('1 to publish'),
    n('not published yet', { not_published: true }), n('no description yet')].map((x) => (x.words === mine ? { ...x, for_button: true } : x));
  const FIRST = { overview: 'not surveyed yet', survey_again: 'stale: old', reimport: 'stale: old', match: 'data classes not matched yet',
    review: '2 to review', publish: '1 to publish', attend: 'no description yet', could_not_read: 'x could not be read' };
  for (const [state, words] of Object.entries(FIRST)) {
    for (const counts of [true, false]) {
      const card = { button: { state }, stale: { stale: true, why: 'old', counts }, numbers: [{ state: 'not_matched' }], needs_you: needs(words) };
      assert.equal(sv.cardReasons(card)[0].words, words, `${state}, its age ${counts ? 'counts' : 'does not count'}`);
      assert.deepEqual(sv.cardReasons({ ...card, last_run_failed: 'x' }).slice(0, 2).map((r) => r.words)[1], words, `${state} after a failure`);
    }
  }
});

test('the fold says how many more reasons it holds, once', async () => {
  const { document, sv } = await start();
  const el = document.createElement('div');
  const n = (words) => ({ words, counts: true, link: null });
  el.innerHTML = sv.cardBodyHtml({ kind: 'db', slug: 'd', numbers: [], needs_you: [n('one'), n('two'), n('three')], button: { state: 'up_to_date' } }, {}, { layout: 'list' });
  assert.equal(text(el.querySelector('[data-start-more] > summary')), '2 more reasons');
  assert.equal(text(el.querySelector('[data-start-reason]')), 'one');
});

test('a link to the patterned columns opens the closed sections around their list', async () => {
  const { document, sv } = await start();
  document.body.innerHTML = '<details id="o"><summary>x</summary><details id="i" data-fs-class-patterned><summary>y</summary></details></details>';
  assert.equal(await sv.scrollToSection(document, 'patterned-columns', { tries: 1, intervalMs: 1 }), true);
  assert.ok(document.querySelector('#o').open && document.querySelector('#i').open);
});

test('the analyses list says why there is no run, or what comes first', async () => {
  const { document } = makeDomEnvironment();
  const app = await loadAppModule();
  const row = (own_press) => { const el = document.createElement('div');
    el.innerHTML = app.analysisIndexRowHtml({ analysis_id: 'x', name: 'X', runnable: true, questions: [], definitions: { runs_in: [], also_in: [], not_in: [] }, own_press }); return el; };
  assert.ok(row({}).querySelector('[data-analysis-run]'));
  const same = row({ stage: 'assessment', no_run: 'running it again will not change this' });
  assert.equal(same.querySelector('[data-analysis-run]'), null);
  assert.match(text(same), /running it again will not change this/);
  const first = row({ stage: 'assessment', needs_first: { label: 'Content hashes' } });
  assert.match(text(first), /needs Content hashes first · run both on Assessment ›/);
  assert.equal(first.querySelector('[data-analysis-go-stage]').dataset.analysisGoStage, 'assessment');
  assert.match(text(row({ stage: 'assessment', needs_first: { label: 'X', cannot: 'cannot run here' } })), /cannot run here/);
});

test('words an older version stored are read in plain words', async () => {
  await start();
  const { plainWords } = await import('/static/next/format.js');
  assert.equal(plainWords('no profile fits these names; generic hides build output only'), 'the names here do not suggest any known layout');
});

test('the lines for other stages name their steps', async () => {
  await start();
  const { foldedLine } = await import('/static/next/fs-survey.js');
  const html = '<div class="text-caps uppercase tracking-caps text-ink-muted">Derived results</div><span data-fs-section-answer> · 3 results</span>';
  assert.equal(foldedLine(html, 'File activity and Permissions'), 'Derived results · File activity and Permissions · 3 results');
  assert.equal(foldedLine(html), 'Derived results · 3 results');
});
