/** Behaviour: Q-0087, the glossary terms suggested for columns, on Curate for a database and a file system. The real
 *  glossary-review.js and re-api.js against a jsdom DOM; only fetch is stubbed, by a stateful server.
 *  - every state has the server's words: a run that could not check never reads as "no term matches";
 *  - one Confirm and Reject per suggestion, none for a column Egeria already links, and no "confirm all";
 *  - a verdict PUTs {kind, key, verdict} and the rows are drawn from a re-read, never from the click; it never POSTs;
 *  - a Publish re-reads; signed out, the buttons are off; a review that cannot be read says so. */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { makeDomEnvironment, ensureLoaderRegistered } from './dom-harness.mjs';

ensureLoaderRegistered();
const tick = (ms = 40) => new Promise((r) => setTimeout(r, ms));
const text = (el) => el.textContent.replace(/\s+/g, ' ').trim();
const ok = (b) => ({ ok: true, status: 200, json: async () => b });
const refuse = (status, detail) => ({ ok: false, status, statusText: detail, json: async () => ({ detail }) });
const item = (n, over = {}) => ({ key: `sales.customers.c${n} › Term::${n}`, path: `sales.customers.c${n}`, term: `Term ${n}`, glossary: 'Sales words',
  reasons: ['same name as the term'], already: false, verdict: null, egeria: '', ...over });

async function setUp({ kind = 'database', items = [], gone = [], words = '1 term suggested', state = 'found', signedIn = true, readFails = false, refuses = '', drops = false } = {}) {
  const { document, window } = makeDomEnvironment();
  const server = { calls: [], published: false };
  const review = () => {
    const to_review = items.filter((i) => !i.verdict && !i.already).length;
    return { words, state, gone, items: items.map((i) => ({ ...i, egeria: i.verdict ? (server.published ? 'Linked to the column in Egeria' : 'Goes with the next Publish') : i.egeria })),
      to_review, confirmed: items.filter((i) => i.verdict).length, rejected: 0, already: items.filter((i) => i.already).length, stays: 'A verdict is recorded here.' };
  };
  globalThis.fetch = async (url, o = {}) => {
    const m = (o.method || 'GET').toUpperCase(); const body = o.body ? JSON.parse(o.body) : null;
    server.calls.push({ m, u: String(url), body });
    if (m === 'GET') return readFails ? refuse(500, 'registry down') : ok(review());
    if (refuses) return refuse(422, refuses);
    const it = items.find((i) => i.key === body.key);
    if (!drops) it.verdict = { verdict: body.verdict, by: 'pat', at: '2026-12-23T10:00:00' };
    return ok({ item: it });
  };
  globalThis.location = window.location; globalThis.history = window.history;
  (await import('/static/re-api.js')).clearCache();
  const app = await import('/static/next/app.js');
  Object.assign(app.state, { selectedSlug: 'shop', me: signedIn ? { user_id: 'pat' } : null });
  const slot = document.createElement('div');
  document.body.appendChild(slot);
  const counts = [];
  const { renderGlossaryReview } = await import('/static/next/stages/glossary-review.js');
  await renderGlossaryReview(slot, kind, 'shop', { onCount: (n) => counts.push(n) });
  return { slot, server, counts, document, window };
}
const verdicts = (slot) => [...slot.querySelectorAll('[data-glossary-verdict]')];

test('a suggestion shows its column, term, glossary and reasons, with one Confirm and one Reject', async () => {
  const { slot, counts, server } = await setUp({ items: [item(1), item(2, { already: true, egeria: 'Already linked in Egeria' })], words: '2 terms suggested' });
  assert.match(text(slot), /^2 terms suggested 0 confirmed · 0 rejected · 1 to review · 1 already linked in Egeria/);
  assert.match(text(slot.querySelector('[data-glossary-item]')), /^sales\.customers\.c1 means Term 1 · Sales words ?Confirm ?Reject.*same name as the term$/);
  assert.deepEqual(verdicts(slot).map((b) => [b.dataset.glossaryKey, b.dataset.glossaryVerdict]),
    [[item(1).key, 'confirm'], [item(1).key, 'reject']], 'nothing to decide for a column Egeria already links');
  assert.doesNotMatch(text(slot), /all/i);
  assert.deepEqual(counts, [1]);
  assert.equal(server.calls[0].u.endsWith('/api/databases/shop/glossary-review'), true);
});

for (const words of ['Not run yet', "Couldn't check: down", 'No term matches these columns', 'Egeria has no glossary terms to compare with']) {
  test(`with nothing to list it says the server's words: ${words}`, async () => {
    const { slot, counts } = await setUp({ words });
    assert.equal(text(slot), words);
    assert.deepEqual(counts, [0]);
  });
}

test('a verdict is sent once, drawn from the re-read, and a Publish re-reads', async () => {
  const { slot, server, counts, document, window } = await setUp({ kind: 'filesystem', items: [item(1)] });
  verdicts(slot)[0].click(); verdicts(slot)[0].click();
  await tick();
  const puts = server.calls.filter((c) => c.m === 'PUT');
  assert.deepEqual(puts.map((c) => c.body), [{ kind: 'fs_glossary_term', key: item(1).key, verdict: 'confirm' }]);
  assert.ok(puts[0].u.endsWith('/api/filesystems/shop/glossary-review/verdict'));
  assert.equal(verdicts(slot)[0].getAttribute('aria-pressed'), 'true');
  assert.match(text(slot), /confirmed by pat 2026-12-23 ?Goes with the next Publish/);
  assert.deepEqual(counts, [1, 0]);
  server.published = true;
  document.dispatchEvent(new window.CustomEvent('re:published', { detail: { slug: 'shop' } }));
  await tick();
  assert.match(text(slot), /Linked to the column in Egeria/);
  assert.equal(server.calls.some((c) => c.m === 'POST'), false, 'the page\'s one Publish writes to Egeria');
});

test('a verdict the server drops is not shown as given, and a refused one says why', async () => {
  const a = await setUp({ items: [item(1)], drops: true });
  verdicts(a.slot)[0].click(); await tick();
  assert.equal(verdicts(a.slot)[0].getAttribute('aria-pressed'), 'false');
  const b = await setUp({ items: [item(1)], refuses: 'not suggested now' });
  verdicts(b.slot)[1].click(); await tick();
  assert.match(text(b.slot.querySelector('[data-glossary-feedback]')), /^not saved · .*not suggested now/);
});

test('signed out the buttons are off; a review that cannot be read says so', async () => {
  const { slot } = await setUp({ items: [item(1)], signedIn: false });
  assert.ok(verdicts(slot).length === 2 && verdicts(slot).every((b) => b.disabled));
  const bad = await setUp({ readFails: true });
  assert.match(text(bad.slot), /^The suggested glossary terms could not be read: .*registry down/);
  assert.deepEqual(bad.counts, [null]);
});

test('a long list is drawn 20 at a time, and a decided term that is no longer suggested stays in view', async () => {
  const { slot } = await setUp({ items: Array.from({ length: 23 }, (_, n) => item(n)),
    gone: [item(99, { words: 'no longer suggested', verdict: { verdict: 'confirm', by: 'pat', at: '2026-12-20T10:00:00' } })] });
  assert.equal(slot.querySelectorAll('[data-glossary-item]').length, 20);
  assert.match(text(slot), /1 no longer suggested ?sales\.customers\.c99 · Term 99 · no longer suggested · confirmed by pat 2026-12-20/);
  slot.querySelector('[data-glossary-more]').click();
  assert.equal(slot.querySelectorAll('[data-glossary-item]').length, 23);
});

test('the way there and the way on: not run yet links to where it is run, and a verdict says it is saved and where Publish is', async () => {
  const none = await setUp({ words: 'Not run yet', state: 'not_run' });
  assert.match(text(none.slot), /Not run yet ?run Glossary Term Suggestions on Analysis ›$/);
  assert.equal(none.slot.querySelector('[data-then-publish]'), null);
  const { slot } = await setUp({ items: [item(1)] });
  assert.equal(slot.querySelector('[data-then-publish]'), null, 'nothing to send yet');
  assert.equal(slot.querySelector('[data-goto-run]'), null);
  verdicts(slot)[0].click(); await tick();
  assert.equal(text(slot.querySelector('[data-then-publish]')), 'Your choices are saved. To send what you confirmed to Egeria, go to Publish on Contents ›');
  const fs = await setUp({ kind: 'filesystem', items: [item(1, { verdict: { verdict: 'confirm', by: 'pat', at: '2026-12-23T10:00:00' } })] });
  assert.match(text(fs.slot.querySelector('[data-then-publish]')), /go to Publish on Describe ›$/);
});
