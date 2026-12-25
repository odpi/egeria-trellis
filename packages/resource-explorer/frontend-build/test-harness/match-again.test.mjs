/** Behavior: a confirmed match that cannot go until the match is run again says so, with a link to the match, beside the
 *  matches, in the list of what Publish sends and on the Publish's own step. SYNTHETIC data only. */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { makeDomEnvironment, ensureLoaderRegistered } from './dom-harness.mjs';

const WORDS = 'not sent yet · the survey that found this match is not in Egeria · run the data-class match again, then Publish';
const text = (el) => el.textContent.replace(/\s+/g, ' ').trim();
async function dom() {
  const { document } = makeDomEnvironment(); ensureLoaderRegistered();
  const host = document.createElement('div'); document.body.appendChild(host);
  return { host };
}

test('the preview says when Publish also looks for columns, and only then', async () => {
  const { host } = await dom();
  const pub = await import('/static/next/stages/publish.js');
  const words = 'Publish also checks for columns Egeria has listed since';
  host.innerHTML = pub.goesOutHtml({ goes_out: { columns: { count: 3, words } } });
  assert.equal(text(host.querySelector('[data-goes-out="columns"]')), words);
  host.innerHTML = pub.goesOutHtml({ goes_out: { columns: null } });
  assert.equal(host.querySelector('[data-goes-out="columns"]'), null);
});

test('the link stands beside the words in all three places, and nowhere else', async () => {
  const { host } = await dom();
  const bands = await import('/static/next/stages/curate-bands.js');
  const scope = await import('/static/next/stages/curate-scope.js');
  const pub = await import('/static/next/stages/publish.js');
  const again = { count: 2, words: WORDS };
  const item = { key: 'k', path: 's.t.c', data_class: 'Email', verdict: null, egeria: '' };
  host.innerHTML = bands.databaseReviewHtml({ items: [item], gone: [], match_again: again }, { n: 5 }, true);
  assert.match(text(host.querySelector('[data-db-review-match-again]')), /^2 confirmed · not sent yet .* then Publish open the match ›$/);
  host.innerHTML = bands.databaseReviewHtml({ items: [item], gone: [], match_again: null }, { n: 5 }, true);
  assert.equal(host.querySelector('[data-match-again]'), null);

  host.innerHTML = pub.goesOutHtml({ goes_out: { match_again: again, data_values: { count: 0 } } });
  assert.match(text(host.querySelector('[data-goes-out="match_again"]')), /2 data-class matches .*not sent yet/);
  assert.ok(host.querySelector('[data-match-again]'));

  const step = (detail) => scope.commitStepsHtml({ id: '1', state: 'done', steps: [{ name: 'data_values', state: 'partly sent', detail }] });
  host.innerHTML = step(`2 not published: ${WORDS}`);
  assert.ok(host.querySelector('[data-scope-commit-step="data_values"] [data-match-again]'));
  host.innerHTML = step('1 not published: the class is a DRAFT');
  assert.equal(host.querySelector('[data-match-again]'), null);
});
