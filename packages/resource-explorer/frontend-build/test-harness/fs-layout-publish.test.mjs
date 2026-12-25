/** Behavior: RE layout L4, "Publish to Egeria" in the Layout profiles section (GET/POST /layout-publish, POST /layout-withdraw).
 *
 *  Real fs-survey.js, fs-layout-profiles.js and re-api.js against a jsdom DOM; only fetch is stubbed. Every name here is
 *  SYNTHETIC.
 *
 *  - before any press: per chosen profile, its state, what will be written (and in which zones), and what Egeria will
 *    not check; the press is labelled as writing to Egeria. Loading the card writes nothing;
 *  - a profile that cannot be published says why and has no press;
 *  - the press sends the mode chosen on its own row, and the card re-reads; a press that stopped part way says which
 *    parts exist, never "published";
 *  - a file system Egeria cannot check says so in #1219's words, with no press;
 *  - withdraw is offered only for what is published.
 */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { makeDomEnvironment, ensureLoaderRegistered } from './dom-harness.mjs';

const tick = (ms = 40) => new Promise((r) => setTimeout(r, ms));
const text = (el) => el.textContent.replace(/\s+/g, ' ').trim();

const REACH = { state: 'egeria', sentence: 'Egeria can read this path · checked 2026-12-10', surveyor: 'Egeria', decided: true };
const PROFILES = ['alpha-sweep', 'beta-dataset'].map((id) => ({ id, version: '1.0', status: 'stable', applies_to: 'any',
  declares_conformance: true, words: `A synthetic ${id} layout.`, source: 'shipped', ok: true }));
const DATA = { slug: 'lab', chosen: ['alpha-sweep', 'beta-dataset'], available: PROFILES, changed_at: '' };
const VIEW = { state: 'none', reach: REACH, leads: REACH.surveyor, surveyor: '', extensions: { rows: { kept: true, files: 40 }, led_by: 'egeria' },
  file_profiles: null, price: { priced: false, words: 'not priced' }, derived: { steps: [] } };
const WILL = { layout: 'TrellisRE::DirectorySchemaType::alpha-sweep::1.0::abcd1234', segments: 27, layout_zones: [],
  rules: { advisory: 'r-a', enforced: 'r-e' }, rule_zones: ['team-zone'] };
const ALPHA = { profile_id: 'alpha-sweep', version: '1.0', state: 'not published', words: 'not published to Egeria',
  not_carried: ['PG-x: a misnamed form (synthetic)', 'RQ-y: a conditional requirement'], segments: 27, will_write: WILL };
const BETA = { profile_id: 'beta-dataset', version: '1.0', state: 'not publishable', kind: 'refused',
  words: "Egeria's layout grammar cannot say this profile's layout: a synthetic reason", not_carried: [], segments: 0 };
const PUB = (rows, extra = {}) => ({ slug: 'lab', blocked: '', folder_guid: 'g', folder_zones: ['team-zone'], modes: ['advisory', 'enforced'],
  default_mode: 'advisory', profiles: rows, ...extra });

let CALLS;
let STATE;
function backend() {
  CALLS = [];
  globalThis.fetch = async (url, options = {}) => {
    const u = String(url);
    const method = (options.method || 'GET').toUpperCase();
    CALLS.push({ u, method, body: options.body ? JSON.parse(options.body) : null });
    const ok = (b) => ({ ok: true, status: 200, json: async () => b });
    if (method === 'GET' && /\/folder-survey$/.test(u)) return ok(VIEW);
    if (method === 'GET' && /\/layout-profiles$/.test(u)) return ok(DATA);
    if (method === 'GET' && /\/layout-drift$/.test(u)) return ok({ state: 'no_runs', words: 'not compared', profiles: [] });
    if (method === 'GET' && /\/layout-publish$/.test(u)) return ok(STATE.read);
    if (method === 'POST' && /\/layout-publish$/.test(u)) return ok(STATE.press);
    if (method === 'POST' && /\/layout-withdraw$/.test(u)) return ok(STATE.withdraw);
    if (method === 'GET' && /\/api\/activity\/act-1$/.test(u)) return ok(STATE.activity);
    return ok({});
  };
}

async function setUp(read, { press = null, withdraw = null, activity = null } = {}) {
  STATE = { read, press, withdraw, activity };
  const { document, window } = makeDomEnvironment();
  backend();
  ensureLoaderRegistered();
  globalThis.location = window.location;
  globalThis.getComputedStyle = window.getComputedStyle.bind(window);
  globalThis.history = window.history;
  const api = await import('/static/re-api.js');
  api.clearCache();
  const app = await import('/static/next/app.js');
  app.state.me = { user_id: 'tester' };
  const fs = await import('/static/next/fs-survey.js');
  const host = document.createElement('div');
  document.body.appendChild(host);
  await fs.mountFolderSurvey(host, 'lab');
  await tick();
  host.querySelector('[data-fs-section="layout"]').open = true;
  return { host };
}
const row = (host, id) => host.querySelector(`[data-fs-publish-row="${id}"]`);
const writes = () => CALLS.filter((c) => c.method !== 'GET');

test('before any press: state, what will be written and its zones, and what Egeria will not check', async () => {
  const { host } = await setUp(PUB([ALPHA, BETA]));
  const block = host.querySelector('[data-fs-publish]');
  assert.match(text(block), /^Publish to Egeria\s*writes to Egeria: the profile's layout and a layout-standard rule/);
  const a = row(host, 'alpha-sweep');
  assert.equal(a.dataset.fsPublishState, 'not published');
  assert.match(text(a.querySelector('[data-fs-publish-will]')),
    /will write: the layout TrellisRE::DirectorySchemaType::alpha-sweep::1\.0::abcd1234 \(27 segments; zones: none, so every Egeria user can read it\) and a layout-standard rule for the chosen mode \(zones: team-zone\)/);
  const carried = a.querySelector('[data-fs-publish-not-carried]');
  assert.match(text(carried), /^Egeria will not check:/);
  assert.deepEqual([...carried.querySelectorAll('li')].map(text), ['PG-x: a misnamed form (synthetic)', 'RQ-y: a conditional requirement']);
  const btn = a.querySelector('[data-fs-act="layout-publish"]');
  assert.equal(text(btn), 'Publish to Egeria');
  assert.match(btn.title, /^Writes to Egeria/);
  assert.equal(a.querySelector('[data-fs-act="layout-withdraw"]'), null, 'nothing to withdraw yet');
  assert.deepEqual(writes(), [], 'loading the card writes nothing');
});

test('a layout that does not start here is warned about before the press, which stays on', async () => {
  const { host } = await setUp(PUB([{ ...ALPHA, warning: 'this layout starts somewhere else (synthetic)' }, BETA]));
  const warn = row(host, 'alpha-sweep').querySelector('[data-fs-publish-warning]');
  assert.equal(text(warn), 'this layout starts somewhere else (synthetic)');
  const btn = row(host, 'alpha-sweep').querySelector('[data-fs-act="layout-publish"]');
  assert.equal(btn.disabled, false);
  assert.ok(warn.compareDocumentPosition(btn) & 4, 'said before the press');
  assert.equal(row(host, 'beta-dataset').querySelector('[data-fs-publish-warning]'), null);
});

test('a profile that cannot be published says why and offers no press', async () => {
  const { host } = await setUp(PUB([ALPHA, BETA]));
  const b = row(host, 'beta-dataset');
  assert.equal(b.dataset.fsPublishState, 'not publishable');
  assert.match(text(b), /cannot say this profile's layout: a synthetic reason/);
  assert.equal(b.querySelector('button'), null);
});

test('the press sends the mode chosen on its row, then the card re-reads and shows it published', async () => {
  const published = { ...ALPHA, state: 'published', mode: 'enforced', words: 'published (enforced) by tester on 2026-12-10' };
  const { host } = await setUp(PUB([ALPHA]), { press: { state: 'published', words: 'Published alpha-sweep 1.0 (enforced)' } });
  row(host, 'alpha-sweep').querySelector('[data-fs-layout-mode]').value = 'enforced';
  STATE.read = PUB([published]);
  row(host, 'alpha-sweep').querySelector('[data-fs-act="layout-publish"]').click();
  await tick(120);
  const [sent] = writes();
  assert.match(sent.u, /\/api\/filesystems\/lab\/layout-publish$/);
  assert.deepEqual(sent.body, { profile_id: 'alpha-sweep', mode: 'enforced', queued: true }, 'the press is always asked to be queued');
  const a = row(host, 'alpha-sweep');
  assert.equal(a.dataset.fsPublishState, 'published');
  assert.match(text(a), /published \(enforced\) by tester/);
  assert.match(text(a), /Egeria checks the folder against it in its next folder survey: Compare with Egeria below offers to run that survey first/);
  assert.ok(a.querySelector('[data-fs-act="layout-withdraw"]'), 'withdraw is offered once published');
  assert.equal(a.querySelector('[data-fs-layout-mode]').value, 'enforced', 'the row shows the mode it is published in');
  assert.equal(host.querySelector('[data-fs-publish-error]'), null);
});

test('a press that stopped part way says which parts exist, never published', async () => {
  const words = 'Not published: the layout-standard rule could not be created (500). In Egeria now: the layout (created), its segments (27 created, 0 found of 27), the layout-standard rule (failed).';
  const { host } = await setUp(PUB([ALPHA]), { press: { state: 'partly published', words } });
  row(host, 'alpha-sweep').querySelector('[data-fs-act="layout-publish"]').click();
  await tick(120);
  assert.equal(text(host.querySelector('[data-fs-publish-error]')), words);
  assert.notEqual(row(host, 'alpha-sweep').dataset.fsPublishState, 'published');
});

test('a file system Egeria cannot check says so in its own words, with no press', async () => {
  const blocked = 'Egeria has no asset for this folder yet, so its Folder Survey has nothing to act on. Attach the root folder to Egeria first, then Survey.';
  const { host } = await setUp(PUB([ALPHA], { blocked, folder_guid: '' }));
  const block = host.querySelector('[data-fs-publish]');
  assert.ok(block.hasAttribute('data-fs-publish-blocked'));
  assert.match(text(block), /Attach the root folder to Egeria first, then Survey\./);
  assert.equal(block.querySelector('[data-fs-act="layout-publish"]'), null);
});

test('a layout already in Egeria can be withdrawn after Egeria loses the folder, and nothing can be published', async () => {
  const there = { ...ALPHA, state: 'published', mode: 'advisory', words: 'published (advisory) by erin', will_write: undefined };
  const { host } = await setUp(PUB([there, BETA], { blocked: 'neither side can read it' }), { withdraw: { state: 'withdrawn', words: 'Withdrawn' } });
  const block = host.querySelector('[data-fs-publish]');
  assert.match(text(block), /neither side can read it/);
  assert.equal(block.querySelector('[data-fs-act="layout-publish"]'), null);
  assert.equal(block.querySelector('[data-fs-layout-mode]'), null);
  assert.equal(row(host, 'beta-dataset'), null, 'a row with nothing to withdraw adds nothing here');
  assert.doesNotMatch(text(block), /next folder survey/);
  row(host, 'alpha-sweep').querySelector('[data-fs-act="layout-withdraw"]').click();
  await tick();
  assert.match(writes()[0].u, /\/layout-withdraw$/);
});

test('two layout-standard rules after an unfinished mode change are said, with the press to finish it', async () => {
  const two = { ...ALPHA, state: 'two layout-standard rules', words: 'two layout-standard rules: the mode change did not finish. Publish again to finish it', rules: ['r-a', 'r-e'] };
  const { host } = await setUp(PUB([two]));
  const a = row(host, 'alpha-sweep');
  assert.match(text(a), /two layout-standard rules: the mode change did not finish/);
  assert.ok(a.querySelector('[data-fs-act="layout-publish"]') && a.querySelector('[data-fs-act="layout-withdraw"]'));
});

test('a publish state that cannot be read is said, and the rest of the section stands', async () => {
  const { host } = await setUp(null);
  STATE.read = null;
  // The stub answers null: re-mount with a failing read.
  globalThis.fetch = ((orig) => async (url, options = {}) => {
    if (/\/layout-publish$/.test(String(url)) && (options.method || 'GET') === 'GET') {
      return { ok: false, status: 502, statusText: 'Bad Gateway', json: async () => ({ detail: 'synthetic: Egeria down' }), text: async () => 'synthetic: Egeria down' };
    }
    return orig(url, options);
  })(globalThis.fetch);
  const fs = await import('/static/next/fs-survey.js');
  const host2 = host.ownerDocument.createElement('div');
  host.ownerDocument.body.appendChild(host2);
  await fs.mountFolderSurvey(host2, 'lab');
  await tick();
  assert.match(text(host2.querySelector('[data-fs-publish-read-failed]')), /what is published could not be read: .*synthetic: Egeria down/);
  assert.ok(host2.querySelector('[data-fs-layout-profile-row="alpha-sweep"]'), 'the profiles list still draws');
});

test('a queued publish is followed on its activity row, and a run that stopped part way says so', async () => {
  const words = 'Not published: the layout was created in zone(s) a-default, not none as asked. In Egeria now: the layout (created).';
  const { host } = await setUp(PUB([ALPHA]), {
    press: { status: 'started', slug: 'lab', press: 'layout-publish', activity_id: 'act-1', run_id: 'r-1' },
    activity: { id: 'act-1', status: 'error', summary: `Publish layout to Egeria (alpha-sweep, advisory) · by tester · ${words}`,
      detail: JSON.stringify({ press: 'Publish layout to Egeria (alpha-sweep, advisory)', press_id: 'layout-publish', stage: 'finished', error: words }) } });
  row(host, 'alpha-sweep').querySelector('[data-fs-act="layout-publish"]').click();
  await tick(200);
  assert.ok(CALLS.some((c) => c.method === 'GET' && /\/api\/activity\/act-1$/.test(c.u)), 'the run is followed');
  assert.match(text(host.querySelector('[data-fs-publish-error]')), /created in zone\(s\) a-default, not none as asked/);
});
