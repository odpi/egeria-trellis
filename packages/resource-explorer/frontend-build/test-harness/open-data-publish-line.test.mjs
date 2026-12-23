/** The open data publish result: one plain line first, a failure said in it, and Egeria's own names only in the closed fold. */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { ensureLoaderRegistered, makeDomEnvironment } from './dom-harness.mjs';

ensureLoaderRegistered();
const { document } = makeDomEnvironment();

const step = (name, outcome, words = 'words') => ({ step: name, outcome, words });
const proof = (steps, more = {}) => ({ guid: 'guid-1', reused: false, complete: true, steps: [step('asset', 'created', 'DataSet OpenData::x'), ...steps],
  read_back: { matched: true, type_name: 'DataSet', qualified_name: 'OpenData::x' }, ...more });
const WRITTEN = [step('origin', 'written', 'DigitalResourceOrigin names the publisher'), step('scope', 'written'), step('licence', 'kept_as_property')];

async function drawn(p, url) {
  const { proofHtml } = await import('/static/next/open-data-publish.js');
  const host = document.createElement('div');
  host.innerHTML = proofHtml(p, url);
  return { host, line: host.querySelector('[data-od-publish-state]').textContent.trim(), fold: host.querySelector('[data-od-publish-details]') };
}

test('a full publish is one plain line, with the names in a closed fold', async () => {
  const { line, fold, host } = await drawn(proof(WRITTEN));
  assert.equal(line, 'Published to Egeria. Publisher and coverage recorded; license kept as text.');
  assert.equal(fold.hasAttribute('open'), false);
  for (const name of ['guid-1', 'OpenData::x', 'DigitalResourceOrigin']) {
    assert.ok(!line.includes(name) && fold.textContent.includes(name), name);
  }
  assert.doesNotMatch(host.textContent, /licence/);
  assert.equal(host.querySelector('[data-od-publish-portal]'), null);
});

test('a failed step is said in the first line, before what worked', async () => {
  const { line, host } = await drawn(proof([step('origin', 'failed', 'refused'), step('scope', 'written'), step('licence', 'linked')], { complete: false }));
  assert.equal(line, 'Published to Egeria in part. Publisher could not be recorded; coverage recorded; license linked.');
  assert.equal(host.querySelector('[data-od-publish-state]').getAttribute('data-od-publish-state'), 'incomplete');
});

test('an asset that could not be read back is never called published', async () => {
  const { line, host } = await drawn(proof(WRITTEN, { complete: false, read_back: { matched: false, why: 'no answer' } }), 'https://portal/x');
  assert.match(line, /^Sent to Egeria, but it could not be read back to check\./);
  assert.doesNotMatch(line, /Published/);
  assert.equal(host.querySelector('[data-od-publish-portal]'), null);
});

test('what the source did not give, and a coverage left alone, have their own words', async () => {
  const none = [step('origin', 'not_written'), step('scope', 'not_written'), step('licence', 'not_written')];
  assert.equal((await drawn(proof(none))).line, 'Published to Egeria. No publisher given by the source; no coverage given by the source; no license given by the source.');
  const again = proof([step('origin', 'written'), step('scope', 'not_written'), step('licence', 'linked')],
    { reused: true, read_back: { matched: true, type_name: 'DataSet', qualified_name: 'OpenData::x', has_data_scope: true } });
  assert.equal((await drawn(again)).line, 'Published to Egeria again. Publisher recorded; coverage left as it was; license linked.');
});

test('the Portal link is drawn when the server gives an address', async () => {
  const { host } = await drawn(proof(WRITTEN), 'https://portal/tech-catalog?guid=guid-1');
  assert.equal(host.querySelector('[data-od-publish-portal]').getAttribute('href'), 'https://portal/tech-catalog?guid=guid-1');
});
