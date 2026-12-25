/** A publish's steps: one count, the reason a step was skipped on its own line, and the refresh box that starts as needed. */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { ensureLoaderRegistered, makeDomEnvironment } from './dom-harness.mjs';

ensureLoaderRegistered();
const { document } = makeDomEnvironment();
const flat = (el) => el.textContent.replace(/\s+/g, ' ').trim();
const steps = [{ name: 'publish_elements', state: 'done' }, { name: 'owner', state: 'skipped', detail: 'no owner entered for this database yet' },
  { name: 'leave_outs', state: 'skipped', not_needed: true, detail: 'no schema to delete or archive' }];

test('the heading counts every step once', async () => {
  const { commitStepsHtml } = await import('/static/next/stages/curate-scope.js');
  const host = document.createElement('div');
  host.innerHTML = commitStepsHtml({ id: 'abcdef1234', state: 'done', steps });
  assert.equal(flat(host.querySelector('[data-scope-steps-head]')), 'Publish · commit abcdef12 · done · 3 steps: 1 done, 1 not needed, 1 skipped · 0 failed');
});

test('a step that lacked something says what on its own line, with the way to it', async () => {
  const { commitStepsHtml } = await import('/static/next/stages/curate-scope.js');
  const host = document.createElement('div');
  host.innerHTML = commitStepsHtml({ id: 'abcdef1234', state: 'done', steps });
  const owner = host.querySelector('[data-scope-commit-step="owner"]');
  assert.match(flat(owner), /Set owner · skipped: no owner entered for this database yet · Context ›/);
  assert.equal(owner.querySelector('details'), null);
  assert.ok(owner.querySelector('button[data-goto-context]'));
  const leave = host.querySelector('[data-scope-commit-step="leave_outs"]');
  assert.match(flat(leave), /Leave outs · not needed details/);
  assert.ok(leave.querySelector('summary').classList.contains('underline'), 'the fold reads as something to press');
});
