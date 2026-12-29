/** Behaviour: a repository's Publish page says what the publish did about the owner, in the server's words, beside the
 *  report's result, and says nothing extra when the server has none (SYNTHETIC data only). */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { makeDomEnvironment, ensureLoaderRegistered } from './dom-harness.mjs';

const KEPT = 'the owner already recorded in Egeria was kept';
const AT = '2026-12-29T16:05:00+00:00';
const ROW = { word: 'published', read_at: AT, surveyed_at: AT, annotation_count: 8, reused: true };
const CONFIRM = { state: 'confirmed', word: 'published 12-29 · confirmed', read_at: AT };

async function load() {
  const { document } = makeDomEnvironment();
  ensureLoaderRegistered();
  const m = await import('/static/next/stages/publish.js');
  const draw = (html) => { const box = document.createElement('div'); box.innerHTML = html; return box; };
  return { m, draw };
}
const owner = (box) => box.querySelector('[data-publish-owner]');

for (const [name, row] of [
  ['confirmed', { ...ROW, confirm: CONFIRM }],
  ['sent, not read back', { ...ROW, word: 'sent', confirm: { state: 'unconfirmed', word: 'published 12-29 · not yet confirmed' } }],
  ['no confirmation', ROW],
  ['sent, no confirmation', { ...ROW, word: 'sent' }],
]) {
  test(`${name}: the owner's words are on the result line, once, and absent when there are none`, async () => {
    const { m, draw } = await load();
    const said = draw(m.inEgeriaHtml({ in_egeria: true, row: { ...row, owner_words: KEPT } }));
    assert.equal(said.querySelectorAll('[data-publish-owner]').length, 1);
    assert.equal(owner(said).textContent, `· ${KEPT}`);
    assert.equal(owner(draw(m.inEgeriaHtml({ in_egeria: true, row: { ...row, owner_words: '' } }))), null);
    assert.equal(owner(draw(m.inEgeriaHtml({ in_egeria: true, row }))), null);
  });
}

test('the words are escaped', async () => {
  const { m, draw } = await load();
  const box = draw(m.inEgeriaHtml({ in_egeria: true, row: { ...ROW, confirm: CONFIRM, owner_words: '<b>x</b>' } }));
  assert.equal(box.querySelector('b'), null);
});
