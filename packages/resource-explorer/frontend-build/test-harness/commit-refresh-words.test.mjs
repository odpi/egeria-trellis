/** Database Publish while Egeria refreshes: what it is doing, how long the last one took when that is known, never a guess. */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { ensureLoaderRegistered, makeDomEnvironment } from './dom-harness.mjs';

ensureLoaderRegistered();
const { document } = makeDomEnvironment();
const rec = (state) => ({ id: 'abcdef1234', state: 'running', steps: [{ name: 'survey', state: 'skipped' }, { name: 'refresh', state }, { name: 'read_back', state: 'pending' }] });

async function hint(state, lastRefreshS) {
  const { commitStepsHtml } = await import('/static/next/stages/curate-scope.js');
  const host = document.createElement('div');
  host.innerHTML = commitStepsHtml(rec(state), { lastRefreshS });
  const el = host.querySelector('[data-scope-refresh-hint]');
  return el && el.textContent.replace(/\s+/g, ' ').trim();
}

test('the running refresh says what Egeria is doing and that the page can be left', async () => {
  assert.equal(await hint('running', 87), 'Egeria is refreshing all the databases and schemas it catalogs, not only this one. '
    + 'The last refresh took about 90 seconds. You can leave this page: the publish carries on.');
});

test('with no measured time, no time is given', async () => {
  for (const none of [null, undefined, 0]) assert.doesNotMatch(await hint('running', none), /took|second|minute/);
});

test('a refresh that is not running has no hint', async () => {
  for (const state of ['pending', 'done', 'skipped', 'requested']) assert.equal(await hint(state, 87), null, state);
});

test('the time is rounded to what a person reads', async () => {
  const { lastRefreshWords } = await import('/static/next/stages/curate-scope.js');
  assert.match(lastRefreshWords(2), /about 5 seconds$/);
  assert.match(lastRefreshWords(16), /about 15 seconds$/);
  assert.match(lastRefreshWords(58), /about 60 seconds$/);
  assert.match(lastRefreshWords(119), /about 2 minutes$/);
  assert.equal(lastRefreshWords(null), '');
});
