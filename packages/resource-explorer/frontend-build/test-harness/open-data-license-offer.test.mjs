/** After a publish: the license type question. Nothing is sent without a yes; a similar one is offered first. */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { ensureLoaderRegistered, makeDomEnvironment } from './dom-harness.mjs';

ensureLoaderRegistered();
const { document, window } = makeDomEnvironment();
const OFFER = { question_name: 'cc-by-4.0', name: '', needs_name: true, address: 'https://a.test/by', address_from: 'stated',
  address_words: 'stated by the publisher', terms: '<b>credit us</b>', near: [], near_words: '', qualified_name: 'q', compared_name: 'CC BY' };
const settle = () => new Promise((r) => setTimeout(r, 10));

async function mount(offer, answer) {
  const { mountLicenseOffer } = await import('/static/next/open-data-license.js');
  const sent = [];
  globalThis.fetch = async (url, init) => {
    sent.push({ url: String(url), body: JSON.parse(init.body) });
    return new Response(JSON.stringify(answer), { status: 200, headers: { 'content-type': 'application/json' } });
  };
  const host = document.createElement('div');
  document.body.appendChild(host);
  const proofs = [];
  mountLicenseOffer(host, 'd1', offer, (p) => proofs.push(p));
  return { host, sent, proofs, q: (n) => host.querySelector(`[data-od-license-${n}]`) };
}
const type = (el, v) => { el.value = v; el.dispatchEvent(new window.Event('input')); };

test('yes sends the name, the address and what was shown, and hands back the new proof', async () => {
  const m = await mount(OFFER, { linked: true, words: 'ok', proof: { guid: 'g' } });
  assert.match(m.host.textContent, /Egeria has no license type for cc-by-4\.0\. Add it\?/);
  assert.match(m.host.textContent, /stated by the publisher/);
  assert.equal(m.q('open').getAttribute('href'), 'https://a.test/by');
  assert.equal(m.q('terms').querySelector('b'), null);                       // stated text is text, never markup
  m.q('yes').click(); await settle();
  assert.equal(m.sent.length, 0);                                            // a readable name is asked for
  assert.match(m.q('said').textContent, /readable name/);
  m.q('name').value = 'CC BY 4.0';
  m.q('yes').click(); await settle();
  assert.match(m.sent[0].url, /\/datasets\/d1\/license-type$/);
  assert.deepEqual(m.sent[0].body, { name: 'CC BY 4.0', address: 'https://a.test/by', seen: [] });
  assert.deepEqual(m.proofs, [{ guid: 'g' }]);
});

test('no sends nothing and leaves the result', async () => {
  const m = await mount(OFFER, {});
  m.q('no').click(); await settle();
  assert.equal(m.sent.length, 0);
  assert.equal(m.q('offer'), null);
});

test('only http and https can be opened or sent, and an edited address is no longer "stated"', async () => {
  const m = await mount({ ...OFFER, name: 'X' }, {});
  type(m.q('address'), 'javascript:alert(1)');
  assert.equal(m.q('open'), null);
  assert.equal(m.q('from').textContent, 'entered by you');
  m.q('yes').click(); await settle();
  assert.equal(m.sent.length, 0);
  assert.match(m.q('said').textContent, /http/);
});

test('a similar license type can be used instead', async () => {
  const near = [{ guid: 'jac', name: 'CC BY 4.0', why: 'a similar name', address: '', qualified_name: 'x' }];
  const m = await mount({ ...OFFER, near }, { linked: true, words: 'ok', proof: { guid: 'g' } });
  assert.match(m.q('near').textContent, /a similar name · it has no address/);
  m.q('use').click(); await settle();
  assert.deepEqual(m.sent[0].body, { use: 'jac', compared_name: 'CC BY' });
});

test('one that appeared since is shown, and what was typed is kept', async () => {
  const near = [{ guid: 'new', name: 'Theirs', why: 'the same address', address: 'https://a.test/by', qualified_name: 'x' }];
  const m = await mount(OFFER, { linked: false, words: 'Egeria now holds a similar license type', proof: null, license_offer: { ...OFFER, near } });
  m.q('name').value = 'Mine';
  m.q('yes').click(); await settle();
  assert.equal(m.host.querySelectorAll('[data-od-license-offer]').length, 1);
  assert.equal(m.q('name').value, 'Mine');
  assert.match(m.q('said').textContent, /now holds a similar/);
  assert.equal(m.proofs.length, 0);
});

test('a refusal by Egeria is said in the open, not only in Details', async () => {
  const words = 'Egeria did not let you add a license type · the dataset stays published, with its license as text';
  const m = await mount({ ...OFFER, name: 'X' }, { linked: false, words, proof: { guid: 'g' } });
  m.q('yes').click(); await settle();
  assert.equal(m.proofs.length, 1);
  assert.equal(m.q('not-linked').textContent, words);
});

test('nothing to ask draws nothing', async () => {
  const m = await mount(null, {});
  assert.equal(m.host.innerHTML, '');
});
