/** Importing open data into a work list that already exists: the picker offers a new list first, then the lists that hold open data;
 *  the press sends the chosen one; a list just made is offered for the next import. Real modules, a fake fetch. */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { ensureLoaderRegistered, makeDomEnvironment } from './dom-harness.mjs';

ensureLoaderRegistered();
const { document, window } = makeDomEnvironment();
const settle = () => new Promise((r) => { setTimeout(r, 20); });
const LISTS = [
  { slug: 'cancer', display_name: 'Cancer <data>', entity_type: 'open_data', kinds: { open_data: 2 }, member_count: 2, hidden: false },
  { slug: 'both', display_name: 'Both', entity_type: 'mixed', kinds: { repo: 1, open_data: 1 }, member_count: 2, hidden: false },
  { slug: 'empty', display_name: 'Empty', entity_type: 'open_data', kinds: {}, member_count: 0, hidden: false },
  { slug: 'repos', display_name: 'Repos', entity_type: 'repo', kinds: { repo: 3 }, member_count: 3, hidden: false },
  { slug: 'away', display_name: 'Away', entity_type: 'open_data', kinds: { open_data: 1 }, member_count: 1, hidden: true },
];
const row = { portal_slug: 'p', portal_name: 'P', dataset_id: 'd1', title: 'T', publisher: 'x', licence_id: 'cc0', licence: {}, modified: '2026-01-01',
  formats: ['CSV'], size: 1, identifier: 'p:d1', doi: 'not_reported' };
const answer = (body, ok = true) => ({ ok, status: ok ? 200 : 500, headers: { get: () => 'application/json' }, json: async () => body, text: async () => JSON.stringify(body) });

async function draw({ lists = LISTS, listsOk = true } = {}) {
  const sent = [];
  globalThis.fetch = async (url, init = {}) => {
    if (String(url).includes('/api/work-lists/')) return answer(listsOk ? lists : { detail: 'down' }, listsOk);
    if (String(url).endsWith('/import')) {
      sent.push(JSON.parse(init.body));
      return answer({ imported: 0, already_in_catalog: 1, added_to_list: 1, refused: 0, work_list: 'cancer',
        rows: [{ outcome: 'already_in_catalog', title: 'T', identifier: 'p:d1', portals: ['p'], words: 'held', work_list_words: 'added to this work list' }] });
    }
    return answer({});
  };
  const od = await import('/static/next/admin/open_data.js');
  const host = document.createElement('div');
  const out = document.createElement('div');
  od.drawCandidates(host, out, 'p', { rows: [row], total: 1, calls_made: 1, licence_dropped: 0 }, 'cancer', '', '');
  await settle();
  return { out, sent, od, pick: out.querySelector('[data-od-list-pick]') };
}

test('the picker defaults to a new list, and offers only visible lists that hold (or were made for) open data', async () => {
  const { out, pick } = await draw();
  assert.equal(pick.value, '');
  assert.deepEqual([...pick.options].map((o) => o.value), ['', 'cancer', 'both', 'empty']);
  assert.equal(pick.options[1].textContent, 'Cancer <data> (2)');
  assert.equal(out.querySelector('[data-od-new-list]').style.display, '');
});

test('choosing a list hides the name, and the press sends that list', async () => {
  const { out, pick, sent } = await draw();
  pick.value = 'cancer';
  pick.dispatchEvent(new window.Event('change'));
  assert.equal(out.querySelector('[data-od-new-list]').style.display, 'none');
  out.querySelector('[data-od-pick]').checked = true;
  out.querySelector('[data-od-import]').dispatchEvent(new window.Event('submit', { cancelable: true }));
  await settle();
  assert.equal(sent.length, 1);
  assert.equal(sent[0].work_list_slug, 'cancer');
  assert.match(out.querySelector('[data-od-import-result]').textContent, /1 already in the catalog \(1 added to the list\)/);
  assert.match(out.querySelector('[data-od-result]').textContent, /added to this work list/);
  assert.equal(pick.value, 'cancer');                    // kept for the next import
});

test('a new list is sent by name, with no slug', async () => {
  const { out, sent } = await draw();
  out.querySelector('[data-od-pick]').checked = true;
  out.querySelector('[data-od-import]').dispatchEvent(new window.Event('submit', { cancelable: true }));
  await settle();
  assert.equal(sent[0].work_list_slug, '');
  assert.equal(sent[0].work_list_name, 'cancer');
});

test('lists that cannot be read leave a new list, and the picker says so', async () => {
  const { pick } = await draw({ listsOk: false });
  assert.equal(pick.options.length, 1);
  assert.match(pick.options[0].textContent, /could not be read/);
});
