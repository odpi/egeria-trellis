/** Behavior: "Folders inside folders" in the Layout profiles section (GET /folder-links, GET /folder-links/plan,
 *  POST /folder-links). Real fs-survey.js, fs-layout-profiles.js and re-api.js against jsdom; only fetch is stubbed. Every
 *  name is SYNTHETIC.
 *
 *  - linked, not linked and "couldn't be read" each have their own words; the press is offered only when not linked;
 *  - "Link the folders" shows what would be added and writes nothing; only "Add these to Egeria" writes, that list only;
 *  - a press that stopped, or a refusal, is said and stays after the re-read;
 *  - the card never waits for the links, and a late answer never lands on a card drawn over it;
 *  - the outer folder's card links the inner one, and lists what Egeria's newest survey checked.
 */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { makeDomEnvironment, ensureLoaderRegistered } from './dom-harness.mjs';

const tick = (ms = 40) => new Promise((r) => setTimeout(r, ms));
const text = (el) => el.textContent.replace(/\s+/g, ' ').trim();
const REACH = { state: 'egeria', sentence: 'Egeria can read this path', surveyor: 'Egeria', decided: true };
const VIEW = { state: 'none', reach: REACH, leads: 'Egeria', surveyor: '', extensions: { rows: { kept: true, files: 4 }, led_by: 'egeria' },
  file_profiles: null, price: { priced: false, words: 'not priced' }, derived: { steps: [] } };
const DATA = { slug: 'lab', chosen: ['alpha'], changed_at: '', available: [{ id: 'alpha', version: '1.0', status: 'stable',
  applies_to: 'any', declares_conformance: true, words: 'Synthetic.', source: 'shipped', ok: true }] };
const links = (over) => ({ slug: 'lab', checked_kind: true, blocked: '', inside: null, nested: [], survey: null, ...over });
const NOT = { state: 'not linked', words: 'Inside Store by its path, but Egeria shows no link.', slug: 'store', name: 'Store', link_slug: 'lab' };
const STEPS = [{ kind: 'entry', path: '/s/runs', parent: '' }, { kind: 'link', path: '/s/runs', parent: '/s' }, { kind: 'link', path: '/s/runs/a', parent: '/s/runs' }];
const PLAN = { slug: 'lab', inner: 'Case A', outer: 'Store', zones: ['z1'], note: 'A hidden entry would not appear here.', steps: STEPS, refused: '' };

let CALLS;
let STATE;
const waitFor = (ms) => new Promise((r) => setTimeout(r, ms));
async function setUp(state, { me = 'tester' } = {}) {
  STATE = { plan: PLAN, ...state };
  CALLS = [];
  const { document, window } = makeDomEnvironment();
  globalThis.fetch = async (url, options = {}) => {
    const u = String(url);
    const method = (options.method || 'GET').toUpperCase();
    CALLS.push({ u, method, body: options.body ? JSON.parse(options.body) : null });
    const ok = (b) => ({ ok: true, status: 200, json: async () => b });
    const bad = (status, detail) => ({ ok: false, status, statusText: 'x', json: async () => ({ detail }), text: async () => JSON.stringify({ detail }) });
    if (/\/folder-survey$/.test(u)) return ok(VIEW);
    if (/\/layout-profiles$/.test(u)) return ok(DATA);
    if (/\/layout-publish$/.test(u)) return ok({ slug: 'lab', blocked: '', profiles: [] });
    if (/\/layout-compare$/.test(u)) return ok({ slug: 'lab', profiles: [] });
    if (/\/folder-links\/plan$/.test(u)) {
      await waitFor(STATE.planTakes || 0);
      return STATE.planRefused ? bad(409, STATE.planRefused) : ok(STATE.plan);
    }
    if (/\/folder-links$/.test(u)) {
      if (method === 'POST') { STATE.read = STATE.after || STATE.read; return ok(STATE.press); }
      const { read, readTakes } = STATE;
      await waitFor(readTakes || 0);
      return STATE.readFails ? bad(502, 'Egeria is down') : ok(read);
    }
    return ok({});
  };
  ensureLoaderRegistered();
  globalThis.location = window.location;
  globalThis.getComputedStyle = window.getComputedStyle.bind(window);
  globalThis.history = window.history;
  (await import('/static/re-api.js')).clearCache();
  (await import('/static/next/app.js')).state.me = me ? { user_id: me } : null;
  const host = document.createElement('div');
  document.body.appendChild(host);
  await (await import('/static/next/fs-survey.js')).mountFolderSurvey(host, 'lab');
  await tick();
  return host;
}
const block = (host) => host.querySelector('[data-fs-links]');
const act = async (host, name) => { block(host).querySelector(`[data-fs-act="${name}"]`).click(); await tick(); };
const writes = () => CALLS.filter((c) => c.method !== 'GET');

test('linked says so and offers nothing; a folder on its own has no block', async () => {
  let host = await setUp({ read: links({ inside: { state: 'linked', words: 'Inside Store. A survey of Store also checks this folder.', slug: 'store', name: 'Store', link_slug: '' } }) });
  assert.match(text(block(host)), /A survey of Store also checks this folder/);
  assert.equal(block(host).querySelector('button'), null);
  host = await setUp({ read: links({}) });
  assert.equal(block(host), null);
  host = await setUp({ read: links({ checked_kind: false }) });
  assert.match(text(block(host)), /not checked for this kind of store/);
});

test('the list comes first and writes nothing; cancel drops it; agreeing sends exactly that list', async () => {
  const host = await setUp({ read: links({ inside: NOT }), after: links({ inside: { ...NOT, state: 'linked', words: 'Inside Store.', link_slug: '' } }),
    press: { state: 'done', words: 'Linked. Added: three things.', added: STEPS } });
  await act(host, 'links-plan');
  const plan = block(host).querySelector('[data-fs-link-plan]');
  assert.deepEqual([...plan.querySelectorAll('li')].map(text), ['an entry for the folder /s/runs (zones: z1)', 'a link from /s to /s/runs', 'a link from /s/runs to /s/runs/a']);
  assert.match(text(plan), /A hidden entry would not appear here/);
  assert.deepEqual(writes(), []);
  await act(host, 'links-cancel');
  assert.equal(block(host).querySelector('[data-fs-link-plan]'), null);
  assert.deepEqual(writes(), []);
  await act(host, 'links-plan');
  await act(host, 'links-add');
  const [sent] = writes();
  assert.match(sent.u, /\/api\/filesystems\/lab\/folder-links$/);
  assert.deepEqual(sent.body, { steps: STEPS });
  assert.equal(block(host).querySelector('[data-fs-link-state]').dataset.fsLinkState, 'linked');
  assert.match(text(block(host)), /Linked\. Added: three things/);
});

test('a press that stopped and a refused list are said and stay', async () => {
  let host = await setUp({ read: links({ inside: NOT }), press: { state: 'stopped', words: 'Stopped. Added before that: an entry.', added: [] } });
  await act(host, 'links-plan');
  await act(host, 'links-add');
  assert.match(text(block(host).querySelector('[data-fs-links-error]')), /Added before that: an entry/);
  host = await setUp({ read: links({ inside: NOT }), planRefused: 'Egeria already has this folder inside another.' });
  await act(host, 'links-plan');
  assert.match(text(block(host).querySelector('[data-fs-links-error]')), /already has this folder inside another/);
  assert.deepEqual(writes(), []);
});

test('a failed read is said as that, never as not linked, and offers no press', async () => {
  const host = await setUp({ readFails: true });
  assert.match(text(block(host)), /The links couldn't be read: .*Egeria is down/);
  assert.equal(block(host).querySelector('button'), null);
});

test("the outer folder's card links the inner one and lists what the survey checked", async () => {
  const host = await setUp({ read: links({ nested: [{ ...NOT, slug: 'case-a', name: 'Case A', link_slug: 'case-a' }],
    survey: { at: '2026-12-16T10:00:00', hidden: 1, folders: [{ slug: 'case-a', name: 'Case A', checked: false, words: 'not checked' }] } }) });
  assert.match(text(block(host)), /Case A: Inside Store by its path/);
  assert.match(text(block(host).querySelector('[data-fs-links-survey]')), /on 2026-12-16: Case A: not checked ?1 more inside it can't be shown to you/);
  await act(host, 'links-plan');
  assert.ok(CALLS.some((c) => /\/api\/filesystems\/case-a\/folder-links\/plan$/.test(c.u)));
});

test('signed out: the state is shown, the press is off', async () => {
  const host = await setUp({ read: links({ inside: NOT }) }, { me: '' });
  assert.equal(block(host).querySelector('[data-fs-act="links-plan"]').disabled, true);
  assert.match(text(block(host)), /sign in to link the folders/);
});

test('the card is drawn before the links answer, and they fill their own place', async () => {
  const host = await setUp({ read: links({ inside: NOT }), readTakes: 200 });
  assert.ok(host.querySelector('[data-fs-layout-section]'), 'the card does not wait');
  assert.equal(block(host), null);
  const section = host.querySelector('[data-fs-layout-section]');
  await tick(250);
  assert.match(text(block(host)), /Inside Store by its path/);
  assert.equal(host.querySelector('[data-fs-layout-section]'), section, 'the rest of the card is not drawn again');
});

test('a late answer does not land on a card mounted after it', async () => {
  const host = await setUp({ read: links({ inside: NOT }), readTakes: 200 });
  STATE.read = links({});
  STATE.readTakes = 0;
  await (await import('/static/next/fs-survey.js')).mountFolderSurvey(host, 'other');
  await tick(250);
  assert.equal(block(host), null);
});

test('asking for the list says it is being read, and neither it nor cancel reads the card again', async () => {
  const host = await setUp({ read: links({ inside: NOT }), planTakes: 120 });
  const before = CALLS.length;
  await act(host, 'links-plan');
  assert.match(text(block(host)), /Reading what would be added/);
  await tick(120);
  assert.ok(block(host).querySelector('[data-fs-link-plan]'));
  await act(host, 'links-cancel');
  assert.equal(CALLS.length, before + 1, 'only the list was read');
});

test('an entry already in Egeria is named in the list and sent back with it', async () => {
  const steps = [{ kind: 'found', path: '/s/runs', parent: '', guid: 'g1', name: 'FileFolder::store:/s/runs' }, STEPS[2]];
  const host = await setUp({ read: links({ inside: NOT }), plan: { ...PLAN, steps }, press: { state: 'done', words: 'Linked.', added: [] } });
  await act(host, 'links-plan');
  assert.deepEqual([...block(host).querySelectorAll('[data-fs-link-found]')].map(text), ['Already in Egeria, and will be used: /s/runs (FileFolder::store:/s/runs)']);
  assert.deepEqual([...block(host).querySelectorAll('[data-fs-link-plan] li')].map(text), ['a link from /s/runs to /s/runs/a'], 'what is added is listed apart');
  await act(host, 'links-add');
  assert.deepEqual(writes()[0].body, { steps });
});
