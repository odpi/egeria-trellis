/** Behavior: a publish waiting for a private investigation's owner is a line on its Start card, not a run in flight
 *  (SYNTHETIC data). The card draws "waiting for <owner> to publish since <date>" with Withdraw for the person it ran
 *  as, nothing that polls, and its own button. */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { makeDomEnvironment, ensureLoaderRegistered } from './dom-harness.mjs';

async function load() {
  const { document } = makeDomEnvironment();
  ensureLoaderRegistered();
  const sv = await import('/static/next/start-view.js');
  return { document, sv };
}

const CARD = {
  kind: 'filesystem', slug: 'box', numbers: [], status: [], needs_you: [], in_flight: false, in_flight_words: '',
  button: { state: 'survey_again', words: 'Survey again', enabled: true, run: 'survey' },
  publish_waits: [{ id: 'w1', owner: 'alice', since: '2026-12-13T12:00:00+00:00', yours: false, withdraw: true,
    words: 'waiting for alice to publish since 2026-12-13 12:00' }],
};

test('a wait is its own plain line with Withdraw, and the card is not in flight', async () => {
  const { document, sv } = await load();
  const host = document.createElement('div');
  host.innerHTML = sv.cardBodyHtml(CARD);
  const line = host.querySelector('[data-start-wait="w1"]');
  assert.ok(line, 'the wait line is drawn');
  assert.match(line.textContent, /waiting for alice to publish since 2026-12-13 12:00/);
  assert.equal(line.querySelector('[data-start-withdraw="w1"]').textContent, 'Withdraw');
  assert.equal(host.querySelector('[data-start-inflight]'), null, 'a wait is not a run in flight');
});

test('no Withdraw for someone it did not run as', async () => {
  const { document, sv } = await load();
  const host = document.createElement('div');
  host.innerHTML = sv.cardBodyHtml({ ...CARD, publish_waits: [{ ...CARD.publish_waits[0], withdraw: false }] });
  assert.ok(host.querySelector('[data-start-wait="w1"]'));
  assert.equal(host.querySelector('[data-start-withdraw]'), null);
});
