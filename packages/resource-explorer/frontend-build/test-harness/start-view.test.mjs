/** Behavior: the Start page (T71-4 slice b). SYNTHETIC data only.
 *
 *  Real start-view.js, app.js and re-api.js against a jsdom DOM; only fetch is stubbed.
 *  - Start is the default only when the URL names nothing; a deep link still opens where it points;
 *  - each card's state chooses its one button; "none found", "not surveyed yet" and "not counted yet" read differently,
 *    and none is a bare 0;
 *  - each "needs you" line opens the workbench where that work is done; "Open in the workbench" opens the resource;
 *  - the list draws before the cards' detail, and one card's failed read stays on that card;
 *  - "Add a resource" opens the kind's existing register flow;
 *  - the quick overview queues the existing run, and a card in flight updates itself when the run is done.
 */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { makeDomEnvironment, ensureLoaderRegistered } from './dom-harness.mjs';

const tick = (ms = 30) => new Promise((r) => setTimeout(r, ms));
const text = (el) => el.textContent.replace(/\s+/g, ' ').trim();

const head = (kind, slug, extra = {}) => ({ kind, slug, name: slug, owner: null, owner_words: 'no owner recorded', last_looked_at: null,
  described: true, workbench: { type: kind, resource: slug }, ...extra });
const num = (label, state, value = null) => ({ label, state, value,
  words: state === 'counted' ? Number(value).toLocaleString('en-US') : { none_found: 'none found', not_surveyed: 'not surveyed yet',
    not_counted_yet: 'not counted yet', could_not_read: 'could not be read' }[state] });
const link = (kind, slug, section, extra = {}) => ({ type: kind, resource: slug, stage: 'curate', tab: 'curate_describe', section, ...extra });

const FS_CARD = {
  kind: 'filesystem', slug: 'lab', status_words: 'surveyed 2026-12-05 · match ran 2026-12-06',
  numbers: [num('files', 'counted', 4847), num('data files', 'none_found', 0), num('kinds of data found', 'not_counted_yet')],
  needs_you: [{ count: 12, words: '12 data classes to review', link: link('filesystem', 'lab', 'data-classes') },
    { count: null, words: 'description missing', link: link('filesystem', 'lab', 'description') }],
  button: { state: 'review', words: 'Review', enabled: true, in_flight: false, link: link('filesystem', 'lab', 'data-classes') },
  in_flight: false, in_flight_words: '', last_activity_at: null, published: false,
};
const REPO_NEW = {
  kind: 'repo', slug: 'demo', status_words: 'not surveyed yet', numbers: [num('files', 'not_surveyed'), num('files written here', 'not_surveyed')],
  needs_you: [], button: { state: 'overview', words: 'Get a quick overview', enabled: true, in_flight: false, run: 'repo_scouting_scan' },
  in_flight: false, in_flight_words: '', last_activity_at: null, published: null,
};

function backend({ list, cards = {}, failCard = '' } = {}) {
  const calls = [];
  globalThis.fetch = async (url, options = {}) => {
    const u = String(url);
    const method = (options.method || 'GET').toUpperCase();
    calls.push({ method, url: u });
    const ok = (b) => ({ ok: true, status: 200, json: async () => b });
    if (method === 'GET' && /\/api\/start(\?|$)/.test(u)) return ok(typeof list === 'function' ? list() : list);
    const m = u.match(/\/api\/start\/([\w-]+)\/([\w-]+)$/);
    if (method === 'GET' && m) {
      if (failCard === `${m[1]}/${m[2]}`) return { ok: false, status: 500, json: async () => ({ detail: 'the registry is busy' }), headers: { get: () => null } };
      const c = cards[`${m[1]}/${m[2]}`];
      return ok(typeof c === 'function' ? c() : c);
    }
    if (method === 'POST' && /\/api\/projects\/demo\/scouting-scan$/.test(u)) return ok({ slug: 'demo', activity_id: 'act-1', run_id: 'r-1' });
    return ok({});
  };
  return calls;
}

async function env(search = '') {
  delete globalThis.localStorage;
  const { document, window } = makeDomEnvironment();
  Object.defineProperty(globalThis, 'localStorage', { value: window.localStorage, configurable: true, writable: true });
  ensureLoaderRegistered();
  globalThis.location = window.location; globalThis.history = window.history; globalThis.getComputedStyle = window.getComputedStyle.bind(window);
  window.history.replaceState(null, '', `/next/${search}`);
  return { document, window };
}

async function mount(opts = {}) {
  const { document } = await env();
  const calls = backend(opts);
  const api = await import('/static/re-api.js');
  api.clearCache();
  const sv = await import('/static/next/start-view.js');
  const host = document.createElement('div');
  document.body.appendChild(host);
  const opened = []; const added = [];
  const ctl = sv.mountStart(host, { onOpen: (l) => opened.push(l), onAdd: (k) => added.push(k), flightMs: 0, listMs: 0 });
  await ctl.ready;
  await tick();
  return { host, calls, opened, added, ctl, sv, document };
}
const cardOf = (host, key) => host.querySelector(`[data-start-card="${key}"]`);

test('Start is the default only when the URL names nothing', async () => {
  await env();
  const { startRequested } = await import('/static/next/start-view.js');
  assert.equal(startRequested(''), true, 'an empty URL opens Start');
  assert.equal(startRequested('?view=start'), true);
  for (const deep of ['?stage=curate', '?tab=curate_describe', '?resource=aw', '?type=db&resource=aw', '?worklist=w1', '?perspectives=dba']) {
    assert.equal(startRequested(deep), false, `${deep} opens where it points`);
  }
});

test('readUrl: an empty URL opens Start; a deep link opens the workbench where it points', async () => {
  const { window } = await env('');
  const app = await import('/static/next/app.js');
  Object.assign(app.state, { resourceType: 'repo', selectedSlug: null, stage: 'scouting', subTab: 'questions', workListSlug: null, view: '' });
  app.readUrl();
  assert.equal(app.state.view, 'start');
  window.history.replaceState(null, '', '/next/?type=db&resource=aw&stage=curate&tab=curate_describe');
  app.readUrl();
  assert.equal(app.state.view, '', 'a deep link is not Start');
  assert.equal(app.state.stage, 'curate');
  assert.equal(app.state.resourceType, 'db');
  assert.equal(app.state.selectedSlug, 'aw');
  assert.equal(app.state.subTab, 'curate_describe');
  window.history.replaceState(null, '', '/next/?view=start');
  app.readUrl();
  assert.equal(app.state.view, 'start');
  assert.equal(app.state.stage, 'curate', 'Start keeps the workbench place it came from');
});

test('the card state chooses its one button', async () => {
  await env();
  const { buttonHtml } = await import('/static/next/start-view.js');
  const host = document.createElement('div');
  const draw = (b) => { host.innerHTML = buttonHtml(b); return host.querySelector('button'); };
  let b = draw(REPO_NEW.button);
  assert.equal(text(b), 'Get a quick overview');
  assert.equal(b.dataset.startRun, 'repo_scouting_scan');
  assert.equal(b.disabled, false);
  b = draw({ state: 'overview', words: 'Get a quick overview', enabled: false, run: null, why: 'no quick overview for this kind yet; open it in the workbench' });
  assert.equal(b.disabled, true, 'a database has no quick overview yet');
  assert.match(b.title, /open it in the workbench/);
  b = draw({ state: 'review', words: 'Review', enabled: true, link: link('db', 'aw', 'data-classes') });
  assert.equal(JSON.parse(b.dataset.startLink).section, 'data-classes');
  b = draw({ state: 'publish', words: 'Publish', enabled: true, link: link('db', 'aw', 'publish') });
  assert.equal(JSON.parse(b.dataset.startLink).section, 'publish');
  b = draw({ state: 'up_to_date', words: 'Up to date', enabled: false });
  assert.equal(text(b), 'Up to date');
  assert.equal(b.disabled, true);
});

test('none found, not surveyed and not counted yet read differently, and none is a bare 0', async () => {
  const { host } = await mount({ list: { cards: [head('filesystem', 'lab')], unread: [], unread_words: [], scope_words: 'every resource you can see' },
    cards: { 'filesystem/lab': FS_CARD } });
  const nums = [...cardOf(host, 'filesystem/lab').querySelectorAll('[data-start-number]')];
  assert.deepEqual(nums.map((n) => n.dataset.numberState), ['counted', 'none_found', 'not_counted_yet']);
  assert.deepEqual(nums.map(text), ['4,847 files', 'data files: none found', 'kinds of data found: not counted yet']);
  assert.ok(nums.every((n) => !/(^|\s)0(\s|$)/.test(text(n))), 'no number reads as a bare 0');
  const { host: h2 } = await mount({ list: { cards: [head('repo', 'demo')], unread: [], unread_words: [], scope_words: 'x' },
    cards: { 'repo/demo': REPO_NEW } });
  assert.deepEqual([...cardOf(h2, 'repo/demo').querySelectorAll('[data-start-number]')].map(text),
    ['files: not surveyed yet', 'files written here: not surveyed yet']);
});

test('each needs-you line, and the button, opens the workbench where that work is done', async () => {
  const { host, opened } = await mount({ list: { cards: [head('filesystem', 'lab')], unread: [], unread_words: [], scope_words: 'x' },
    cards: { 'filesystem/lab': FS_CARD } });
  const card = cardOf(host, 'filesystem/lab');
  const needs = [...card.querySelectorAll('[data-start-need]')];
  assert.deepEqual(needs.map(text), ['12 data classes to review', 'description missing']);
  needs[0].click();
  needs[1].click();
  card.querySelector('[data-start-button="review"]').click();
  card.querySelector('[data-start-open]').click();
  assert.deepEqual(opened, [
    link('filesystem', 'lab', 'data-classes'), link('filesystem', 'lab', 'description'), link('filesystem', 'lab', 'data-classes'),
    { type: 'filesystem', resource: 'lab' }]);
});

test('every card is drawn from the list first; a failed card read stays on that card', async () => {
  const list = { cards: [head('filesystem', 'lab'), head('repo', 'demo')], unread: ['db'], unread_words: ['databases could not be listed'],
    scope_words: "this investigation's resources" };
  const { host } = await mount({ list, cards: { 'filesystem/lab': FS_CARD }, failCard: 'repo/demo' });
  assert.equal(host.querySelectorAll('[data-start-card]').length, 2);
  assert.equal(text(host.querySelector('[data-start-unread]')), 'databases could not be listed', 'a kind that could not be listed is said');
  assert.match(text(host.querySelector('[data-start-scope]')), /this investigation's resources/);
  assert.ok(cardOf(host, 'filesystem/lab').querySelector('[data-start-numbers]'), 'the readable card filled');
  const failed = cardOf(host, 'repo/demo');
  assert.match(text(failed.querySelector('[data-start-error]')), /^could not read this card: /);
  assert.ok(failed.querySelector('[data-start-open]'), 'the workbench is still one click away');
});

test('Add a resource opens the existing register flow for the kind chosen', async () => {
  const { host, added } = await mount({ list: { cards: [], unread: [], unread_words: [], scope_words: 'x' } });
  assert.ok(host.querySelector('[data-start-empty]'), 'an empty scope says so');
  const kinds = [...host.querySelectorAll('[data-start-add-kind]')];
  assert.deepEqual(kinds.map(text), ['Add a repository', 'Add a database', 'Add a file system', 'Add open data']);
  kinds[2].click();
  kinds[3].click();
  assert.deepEqual(added, ['filesystem', 'open_data']);
});

test('the quick overview queues the existing run; the card shows it in flight, then updates itself', async () => {
  let phase = 'new';
  const running = { ...REPO_NEW, in_flight: true, in_flight_words: 'Scouting Scan running for demo…',
    button: { ...REPO_NEW.button, enabled: false, in_flight: true } };
  const done = { ...REPO_NEW, status_words: 'surveyed 2026-12-07', numbers: [num('files', 'counted', 120), num('files written here', 'counted', 80)],
    button: { state: 'up_to_date', words: 'Up to date', enabled: false, in_flight: false } };
  const { host, calls, ctl } = await mount({ list: { cards: [head('repo', 'demo')], unread: [], unread_words: [], scope_words: 'x' },
    cards: { 'repo/demo': () => ({ new: REPO_NEW, running, done }[phase]) } });
  phase = 'running';
  cardOf(host, 'repo/demo').querySelector('[data-start-run]').click();
  await tick(80);
  assert.ok(calls.some((c) => c.method === 'POST' && /\/api\/projects\/demo\/scouting-scan$/.test(c.url)), 'the queued Scouting Scan, no new runner');
  let card = cardOf(host, 'repo/demo');
  assert.match(text(card.querySelector('[data-start-inflight]')), /^in progress: Scouting Scan running for demo/);
  assert.equal(card.querySelector('[data-start-button]').disabled, true, 'not offered twice while it runs');
  phase = 'done';
  await ctl.refreshFlights();
  card = cardOf(host, 'repo/demo');
  assert.equal(card.querySelector('[data-start-inflight]'), null, 'no manual refresh: the card updated itself');
  assert.equal(text(card.querySelector('[data-start-button]')), 'Up to date');
  assert.equal(text(card.querySelector('[data-start-number]')), '120 files');
});

test('a resource added elsewhere gets its card on the next list read', async () => {
  let rows = [head('repo', 'demo')];
  const { host, ctl } = await mount({ list: () => ({ cards: rows, unread: [], unread_words: [], scope_words: 'x' }),
    cards: { 'repo/demo': REPO_NEW, 'filesystem/lab': FS_CARD } });
  assert.equal(host.querySelectorAll('[data-start-card]').length, 1);
  rows = [head('repo', 'demo'), head('filesystem', 'lab')];
  await ctl.refreshList();
  await tick();
  assert.equal(host.querySelectorAll('[data-start-card]').length, 2);
  assert.ok(cardOf(host, 'filesystem/lab').querySelector('[data-start-numbers]'), 'the new card filled');
  assert.ok(cardOf(host, 'repo/demo').querySelector('[data-start-numbers]'), 'the old card kept its detail');
});

test('a section link waits for the pane to draw it, then brings it into view', async () => {
  const { document } = await env();
  const { scrollToSection } = await import('/static/next/start-view.js');
  let scrolled = 0;
  setTimeout(() => { const d = document.createElement('div'); d.setAttribute('data-publish-status', ''); d.scrollIntoView = () => { scrolled += 1; }; document.body.appendChild(d); }, 50);
  assert.equal(await scrollToSection(document, 'publish', { tries: 10, intervalMs: 20 }), true);
  assert.equal(scrolled, 1);
  assert.equal(await scrollToSection(document, 'nowhere'), false, 'an unknown section is not chased');
});
