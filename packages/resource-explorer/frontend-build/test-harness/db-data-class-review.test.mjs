/** Behaviour: DVA (UI choice B, the project owner 2026-12-01; writes "when send is pressed").
 *
 *  A database's data-class matches as their own section ("Data-class matches on columns") just before the Curate
 *  Structure tab's glossary section, Confirm | Reject per match, and one "Send confirmed data classes". Not under the
 *  glossary's sentence, which is about glossary terms (the Architect's F1). Real curate-bands.js and re-api.js against a jsdom DOM; only fetch is stubbed, by
 *  a stateful server so every state drawn is a re-read of what the "server" holds (the Architect: never from the click).
 *
 *  - no match proposed and no verdict held: the Structure tab is byte-identical to before (no new characters);
 *  - the counts line counts every row once: confirmed, rejected or to review (the Architect's F2);
 *  - a verdict PUTs {kind, key, verdict}, then re-reads the review; the row shows the server's words. A server that
 *    drops the write leaves the row unpressed (known-negative);
 *  - a verdict never calls Send; Send is the only POST, offered only while the server says there is something to send;
 *  - a reject after a sent confirm reads "will be deprecated on Send" (the server's words), and after Send the row
 *    reads the server's new state;
 *  - signed out, the verdict buttons are disabled and there is no Send;
 *  - a review that cannot be read says so.
 */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { makeDomEnvironment, ensureLoaderRegistered } from './dom-harness.mjs';

ensureLoaderRegistered();
const tick = (ms = 30) => new Promise((r) => setTimeout(r, ms));
const text = (el) => el.textContent.replace(/\s+/g, ' ').trim();
const ok = (b) => ({ ok: true, status: 200, json: async () => b });
const err = (status, detail) => ({ ok: false, status, statusText: detail, json: async () => ({ detail }) });

const EMAIL = 'sales.customers.email › DataClass::Email';
const PHONE = 'sales.customers.phone › DataClass::Phone';
const STAYS = 'Confirming or rejecting records your verdict in Resource Explorer; data classes go to Egeria only when you press Send.';

function item(key, over = {}) {
  const [path, cls] = key.split(' › ');
  return { key, path, data_class: cls.replace('DataClass::', ''), data_class_qn: cls, data_class_guid: `g-${path}`,
    confidence: 97, evidence: 'value_pattern', privacy_relevant: false, listed: true, verdict: null, egeria: '', ...over };
}

/** The server: the review it holds, the verdicts it was sent, what Send does to it. */
function makeServer({ items = [], gone = [], dropWrites = false, readFails = false } = {}) {
  const s = { calls: [], items, gone, sent: {}, dropWrites, readFails };
  const review = () => {
    const its = s.items.map((it) => {
      const v = it.verdict && it.verdict.verdict;
      const held = s.sent[it.key];
      const egeria = v === 'confirm' ? (held === 'validated' ? 'assigned in Egeria (validated)' : 'will be assigned on Send')
        : v === 'reject' ? (held === 'validated' ? 'will be deprecated on Send' : held === 'deprecated' ? 'deprecated in Egeria' : '') : '';
      return { ...it, egeria };
    });
    const confirmed = its.filter((i) => i.verdict && i.verdict.verdict === 'confirm').length;
    const rejected = its.filter((i) => i.verdict && i.verdict.verdict === 'reject').length;
    const toSend = its.filter((i) => /on Send$/.test(i.egeria)).length;
    return { run: '2026-11-30T10:00:00', items: its, gone: s.gone, proposed: its.length, confirmed, rejected,
      to_review: its.length - confirmed - rejected, to_send: toSend, stays: STAYS };
  };
  globalThis.fetch = async (url, opts = {}) => {
    const u = String(url); const method = (opts.method || 'GET').toUpperCase();
    const body = opts.body ? JSON.parse(opts.body) : undefined;
    s.calls.push({ method, url: u, body });
    if (method === 'GET' && u.endsWith('/api/databases/shop/review')) return s.readFails ? err(500, 'registry down') : ok(review());
    if (method === 'PUT' && u.endsWith('/api/databases/shop/review/verdict')) {
      const it = s.items.find((i) => i.key === body.key);
      if (!it) return err(422, 'not proposed now');
      if (!s.dropWrites) it.verdict = { verdict: body.verdict, by: 'dan', at: '2026-12-01T10:00:00', run: '' };
      return ok({ kind: 'db_data_class', item: it });
    }
    if (method === 'POST' && u.endsWith('/api/databases/shop/review/send-data-classes')) {
      let made = 0; let gone = 0;
      for (const it of s.items) {
        const v = it.verdict && it.verdict.verdict;
        if (v === 'confirm' && s.sent[it.key] !== 'validated') { s.sent[it.key] = 'validated'; made += 1; }
        if (v === 'reject' && s.sent[it.key] === 'validated') { s.sent[it.key] = 'deprecated'; gone += 1; }
      }
      const words = [made ? `${made} assigned` : '', gone ? `${gone} deprecated` : ''].filter(Boolean).join(' · ') || 'nothing new to send';
      return ok({ words, created: made, deprecated: gone });
    }
    return ok([]);
  };
  return s;
}

async function setUp(serverOpts, me = { user_id: 'dan' }) {
  const { document, window } = makeDomEnvironment();
  const server = makeServer(serverOpts);
  globalThis.location = window.location;
  globalThis.getComputedStyle = window.getComputedStyle.bind(window);
  globalThis.history = window.history;
  const api = await import('/static/re-api.js');
  api.clearCache();
  const app = await import('/static/next/app.js');
  Object.assign(app.state, { selectedSlug: 'shop', resourceType: 'db', me, groups: [], projects: [], filesystems: [],
    databases: [{ slug: 'shop', display_name: 'Shop' }] });
  const bands = await import('/static/next/stages/curate-bands.js');
  const host = document.createElement('div');
  document.body.appendChild(host);
  host.innerHTML = bands.databaseStructureHtml();
  const section = host.querySelector('[data-curate-work="glossary"]');
  return { document, host, section, bands, server };
}

/** The review section (drawn before the glossary section, so read from the tab), not the glossary section. */
const box = (glossary) => glossary.parentElement;
const row = (section, key) => [...box(section).querySelectorAll('[data-db-review-item]')].find((r) => r.dataset.dbReviewItem === key);
const q = (section, sel) => box(section).querySelector(sel);
const press = async (el) => { el.click(); await tick(60); };

test('no match proposed and no verdict held: the Structure tab is byte-identical', async () => {
  const { host, section, bands } = await setUp({});
  const before = host.innerHTML;
  await bands.renderDatabaseReview(section, 'shop');
  await tick();
  assert.equal(host.innerHTML, before);
  assert.equal(bands.databaseReviewHtml({ items: [], gone: [] }, { n: 20 }, true), '');
});

test('the list is its own titled section just before the glossary section, never under its sentence', async () => {
  const { host, section, bands, server } = await setUp({ items: [item(EMAIL, { privacy_relevant: true }), item(PHONE)] });
  const glossaryBefore = section.outerHTML;
  await bands.renderDatabaseReview(section, 'shop');
  await tick();
  const list = q(section, '[data-db-review]');
  assert.ok(list, 'drawn');
  assert.equal(list.nextElementSibling, section, 'immediately before the glossary section');
  assert.equal(list.getAttribute('data-curate-work'), 'data-classes');
  assert.equal(section.querySelector('[data-db-review]'), null, 'nothing inside the glossary section');
  assert.equal(section.outerHTML, glossaryBefore, 'the glossary section itself is unchanged');
  assert.equal(text(list.firstElementChild), 'Data-class matches on columns');
  assert.deepEqual([...host.querySelectorAll('[data-curate-work]')].map((e) => e.dataset.curateWork).slice(0, 3),
    ['data-classes', 'glossary', 'schema-match']);
  assert.equal(text(list.querySelector('[data-db-review-line]')), '2 proposed · 0 confirmed · 0 rejected · 2 to review');
  assert.equal(text(list.querySelector('[data-db-review-stays]')), STAYS);
  assert.equal(text(row(section, EMAIL).querySelector('span')), 'sales.customers.email matches Email · privacy-relevant');
  assert.deepEqual([...row(section, EMAIL).querySelectorAll('[data-db-review-verdict]')].map((b) => text(b)), ['Confirm', 'Reject']);
  assert.equal(q(section, '[data-db-send-classes]'), null, 'nothing to send yet');
  assert.deepEqual(server.calls.map((c) => c.method), ['GET']);
});

test('Confirm PUTs the verdict, re-reads, and draws the server\'s words; no Egeria-bound call is made', async () => {
  const { section, bands, server } = await setUp({ items: [item(EMAIL), item(PHONE)] });
  await bands.renderDatabaseReview(section, 'shop');
  await tick();
  await press(row(section, EMAIL).querySelector('[data-db-review-verdict="confirm"]'));
  const put = server.calls.find((c) => c.method === 'PUT');
  assert.deepEqual(put.body, { kind: 'db_data_class', key: EMAIL, verdict: 'confirm' });
  assert.equal(server.calls.at(-1).method, 'GET', 're-read after the verdict');
  assert.equal(server.calls.filter((c) => c.method === 'POST').length, 0, 'a verdict never sends');
  const r = row(section, EMAIL);
  assert.equal(r.querySelector('[data-db-review-verdict="confirm"]').getAttribute('aria-pressed'), 'true');
  assert.equal(text(r.querySelector('[data-db-review-verdict-words]')), 'confirmed by dan 2026-12-01');
  assert.equal(text(r.querySelector('[data-db-review-egeria]')), 'will be assigned on Send');
  assert.equal(text(q(section, '[data-db-review-line]')), '2 proposed · 1 confirmed · 0 rejected · 1 to review');
  assert.ok(q(section, '[data-db-send-classes]'), 'Send is offered now');
});

test('known-negative: a server that drops the verdict leaves the row unpressed', async () => {
  const { section, bands } = await setUp({ items: [item(EMAIL)], dropWrites: true });
  await bands.renderDatabaseReview(section, 'shop');
  await tick();
  await press(row(section, EMAIL).querySelector('[data-db-review-verdict="confirm"]'));
  const r = row(section, EMAIL);
  assert.equal(r.querySelector('[data-db-review-verdict="confirm"]').getAttribute('aria-pressed'), 'false');
  assert.equal(text(r.querySelector('[data-db-review-egeria]')), '');
  assert.equal(q(section, '[data-db-send-classes]'), null);
});

test('Send is the one POST; then a reject reads "will be deprecated on Send" until the next Send deprecates it', async () => {
  const { section, bands, server } = await setUp({ items: [item(EMAIL)] });
  await bands.renderDatabaseReview(section, 'shop');
  await tick();
  await press(row(section, EMAIL).querySelector('[data-db-review-verdict="confirm"]'));
  await press(q(section, '[data-db-send-classes]'));
  assert.equal(server.calls.filter((c) => c.method === 'POST').length, 1);
  assert.equal(text(q(section, '[data-db-send-feedback]')), '1 assigned');
  assert.equal(text(row(section, EMAIL).querySelector('[data-db-review-egeria]')), 'assigned in Egeria (validated)');
  assert.equal(q(section, '[data-db-send-classes]'), null, 'nothing left to send');

  await press(row(section, EMAIL).querySelector('[data-db-review-verdict="reject"]'));
  assert.equal(server.calls.filter((c) => c.method === 'POST').length, 1, 'the reject sent nothing');
  assert.equal(text(q(section, '[data-db-review-line]')), '1 proposed · 0 confirmed · 1 rejected · 0 to review');
  assert.equal(text(row(section, EMAIL).querySelector('[data-db-review-egeria]')), 'will be deprecated on Send');
  await press(q(section, '[data-db-send-classes]'));
  assert.equal(text(q(section, '[data-db-send-feedback]')), '1 deprecated');
  assert.equal(text(row(section, EMAIL).querySelector('[data-db-review-egeria]')), 'deprecated in Egeria');
});

test('signed out: the verdicts are disabled with the reason, and there is no Send', async () => {
  const { section, bands } = await setUp({ items: [item(EMAIL, { verdict: { verdict: 'confirm', by: 'erin', at: '2026-11-30T09:00:00' } })] }, null);
  await bands.renderDatabaseReview(section, 'shop');
  await tick();
  const b = row(section, EMAIL).querySelector('[data-db-review-verdict="reject"]');
  assert.equal(b.disabled, true);
  assert.match(b.getAttribute('title'), /^sign in to give a verdict/);
  assert.equal(q(section, '[data-db-send-classes]'), null);
  // the Reviewer's note 3 on #1237 (owner's word 2026-12-13): signed out, the disabled presses hide until hover or
  // focus like the signed-in ones; no disabled opacity overrides opacity-0
  for (const c of ['opacity-0', 'group-hover/dbrow:opacity-100', 'group-focus-within/dbrow:opacity-100', '[@media(hover:none)]:opacity-100']) {
    assert.ok(b.classList.contains(c), c);
  }
  assert.ok(![...b.classList].some((c) => c.startsWith('disabled:opacity')), 'no disabled:opacity class');
});

test('a verdict no longer proposed is listed with who gave it', async () => {
  const { section, bands } = await setUp({ items: [item(EMAIL)], gone: [{ key: PHONE, listed: false, words: 'no longer proposed',
    path: 'sales.customers.phone', data_class: 'DataClass::Phone', verdict: { verdict: 'confirm', by: 'erin', at: '2026-11-29T09:00:00' }, egeria: '' }] });
  await bands.renderDatabaseReview(section, 'shop');
  await tick();
  assert.equal(text(q(section, `[data-db-review-gone="${PHONE}"]`)),
    'sales.customers.phone · DataClass::Phone · no longer proposed · confirmed by erin 2026-11-29');
});

test('a review that cannot be read says so, in its own section', async () => {
  const { section, bands } = await setUp({ readFails: true });
  await bands.renderDatabaseReview(section, 'shop');
  await tick();
  const sec = q(section, '[data-db-review]');
  assert.equal(sec.nextElementSibling, section, 'in its own place, before the glossary section');
  assert.match(text(sec), /^Data-class matches on columns ?The data-class matches could not be read: /);
});
