/** Behavior: a local file system says where its path comes from, and a changed source offers "Accept the new source"
 *  (SYNTHETIC data only). The real reach-provenance.js header and start-view.js card body against a jsdom DOM. */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { makeDomEnvironment, ensureLoaderRegistered } from './dom-harness.mjs';

const text = (el) => (el ? el.textContent.replace(/\s+/g, ' ').trim() : '');

async function load() {
  const { document, window } = makeDomEnvironment();
  globalThis.fetch = async () => ({ ok: true, status: 200, headers: new Map(), json: async () => ({}), text: async () => '{}' });
  globalThis.location = window.location; globalThis.history = window.history;
  ensureLoaderRegistered();
  return { document, rp: await import('/static/next/reach-provenance.js'), sv: await import('/static/next/start-view.js') };
}

test('the header says where the path comes from, and nothing when it is not recorded', async () => {
  const { document, rp } = await load();
  const host = document.createElement('div');
  host.innerHTML = rp.reachHeaderHtml({ mount_source: 'on fileserver · SMB' });
  assert.equal(text(host.querySelector('[data-mount-source-line]')), 'Where the path comes from: on fileserver · SMB');
  assert.equal(rp.reachHeaderHtml({}), '', 'zero bytes when nothing is recorded');
});

test('a changed source is one plain line with "Accept the new source"', async () => {
  const { document, sv } = await load();
  const host = document.createElement('div');
  host.innerHTML = sv.problemHtml({ line: 'Not read · /Volumes/Share_1 now comes from otherserver, not fileserver',
    why: 'Survey · by someone · refused · /Volumes/Share_1 now comes from otherserver, not fileserver · nothing read',
    action: { kind: 'accept_source', words: 'Accept the new source', entity_slug: 'brains', confirm: 'Accept it?' } });
  assert.equal(text(host.querySelector('[data-start-last-failed]')), 'Not read · /Volumes/Share_1 now comes from otherserver, not fileserver');
  assert.equal(text(host.querySelector('[data-start-accept-source]')), 'Accept the new source');
  assert.equal(host.querySelector('[data-start-take-out]'), null);
});
