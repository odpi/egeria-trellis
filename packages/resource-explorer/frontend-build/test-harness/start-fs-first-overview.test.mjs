/** Behavior: Start, a new file system's first overview (BRIEF-START-NEW-FILE-SYSTEM-FIRST-OVERVIEW; the project owner's
 *  word, 2026-12-10: one labelled combined press; Register lands on Start with the card in view).
 *
 *  Real start-view.js, fs-register.js, app.js and re-api.js against a jsdom DOM; only fetch is stubbed. The card, list
 *  row and Scouting plan below are the shapes the server's own code returns (start_summary.card / cards and
 *  folder_survey_view, run on a temp registry); the attach-root answers have the route's own keys. Names are SYNTHETIC.
 *
 *  - a file system with no root folder in Egeria, whose survey Egeria would lead, shows the combined press, and its
 *    hover says it writes to Egeria;
 *  - one press attaches the root folder, then runs the Scouting steps, in that order;
 *  - an attach not confirmed, or a reach check that says nobody can read the path, shows its own words, runs no
 *    survey, and offers the workbench's Survey card;
 *  - an attached file system's "Get a quick overview" runs the survey only (unchanged); a Lab one's hover says so;
 *  - Register from Start comes back to Start with the new card at the top, whatever the filters, and in view.
 */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { makeDomEnvironment, ensureLoaderRegistered } from './dom-harness.mjs';

const tick = (ms = 30) => new Promise((r) => setTimeout(r, ms));
const text = (el) => el.textContent.replace(/\s+/g, ' ').trim();
const SLUG = 'trial_new';
const COMBINED = 'Attach to Egeria, then get a quick overview';

// start_summary.cards()['cards'][0] for a newly registered file system.
const ROW = { kind: 'filesystem', slug: SLUG, name: 'Trial new', disposition: 'undecided', disposition_state: 'set', surveyed_at: null,
  imported_at: null, import_unread: false, source_modified_at: null, owner: null, owner_words: 'no owner recorded', last_looked_at: null,
  described: false, workbench: { type: 'filesystem', resource: SLUG } };
const notSurveyed = (label, one = '') => ({ label, label_one: one, value: null, state: 'not_surveyed', words: 'not surveyed yet' });
// start_summary.card(registry, 'filesystem', slug) for that file system, never checked, no root folder in Egeria.
const CARD = (button = {}) => ({ kind: 'filesystem', slug: SLUG,
  numbers: [notSurveyed('files'), notSurveyed('data files'), notSurveyed('kinds of data found', 'kind of data found')],
  status: [{ words: 'not surveyed yet', at: null }], status_words: 'not surveyed yet',
  needs_you: [{ count: null, words: 'no description yet', counts: true, link: { type: 'filesystem', resource: SLUG, stage: 'curate', tab: 'curate_describe', section: 'description' } }],
  button: { state: 'overview', words: COMBINED, in_flight: false, enabled: true, run: 'filesystem_scouting_survey', attach_first: true, ...button },
  in_flight: false, in_flight_words: '', last_activity_at: null, last_run_failed: '', published: false, disposition: 'undecided',
  taken_on: false, needs_attention: true, not_published: true, stale: { stale: false, fix: null, why: '', source_words: '' },
  could_not_read: [], surveyed_at: null, imported_at: null, import_unread: false, source_modified_at: null });
const PLAIN = { words: 'Get a quick overview', attach_first: undefined };
// folder_survey_view(...)['stage_surveys'], the Scouting stage.
const STAGES = { lead: '', threshold_minutes: 10.0, rule: 'The stage is a suggested order, not a gate: any survey can run at any stage.',
  stages: [{ stage: 'scouting', label: 'Scouting', default: true, ask: false, estimate: { seconds: null, words: 'not measured yet' },
    steps: [
      { id: 'check', n: 1, label: 'Check', kind: 'check', press: '', content: '', analysis_id: '', catalog_id: 'resource_reachability', cost_class: 'E', cost_words: 'Egeria',
        estimate: { measured: false, seconds: null, words: 'one folder check and one access check; opens no file · not measured yet' } },
      { id: 'walk', n: 2, label: 'Survey (names, sizes and times only)', kind: 'press', press: 'survey', content: '', analysis_id: '', catalog_id: 'filesystem_inventory', cost_class: '2', cost_words: 'metadata',
        estimate: { measured: false, seconds: null, words: 'not measured yet' } }] }] };
// POST /attach-root: _root_folder_view + created, qualified_name, type_name, reach (ForkState.as_dict) and reach_error.
const REACH = (over = {}) => ({ state: 'expected', sentence: 'expected reachable by Egeria · under /data · unverified · checked 2026-12-10',
  checked_at: '2026-12-10T10:00:00+00:00', checked_date: '2026-12-10', surveyor: "Egeria's Folder Survey", why: '', path: '/data/trial_new',
  container_path: '/data/trial_new', prefix: '/data', prefix_source: 'config', report_sentence: "surveyed by Egeria's Folder Survey",
  evidence_action_guid: '', path_changed: false, kept: false, decided: true, ...over });
const ATTACHED = (over = {}) => ({ state: 'attached', guid: 'guid-root-1', read_back_at: '2026-12-10T10:00:01+00:00', by: 'dan', why: '', reset_at: '',
  created: true, qualified_name: 'FileFolder::/data/trial_new', type_name: 'FileFolder', reach: REACH(), reach_error: '', ...over });

const chainRow = (status, detail) => ({ id: 'act-chain', status, summary: 'Scouting survey · by dan · done', detail: JSON.stringify({ stage: 'finished', press_id: 'stage-survey', ...detail }) });
// `held`: whether this server can keep the person's session, so that the attach runs in the queued run.
function backend({ card = CARD(), attach = ATTACHED(), list = { cards: [ROW] }, held = false, chain = chainRow('ok', { steps_run: 2, failed: [] }), stages = STAGES } = {}) {
  const calls = [];
  globalThis.fetch = async (url, options = {}) => {
    const u = String(url);
    const method = (options.method || 'GET').toUpperCase();
    const body = options.body ? JSON.parse(options.body) : null;
    calls.push({ method, url: u, body });
    const ok = (b) => ({ ok: true, status: 200, json: async () => b });
    if (method === 'GET' && /\/api\/start(\?|$)/.test(u)) return ok(typeof list === 'function' ? list() : list);
    if (method === 'GET' && /\/api\/start\/filesystem\//.test(u)) return ok(typeof card === 'function' ? card() : card);
    if (method === 'POST' && /\/attach-root$/.test(u)) return ok(attach);
    if (method === 'POST' && /\/reach$/.test(u)) return ok(REACH());
    if (method === 'GET' && /\/folder-survey$/.test(u)) return ok({ state: 'none', stage_surveys: stages });
    if (method === 'POST' && /\/folder-survey$/.test(u)) return ok({ status: 'started', activity_id: 'act-walk', run_id: 'r-walk' });
    if (method === 'GET' && /\/api\/activity\/act-walk/.test(u)) return ok({ id: 'act-walk', status: 'ok', summary: 'walked' });
    // T71-1: the Scouting steps are ONE server run; the card follows its row to its end.
    if (method === 'POST' && /\/stage-survey$/.test(u) && body.attach_first && !held) return ok({ status: 'not_queued' });
    if (method === 'POST' && /\/stage-survey$/.test(u)) return ok({ status: 'started', press: 'stage-survey', activity_id: 'act-chain', run_id: 'r-c' });
    if (method === 'GET' && /\/api\/activity\/act-chain/.test(u)) return ok(chain);
    return ok({});
  };
  return calls;
}

async function env() {
  delete globalThis.localStorage;
  const { document, window } = makeDomEnvironment();
  Object.defineProperty(globalThis, 'localStorage', { value: window.localStorage, configurable: true, writable: true });
  ensureLoaderRegistered();
  globalThis.location = window.location; globalThis.history = window.history; globalThis.getComputedStyle = window.getComputedStyle.bind(window);
  window.history.replaceState(null, '', '/next/');
  return { document, window };
}

async function mount(opts = {}) {
  const { document, window } = await env();
  const calls = backend(opts);
  const api = await import('/static/re-api.js');
  api.clearCache();
  const sv = await import('/static/next/start-view.js');
  const host = document.createElement('div');
  document.body.appendChild(host);
  const opened = [];
  const ctl = sv.mountStart(host, { onOpen: (l) => opened.push(l), onAdd: () => {}, flightMs: 0, listMs: 0,
    filters: opts.filters || { state: 'all' }, onFilters: () => {} });
  await ctl.ready;
  await tick(60);
  return { host, calls, opened, ctl, document, window };
}
const cardEl = (host) => host.querySelector(`[data-start-card="filesystem/${SLUG}"]`);
const btn = (host) => cardEl(host).querySelector('[data-start-button]');
const posts = (calls) => calls.filter((c) => c.method === 'POST').map((c) => c.url.replace(/^.*\/api\//, ''));

test('a new file system whose survey needs a root folder shows one labelled combined press, and says it writes to Egeria', async () => {
  const { host } = await mount();
  const b = btn(host);
  assert.equal(text(b), COMBINED);
  assert.equal(b.disabled, false);
  assert.ok(b.hasAttribute('data-start-attach-first'));
  assert.equal(b.title, 'Writes the root folder to Egeria, then runs the Scouting steps.');
  assert.equal(b.getAttribute('aria-description'), b.title);
});

test('one press is one queued run that attaches the root folder first: the page attaches nothing itself', async () => {
  const { host, calls } = await mount({ held: true });
  btn(host).click();
  await tick(300);
  assert.deepEqual(posts(calls), [`filesystems/${SLUG}/stage-survey`]);
  assert.deepEqual(calls.find((c) => c.method === 'POST').body, { stage: 'scouting', attach_first: true });
  assert.equal(cardEl(host).querySelector('[data-start-error]'), null, 'nothing failed');
});

test('a queued run that stopped at the attach shows why, with the way to the Survey card', async () => {
  const why = 'The root folder was not confirmed in Egeria: read back a different folder. Nothing was surveyed.';
  const { host, opened } = await mount({ held: true, chain: chainRow('error', { failed: [why], stopped: true, error: why }) });
  btn(host).click();
  await tick(300);
  assert.equal(text(cardEl(host).querySelector('[data-start-error]')), why);
  cardEl(host).querySelector('[data-start-step-link]').click();
  assert.deepEqual(opened.at(-1), { type: 'filesystem', resource: SLUG, stage: 'scouting' });
});

test('a survey that could take a while is asked about before anything is attached', async () => {
  const slow = { ...STAGES, stages: [{ ...STAGES.stages[0], ask: true, estimate: { seconds: 1800, words: 'about 30 minutes' } }] };
  const { host, calls, document } = await mount({ held: true, stages: slow });
  btn(host).click();
  await tick(100);
  assert.deepEqual(posts(calls), [], 'asked first');
  assert.match(text(document.body), /about 30 minutes/);
});

test('where the server cannot keep the session, the page attaches, then runs the Scouting steps, in that order', async () => {
  const { host, calls } = await mount();
  btn(host).click();
  await tick(300);
  assert.deepEqual(posts(calls), [`filesystems/${SLUG}/stage-survey`, `filesystems/${SLUG}/attach-root`, `filesystems/${SLUG}/stage-survey`],
    'attach, then ONE run of the Scouting steps (Check, then the walk, run by the server)');
  assert.equal(cardEl(host).querySelector('[data-start-error]'), null, 'nothing failed');
});

test('a reach check that says nobody can read the path shows its own words and runs no survey', async () => {
  const sentence = 'neither Egeria nor Resource Explorer can read /data/trial_new · 2026-12-10';
  const { host, calls, opened } = await mount({ attach: ATTACHED({ reach: REACH({ state: 'nobody', surveyor: '', sentence }) }) });
  btn(host).click();
  await tick(200);
  assert.deepEqual(posts(calls), [`filesystems/${SLUG}/stage-survey`, `filesystems/${SLUG}/attach-root`], 'no reach press, no survey');
  assert.equal(text(cardEl(host).querySelector('[data-start-error]')), `The reach check says: ${sentence}. Nothing was surveyed.`);
  const step = cardEl(host).querySelector('[data-start-step-link]');
  assert.equal(text(step), 'Open the Survey card in the workbench');
  step.click();
  assert.deepEqual(opened.at(-1), { type: 'filesystem', resource: SLUG, stage: 'scouting' });
});

test('an attach Egeria did not confirm says so and runs no survey; a probe that could not run says so too', async () => {
  let { host, calls } = await mount({ attach: ATTACHED({ state: 'not_confirmed', why: 'read back a different folder' }) });
  btn(host).click();
  await tick(200);
  assert.deepEqual(posts(calls), [`filesystems/${SLUG}/stage-survey`, `filesystems/${SLUG}/attach-root`]);
  assert.equal(text(cardEl(host).querySelector('[data-start-error]')), 'The root folder was not confirmed in Egeria: read back a different folder. Nothing was surveyed.');
  ({ host, calls } = await mount({ attach: ATTACHED({ reach: null, reach_error: 'TimeoutError: probe' }) }));
  btn(host).click();
  await tick(200);
  assert.deepEqual(posts(calls), [`filesystems/${SLUG}/stage-survey`, `filesystems/${SLUG}/attach-root`]);
  assert.match(text(cardEl(host).querySelector('[data-start-error]')), /^The reach check could not run \(TimeoutError: probe\)\. Nothing was surveyed\.$/);
});

test('an attached file system: "Get a quick overview" runs the survey only, as before', async () => {
  const { host, calls } = await mount({ card: CARD(PLAIN) });
  assert.equal(text(btn(host)), 'Get a quick overview');
  assert.equal(btn(host).title, 'Runs the Scouting steps; usually takes minutes.');
  btn(host).click();
  await tick(300);
  assert.deepEqual(posts(calls), [`filesystems/${SLUG}/stage-survey`], 'no attach: one run of the Scouting steps');
});

test('a Lab file system keeps the overview alone, and its hover says nothing is sent to Egeria', async () => {
  const { host, calls } = await mount({ card: CARD({ ...PLAIN, lab: true }) });
  assert.equal(btn(host).title, 'Runs the Scouting steps. Lab: nothing is sent to Egeria.');
  btn(host).click();
  await tick(300);
  assert.ok(!posts(calls).some((p) => p.endsWith('attach-root')));
});

test('a just-registered card is shown at the top whatever the filters, in view, once', async () => {
  let rows = [];
  const { host, ctl, window } = await mount({ list: () => ({ cards: rows }), filters: { state: 'needs', q: 'something else' } });
  let scrolled = 0;
  window.HTMLElement.prototype.scrollIntoView = function () { scrolled += 1; };
  rows = [ROW];
  assert.equal(await ctl.spotlight('filesystem', SLUG), true);
  await tick(60);
  const added = host.querySelector('[data-start-section="added"]');
  assert.ok(added, 'a "Just added" section');
  assert.match(text(added.querySelector('h2')), /^Just added/);
  assert.ok(added.querySelector(`[data-start-card="filesystem/${SLUG}"][data-start-spot]`), 'the new card, marked');
  assert.ok(scrolled >= 1, 'brought into view');
  assert.equal(text(btn(host)), COMBINED, 'with its first press ready');
  ctl.setFilters({ q: 'still something else' });
  assert.equal(host.querySelector('[data-start-section="added"]'), null, 'shown once: a filter change puts it in its usual place');
});

test('Register opened from Start hands the stored slug back instead of selecting it in the workbench', async () => {
  const { document } = await env();
  const calls = [];
  globalThis.fetch = async (url, options = {}) => {
    const u = String(url);
    const method = (options.method || 'GET').toUpperCase();
    const body = options.body ? JSON.parse(options.body) : null;
    calls.push({ method, url: u });
    const ok = (b) => ({ ok: true, status: 200, json: async () => b });
    if (method === 'POST' && u === '/api/filesystems/') return ok({ slug: String(body.slug).replace(/-/g, '_'), display_name: body.display_name });
    if (/\/check-mount$/.test(u)) return ok({ exists: true, readable: true, sentence: 'this server can read it' });
    if (/\/reach-mechanisms$/.test(u)) return ok({ mechanisms: [], secrets_store_configured: false });
    if (u.startsWith('/api/projects/groups')) return ok([]);
    return ok(u.includes('/filesystems') || u.includes('/projects') || u.includes('/databases') ? [] : {});
  };
  for (const id of ['sidebar', 'content', 'intent-nav', 'perspective-row', 'app-grid', 'rail', 'rail-scope']) {
    const d = document.createElement('div'); d.id = id; document.body.appendChild(d);
  }
  const api = await import('/static/re-api.js');
  api.clearCache();
  const app = await import('/static/next/app.js');
  Object.assign(app.state, { resourceType: 'filesystem', filesystems: [], filesystemsLoaded: true, groups: [], selectedSlug: null, me: { user_id: 'dan' } });
  const reg = await import('/static/next/fs-register.js');
  const handed = [];
  const el = await reg.openRegisterFileSystemDialog({ onRegistered: async (slug) => { handed.push(slug); return true; } });
  const fill = (key, value) => { const i = el.querySelector(`[data-fsr="${key}"]`); i.value = value; i.dispatchEvent(new document.defaultView.Event('input', { bubbles: true })); };
  fill('slug', 'trial-new');
  fill('display_name', 'Trial new');
  fill('local_mount_point', '/data/trial_new');
  await tick(60);
  el.querySelector('[data-act="fsr-register"]').click();
  await tick(150);
  assert.ok(calls.some((c) => c.method === 'POST' && c.url === '/api/filesystems/'));
  assert.deepEqual(handed, [SLUG], 'Start is given the stored slug');
  assert.equal(app.state.selectedSlug, null, 'not selected in the workbench');
  assert.equal(document.getElementById('wl-detail'), null, 'the dialog closed');
  // the sidebar's own Register still selects in the workbench: no onRegistered
  const el2 = await reg.openRegisterFileSystemDialog();
  assert.ok(el2, 'opens with no callback');
});
