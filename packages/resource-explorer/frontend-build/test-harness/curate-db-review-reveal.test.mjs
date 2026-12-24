/** Behavior: T71-6 S7, a database's data-class review rows (owner decision 3, 2026-12-12). Real app.js and router, the
 *  T71-6 real-shape database (curate-kinds-kit.mjs: 25 data-class matches, 20 drawn). What is pinned:
 *    - each row's Confirm, Reject and select box show on hover OR keyboard focus, and always without hover; they are
 *      never hidden, disabled or out of the tab order, and the row's verdict words stay in view;
 *    - "select all shown" is in view; the selection bar appears only once a row is selected;
 *    - the bar's Confirm sends, for each selected row, the same request a row's own Confirm sends; a refused row stays
 *      selected and is counted. */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { wait, mount } from './curate-kinds-kit.mjs';

const norm = (el) => (el ? el.textContent.replace(/\s+/g, ' ').trim() : '');
const REVEAL = (g) => ['opacity-0', `group-hover/${g}:opacity-100`, `group-focus-within/${g}:opacity-100`, 'focus:opacity-100', '[@media(hover:none)]:opacity-100'];

async function review({ refuse = [], slow = 0 } = {}) {
  const r = await mount('database', { shape: 'real' });
  const inner = globalThis.fetch;
  const puts = [];
  globalThis.fetch = async (url, opts = {}) => {
    if ((opts.method || 'GET') === 'PUT' && String(url).includes('/review/verdict')) {
      const body = JSON.parse(opts.body);
      puts.push(body);
      if (slow) await wait(slow);
      if (refuse.includes(body.key)) return { ok: false, status: 409, statusText: 'refused', json: async () => ({ detail: 'refused' }) };
      return { ok: true, status: 200, json: async () => ({}) };
    }
    return inner(url, opts);
  };
  r.document.querySelector('[data-subtab="curate_structure"]').click();
  await wait(500);
  assert.ok(r.document.querySelector('[data-db-review]'), 'the review is drawn');
  return { ...r, puts };
}

test('a row\'s Confirm, Reject and select box show on hover or focus, and stay in the tab order', async () => {
  const { document } = await review();
  const rows = document.querySelectorAll('[data-db-review-item]');
  assert.equal(rows.length, 20, 'the first page of rows');
  const row = rows[0];
  assert.match(row.className, /(^| )group\/dbrow( |$)/);
  for (const b of row.querySelectorAll('[data-db-review-verdict]')) {
    for (const c of REVEAL('dbrow')) assert.ok(b.classList.contains(c), `${c} on ${b.dataset.dbReviewVerdict}`);
    assert.equal(b.dataset.reveal, 'hover');
    assert.ok(!b.hidden && !b.disabled && b.tabIndex >= 0, 'reachable by Tab');
  }
  const box = row.querySelector('[data-db-review-select]');
  for (const c of REVEAL('dbrow')) assert.ok(box.classList.contains(c), `${c} on the select box`);
  assert.ok(row.querySelector('[data-db-review-verdict-words]'), 'the verdict words stay in view');
  assert.doesNotMatch(row.querySelector('[data-db-review-verdict-words]').className, /opacity-0/);
});

test('select all shown is in view; the bar appears once a row is selected, and a selected box stays visible', async () => {
  const { document } = await review();
  assert.ok(document.querySelector('[data-db-select-all-shown]'));
  assert.equal(document.querySelector('[data-db-selection-bar]'), null, 'nothing selected, no bar');
  const box = document.querySelector('[data-db-review-select]');
  box.checked = true; box.dispatchEvent(new document.defaultView.Event('change', { bubbles: true }));
  await wait(50);
  assert.match(norm(document.querySelector('[data-db-selected-count]')), /1 selected/);
  assert.doesNotMatch(document.querySelector('[data-db-review-select]').className, /(^| )opacity-0( |$)/, 'a ticked box is shown');
  document.querySelector('[data-db-select-all-shown]').click();
  await wait(50);
  assert.match(norm(document.querySelector('[data-db-selected-count]')), /20 selected/);
  document.querySelector('[data-db-selection-clear]').click();
  await wait(50);
  assert.equal(document.querySelector('[data-db-selection-bar]'), null);
});

test('the bar\'s Confirm sends each selected row\'s own verdict request; a refused row stays selected', async () => {
  const { document, puts } = await review({ refuse: ['sales.t7.c7::DC2'] });
  for (const key of ['sales.t6.c6::DC1', 'sales.t7.c7::DC2']) {
    const box = document.querySelector(`[data-db-review-select="${key}"]`);
    box.checked = true; box.dispatchEvent(new document.defaultView.Event('change', { bubbles: true }));
    await wait(30);
  }
  document.querySelector('[data-db-selection-verdict="confirm"]').click();
  await wait(300);
  assert.deepEqual(puts, [
    { kind: 'db_data_class', key: 'sales.t6.c6::DC1', verdict: 'confirm' },
    { kind: 'db_data_class', key: 'sales.t7.c7::DC2', verdict: 'confirm' },
  ], 'the same body a row\'s Confirm sends, one per row');
  assert.match(norm(document.querySelector('[data-db-selected-count]')), /1 selected/, 'the refused row is still selected');
  assert.match(norm(document.querySelector('[data-db-selection-feedback]')), /1 not saved/);
});

const tick = async (document, key) => {
  const box = document.querySelector(`[data-db-review-select="${key}"]`);
  box.checked = true; box.dispatchEvent(new document.defaultView.Event('change', { bubbles: true }));
  await wait(20);
};

test('the Reviewer\'s note 1 on #1237: while a bulk run is going, the bar is held, even after a redraw', async () => {
  const { document, puts } = await review({ slow: 120 });
  await tick(document, 'sales.t6.c6::DC1');
  await tick(document, 'sales.t7.c7::DC2');
  document.querySelector('[data-db-selection-verdict="confirm"]').click();
  await wait(40);                                             // the first request is in flight
  const held = () => [...document.querySelectorAll('[data-db-selection-verdict], [data-db-selection-clear]')];
  assert.ok(held().length === 3 && held().every((b) => b.disabled), 'the bar is held while the run goes');
  assert.match(norm(document.querySelector('[data-db-selection-feedback]')), /saving/);
  await tick(document, 'sales.t8.c8::DC3');                   // a redraw mid-run
  assert.ok(held().every((b) => b.disabled), 'a redraw during the run keeps the bar held');
  document.querySelector('[data-db-selection-verdict="reject"]').click();
  document.querySelector('[data-db-selection-verdict="confirm"]').click();
  await wait(600);
  assert.deepEqual(puts.map((p) => `${p.key} ${p.verdict}`), ['sales.t6.c6::DC1 confirm', 'sales.t7.c7::DC2 confirm'],
    'no second run started beside the first');
  assert.ok(held().every((b) => !b.disabled), 'the bar is live again once the run ends');
});

test('the Reviewer\'s note 2 on #1237: a refused row shows the server\'s reason, as its own press would, and so does the bar', async () => {
  const { document } = await review({ refuse: ['sales.t7.c7::DC2'] });
  await tick(document, 'sales.t6.c6::DC1');
  await tick(document, 'sales.t7.c7::DC2');
  document.querySelector('[data-db-selection-verdict="confirm"]').click();
  await wait(300);
  assert.equal(norm(document.querySelector('[data-db-review-item="sales.t7.c7::DC2"] [data-db-review-feedback]')), 'not saved · refused');
  assert.equal(norm(document.querySelector('[data-db-review-item="sales.t6.c6::DC1"] [data-db-review-feedback]')), '');
  assert.equal(norm(document.querySelector('[data-db-selection-feedback]')), '1 not saved · refused · still selected');
});

// 2026-12-24 (project owner, on the 6.4 walk): a short list always shows its buttons, a long one says they are there,
// and the bar counts and sends only the rows a press would change.
const bands = await import('../../resource_explorer/web/static/next/stages/curate-bands.js');
const rowsOf = (n, verdict = null) => Array.from({ length: n }, (_, i) => (
  { key: `k${i}`, path: `s.t.c${i}`, data_class: 'DC', verdict: verdict && { verdict, by: 'someone', at: '2026-12-24' } }));
const drawn = (items, selected = new Set()) => {
  const div = globalThis.document.createElement('div');
  div.innerHTML = bands.databaseReviewHtml({ items }, { n: 20 }, true, selected);
  return div;
};

test('up to five rows always show Confirm, Reject and the box; six hide them and say so', async () => {
  await review();
  const short = drawn(rowsOf(5));
  assert.equal(short.querySelectorAll('[data-db-review-verdict]').length, 10);
  assert.equal(short.querySelectorAll('[data-reveal]').length, 0);
  assert.doesNotMatch(short.innerHTML, /opacity-0/);
  assert.equal(short.querySelector('[data-db-review-hint]'), null);
  const long = drawn(rowsOf(6));
  assert.equal(long.querySelectorAll('[data-reveal="hover"]').length, 18);
  assert.equal(norm(long.querySelector('[data-db-review-hint]')), bands.DB_REVIEW_HOVER_HINT);
});

test('the bar offers only what would change something', async () => {
  await review();
  const two = drawn(rowsOf(2, 'confirm'), new Set(['k0', 'k1']));
  assert.equal(two.querySelector('[data-db-selection-verdict="confirm"]'), null, 'both are confirmed already');
  assert.equal(norm(two.querySelector('[data-db-selection-verdict="reject"]')), 'reject 2');
  const mixed = [...rowsOf(1, 'confirm'), { ...rowsOf(2)[1] }];
  const bar = drawn(mixed, new Set(['k0', 'k1']));
  assert.equal(norm(bar.querySelector('[data-db-selection-verdict="confirm"]')), 'confirm 1');
  assert.equal(norm(bar.querySelector('[data-db-selection-verdict="reject"]')), 'reject 2');
  assert.deepEqual(bands.dbRowsToChange(new Set(['k0', 'k1']), mixed, 'confirm'), ['k1'], 'and sends only that one');
});

test('a ticked row that already has the verdict is not left ticked after the press', async () => {
  const { document, puts } = await review();
  const inner = globalThis.fetch;
  globalThis.fetch = async (url, opts = {}) => {            // the re-read review: the first row is confirmed already
    const r = await inner(url, opts);
    if ((opts.method || 'GET') !== 'GET' || !/\/review$/.test(String(url))) return r;
    const body = await r.json();
    for (const it of body.items) if (it.key === 'sales.t6.c6::DC1') it.verdict = { verdict: 'confirm', by: 'someone', at: '2026-12-24' };
    return { ok: true, status: 200, json: async () => body };
  };
  await tick(document, 'sales.t6.c6::DC1');
  document.querySelector('[data-db-selection-verdict="confirm"]').click();
  await wait(300);
  puts.length = 0;
  await tick(document, 'sales.t6.c6::DC1');
  await tick(document, 'sales.t7.c7::DC2');
  assert.equal(norm(document.querySelector('[data-db-selection-verdict="confirm"]')), 'confirm 1');
  document.querySelector('[data-db-selection-verdict="confirm"]').click();
  await wait(300);
  assert.deepEqual(puts.map((p) => p.key), ['sales.t7.c7::DC2']);
  assert.equal(document.querySelector('[data-db-selection-bar]'), null, 'nothing is left selected');
});
