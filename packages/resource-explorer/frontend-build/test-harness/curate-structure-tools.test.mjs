/** Behavior: T71-6 S5, a repository's Structure tools (2026-12-12). Real app.js and router, the shared T71-6 stub
 *  servers (curate-kinds-kit.mjs). What is pinned:
 *    - the component tree has ONE tool row: find, readings, sort and "select all shown"; the sentence above it holds
 *      no press;
 *    - the selection bar is drawn only once something is selected, and carries the bulk Accept/Reject;
 *    - each row's Accept/Reject shows on hover OR keyboard focus, and always without hover (owner decision 3): it is
 *      never hidden, disabled or taken out of the tab order, so Tab reaches every row's actions;
 *    - a branch's presses are not revealed by hovering one of its leaves (named groups). */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { wait, mount, panelOf } from './curate-kinds-kit.mjs';

const norm = (el) => el.textContent.replace(/\s+/g, ' ').trim();

async function structure() {
  const r = await mount('repository');
  r.document.querySelector('[data-subtab="curate_structure"]').click(); await wait(400);
  const d = r.document.getElementById('curate-sec-made-of');
  d.open = true; d.dispatchEvent(new d.ownerDocument.defaultView.Event('toggle'));
  await wait(600);
  assert.ok(r.document.querySelector('#component-tree [data-branch]'), 'the tree is drawn');
  return r;
}

test('one tool row: find, readings, sort and select all shown; the sentence above holds no press', async () => {
  const { document } = await structure();
  const tree = document.getElementById('component-tree');
  const rows = tree.querySelectorAll('[data-tree-tools]');
  assert.equal(rows.length, 1, 'one tool row');
  for (const sel of ['[data-tree-search]', '[data-tree-readings-open]', '[data-tree-sort="size"]', '[data-tree-sort="confidence"]', '[data-select-all-shown]']) {
    assert.ok(rows[0].querySelector(sel), `${sel} is on the tool row`);
    assert.equal(tree.querySelectorAll(sel).length, 1, `${sel} appears once`);
  }
  const sentence = tree.firstElementChild;
  assert.match(norm(sentence), /component paths accepted/);
  assert.equal(sentence.querySelector('button, input'), null, 'the sentence is words only');
});

test('the selection bar appears only once something is selected, with the bulk Accept/Reject', async () => {
  const { document } = await structure();
  const bar = () => document.querySelector('[data-selection-bar]');
  assert.equal(bar(), null, 'nothing selected, no bar');
  const box = document.querySelector('[data-branch-select="packages/x"]');
  box.checked = true; box.dispatchEvent(new document.defaultView.Event('change', { bubbles: true }));
  await wait(200);
  assert.ok(bar(), 'a bar once a row is selected');
  assert.ok(bar().querySelector('[data-selection-verdict="accepted"]') && bar().querySelector('[data-selection-verdict="rejected"]'));
  bar().querySelector('[data-selection-clear]').click(); await wait(200);
  assert.equal(bar(), null, 'cleared, the bar goes');
});

test('a row\'s Accept/Reject show on hover or focus, and stay in the tab order', async () => {
  const { document } = await structure();
  const row = document.querySelector('[data-branch="packages/x"]');
  assert.match(row.className, /(^| )group\/branch( |$)/, 'the row is the group');
  const presses = [...row.querySelectorAll('[data-branch-verdict]')];
  assert.equal(presses.length, 2);
  for (const b of presses) {
    assert.equal(b.dataset.reveal, 'hover');
    for (const c of ['opacity-0', 'group-hover/branch:opacity-100', 'group-focus-within/branch:opacity-100', 'focus:opacity-100', '[@media(hover:none)]:opacity-100']) {
      assert.ok(b.classList.contains(c), `${c} on ${b.dataset.branchVerdict}`);
    }
    assert.equal(b.tagName, 'BUTTON');
    assert.ok(!b.hidden && !b.disabled && b.tabIndex >= 0, 'reachable by Tab');
    assert.doesNotMatch(b.className, /(^| )(hidden|invisible)( |$)|pointer-events-none/, 'not taken out of view for the keyboard');
  }
  // Tab order inside the row: select box, open, then the two presses
  const focusable = [...row.querySelectorAll('button, input, select, textarea, a[href], summary')]
    .filter((el) => !el.closest('[data-branch-leaves]')).map((el) => Object.keys(el.dataset)[0]);
  assert.deepEqual(focusable.slice(-2), ['branchVerdict', 'branchVerdict']);
});

test('a leaf\'s presses belong to the leaf\'s own group, not the branch\'s', async () => {
  const { leafRowHtml } = await import('/static/next/stages/curate.js');
  const html = leafRowHtml({ path: 'packages/x/a', type: 'Service', verdict: null, proposals: [] }, 'only');
  const host = (await mount('repository')).document.createElement('div');
  host.innerHTML = html;
  const leaf = host.firstElementChild;
  assert.match(leaf.className, /(^| )group\/leaf( |$)/);
  for (const b of leaf.querySelectorAll('[data-leaf-verdict]')) {
    assert.ok(b.classList.contains('group-hover/leaf:opacity-100'));
    assert.ok(!b.classList.contains('group-hover/branch:opacity-100'), 'hovering the branch does not reveal a leaf\'s presses');
  }
});
