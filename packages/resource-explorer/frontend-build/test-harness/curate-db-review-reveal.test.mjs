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

async function review({ refuse = [] } = {}) {
  const r = await mount('database', { shape: 'real' });
  const inner = globalThis.fetch;
  const puts = [];
  globalThis.fetch = async (url, opts = {}) => {
    if ((opts.method || 'GET') === 'PUT' && String(url).includes('/review/verdict')) {
      const body = JSON.parse(opts.body);
      puts.push(body);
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
