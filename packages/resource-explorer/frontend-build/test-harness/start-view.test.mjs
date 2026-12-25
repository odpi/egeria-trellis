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
  const seen = [];
  // The tests written before slice d look at every card: they open on "All". Slice d's own tests pass their filters.
  const ctl = sv.mountStart(host, { onOpen: (l) => opened.push(l), onAdd: (k) => added.push(k), flightMs: 0, listMs: 0,
    filters: opts.filters || { state: 'all' }, onFilters: (f) => seen.push(f) });
  await ctl.ready;
  await tick(60);
  return { host, calls, opened, added, ctl, sv, document, seen };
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
  assert.equal(b.disabled, false, 'never a silent disabled button');
  assert.equal(text(b), 'Survey it in the workbench');
  assert.ok(b.hasAttribute('data-start-open') && !b.hasAttribute('data-start-run'), 'it opens the workbench instead');
  assert.equal(b.title, 'Opens this resource in the workbench.', 'the hover says what the button does; the card says why');
  assert.equal(b.getAttribute('aria-description'), b.title, 'the same words for keyboard and screen-reader users');
  b = draw({ ...REPO_NEW.button, in_flight: true, enabled: false });
  assert.equal(text(b), 'Working…', 'a run in flight says so on the button');
  assert.equal(b.disabled, true);
  assert.equal(b.getAttribute('aria-busy'), 'true');
  b = draw({ state: 'review', words: 'Review', enabled: true, link: link('db', 'aw', 'data-classes') });
  assert.equal(JSON.parse(b.dataset.startLink).section, 'data-classes');
  b = draw({ state: 'publish', words: 'Publish', enabled: true, link: link('db', 'aw', 'publish') });
  assert.equal(JSON.parse(b.dataset.startLink).section, 'publish');
  // W2b H-3: up to date is a state, not a button: a tick and the words.
  host.innerHTML = buttonHtml({ state: 'up_to_date', words: 'Up to date', enabled: false });
  assert.equal(host.querySelector('button'), null, 'no button reads "Up to date"');
  assert.equal(text(host.querySelector('[data-start-up-to-date]')), '✓ Up to date');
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
  const never = cardOf(h2, 'repo/demo');
  assert.equal(never.querySelectorAll('[data-start-number]').length, 0, 'never surveyed: not one "not surveyed yet" per number');
  assert.equal(text(never.querySelector('[data-start-not-surveyed]')),
    'Not surveyed yet. Get a quick overview to count files and files written here.');
});

test('each needs-you line, and the button, opens the workbench where that work is done', async () => {
  const { host, opened } = await mount({ list: { cards: [head('filesystem', 'lab')], unread: [], unread_words: [], scope_words: 'x' },
    cards: { 'filesystem/lab': FS_CARD } });
  const card = cardOf(host, 'filesystem/lab');
  const needs = [...card.querySelectorAll('[data-start-need]')];
  // W2c H5: the first need is the row's reason, and the button is its link; the fold holds only the other one.
  assert.match(text(card.querySelector('[data-start-reason]')), /^12 data classes to review/);
  assert.deepEqual(needs.map(text), ['description missing']);
  needs[0].click();
  card.querySelector('[data-start-button="review"]').click();
  card.querySelector('[data-start-open]').click();
  assert.deepEqual(opened, [
    link('filesystem', 'lab', 'description'), link('filesystem', 'lab', 'data-classes'),
    { type: 'filesystem', resource: 'lab' }]);
});

test('every card is drawn from the list first; a failed card read stays on that card', async () => {
  const list = { cards: [head('filesystem', 'lab'), head('repo', 'demo')], unread: ['db'], unread_words: ['Databases could not be listed, so none are shown here.'],
    scope_words: "this investigation's resources", investigation: 'inv' };
  const { host } = await mount({ list, cards: { 'filesystem/lab': FS_CARD }, failCard: 'repo/demo' });
  assert.equal(host.querySelectorAll('[data-start-card]').length, 2);
  assert.equal(text(host.querySelector('[data-start-unread]')), 'Databases could not be listed, so none are shown here.', 'a kind that could not be listed is said');
  assert.match(text(host.querySelector('[data-start-scope]')), /this investigation's resources/);
  assert.ok(cardOf(host, 'filesystem/lab').querySelector('[data-start-numbers]'), 'the readable card filled');
  const failed = cardOf(host, 'repo/demo');
  assert.match(text(failed.querySelector('[data-start-error]')), /^This card could not be read: /);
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
  assert.match(text(card.querySelector('[data-start-inflight]')), /^Running: Scouting Scan running for demo/);
  assert.equal(card.querySelector('[data-start-button]').disabled, true, 'not offered twice while it runs');
  phase = 'done';
  await ctl.refreshFlights();
  card = cardOf(host, 'repo/demo');
  assert.equal(card.querySelector('[data-start-inflight]'), null, 'no manual refresh: the card updated itself');
  assert.equal(text(card.querySelector('[data-start-up-to-date]')), '✓ Up to date');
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

test('a count of one reads in the singular, and the survey line gives its times as ages', async () => {
  const one = { ...FS_CARD, numbers: [{ ...num('files', 'counted', 1), label_one: 'file' }, num('data files', 'none_found', 0), num('kinds of data found', 'not_matched')],
    status: [{ words: 'surveyed', at: new Date(Date.now() - 2 * 86400000).toISOString() }, { words: 'data classes matched', at: null }] };
  const { host } = await mount({ list: { cards: [head('filesystem', 'lab')], unread: [], unread_words: [], scope_words: 'x' },
    cards: { 'filesystem/lab': one } });
  const card = cardOf(host, 'filesystem/lab');
  assert.equal(text(card.querySelector('[data-start-number]')), '1 file');
  assert.match(text(card.querySelector('[data-start-status]')), /^surveyed 2d ago · data classes matched$/);
});

test('a database gets its quick overview: ONE server run of its six Scouting analyses, followed to its end', async () => {
  const steps = [['db_server_profile', 'Engine and version'], ['schema_inventory', 'Schema inventory'],
    ['row_count_snapshot', 'Row counts'], ['db_activity_signals', 'Activity signals'],
    ['credential_capability', 'What the credential can do'], ['db_resilience', 'Resilience']].map(([id, label]) => ({ kind: 'analysis', analysis_id: id, label }));
  const db = { kind: 'db', slug: 'aw', status: [{ words: 'not surveyed yet', at: null }], status_words: 'not surveyed yet',
    numbers: [num('tables', 'not_surveyed')], needs_you: [], in_flight: false, in_flight_words: '', last_activity_at: null, published: null,
    button: { state: 'overview', words: 'Get a quick overview', enabled: true, in_flight: false, run: 'database_scouting_survey', steps } };
  const { host, calls } = await mount({ list: { cards: [head('db', 'aw')], unread: [], unread_words: [], scope_words: 'x' }, cards: { 'db/aw': db } });
  const real = globalThis.fetch;
  globalThis.fetch = async (url, options = {}) => {
    const u = String(url);
    if (/\/api\/databases\/aw\/(chain|analyses\/)/.test(u) && (options.method || '').toUpperCase() === 'POST') {
      calls.push({ method: 'POST', url: u, body: options.body ? JSON.parse(options.body) : undefined });
      return { ok: true, status: 200, json: async () => ({ status: 'started', chain: 'scouting', activity_id: 'act-chain' }) };
    }
    // the run's own row at its end, as database_chain writes it: every step ran, one did not finish
    if (/\/api\/activity\/act-chain$/.test(u)) return { ok: true, status: 200, json: async () => ({ status: 'error',
      summary: 'Quick overview · by dan · 5 steps run · 1 did not finish · Resilience: the server refused the connection',
      detail: JSON.stringify({ stage: 'finished', press_id: 'database-scouting', steps_run: 5,
        failed: ['Resilience: the server refused the connection'] }) }) };
    return real(url, options);
  };
  try {
    const button = cardOf(host, 'db/aw').querySelector('[data-start-run]');
    assert.equal(button.disabled, false, 'a database can be pressed');
    button.click();
    assert.equal(text(cardOf(host, 'db/aw').querySelector('[data-start-button]')), 'Working…', 'the card changes at once, before any answer');
    await tick(400);
    const posts = calls.filter((c) => c.method === 'POST' && /\/api\/databases\/aw\//.test(c.url));
    assert.deepEqual(posts.map((c) => [c.url.replace(/^.*\/aw\//, ''), c.body]), [['chain', { name: 'scouting' }]],
      'ONE run for the five steps: the page starts no step itself (the server runs them in turn)');
    assert.match(text(cardOf(host, 'db/aw').querySelector('[data-start-error]')), /Resilience: the server refused the connection/,
      'a failed step says why, as the run recorded it');
  } finally { globalThis.fetch = real; }
});

test('a card part of which could not be read says so, is in Needs you and under Could not read', async () => {
  const unread = { ...REPO_NEW, status_words: 'surveyed 2026-12-07', numbers: [num('files', 'counted', 3)], needs_attention: true,
    could_not_read: ['the publish state'],
    needs_you: [{ count: null, words: 'the publish state could not be read', counts: true, could_not_read: true, link: link('repo', 'demo') }],
    button: { state: 'could_not_read', words: 'Could not read', enabled: false, in_flight: false,
      why: 'Part of this card could not be read, so it may not be up to date. Open it in the workbench.' } };
  const { host } = await mount({ list: { cards: [head('repo', 'demo')], unread: [], unread_words: [], scope_words: 'x' },
    cards: { 'repo/demo': unread }, filters: { state: 'needs' } });
  const card = cardOf(host, 'repo/demo');
  assert.ok(card, 'shown under Needs you');
  assert.equal(text(card.querySelector('[data-start-need-unread]')), 'the publish state could not be read');
  assert.equal(text(card.querySelector('[data-start-button]')), 'Open it in the workbench', 'never Up to date');
  assert.match(text(card.querySelector('[data-start-why]')), /could not be read/);
  assert.match(text(host.querySelector('[data-start-state="could_not_read"]')), /Could not read 1/);
});

test('a surveyed database never matched offers the match: the workbench\'s own analysis, as ONE server run', async () => {
  const db = { kind: 'db', slug: 'aw', status: [{ words: 'surveyed', at: '2026-12-07T10:00:00' }], status_words: 'surveyed',
    numbers: [num('tables', 'counted', 4), num('kinds of data found', 'not_matched')], needs_you: [], in_flight: false,
    in_flight_words: '', last_activity_at: null, published: true,
    button: { state: 'match', words: 'Match data classes', enabled: true, in_flight: false, run: 'database_match',
      steps: [{ kind: 'analysis', analysis_id: 'data_class_match', label: 'Match data classes' }] } };
  const { host, calls } = await mount({ list: { cards: [head('db', 'aw')], unread: [], unread_words: [], scope_words: 'x' }, cards: { 'db/aw': db } });
  const real = globalThis.fetch;
  globalThis.fetch = async (url, options = {}) => {
    const u = String(url);
    if (/\/api\/databases\/aw\/chain$/.test(u)) {
      calls.push({ method: 'POST', url: u, body: options.body ? JSON.parse(options.body) : undefined });
      return { ok: true, status: 200, json: async () => ({ status: 'started', activity_id: 'act-m' }) };
    }
    if (/\/api\/activity\/act-m$/.test(u)) return { ok: true, status: 200, json: async () => ({ status: 'ok',
      detail: JSON.stringify({ stage: 'finished', steps_run: 1, failed: [] }) }) };
    return real(url, options);
  };
  try {
    const b = cardOf(host, 'db/aw').querySelector('[data-start-run]');
    assert.equal(text(b), 'Match data classes');
    b.click();
    await tick(200);
    assert.ok(calls.some((c) => /\/aw\/chain$/.test(c.url) && c.body.name === 'match'), 'the match runs as one server run');
  } finally { globalThis.fetch = real; }
});

test('a card says when its last run failed, after the run has ended', async () => {
  const failed = { ...REPO_NEW, last_run_failed: 'GitHub said 404: no such repository' };
  const { host } = await mount({ list: { cards: [head('repo', 'demo')], unread: [], unread_words: [], scope_words: 'x' }, cards: { 'repo/demo': failed } });
  // W2b H-2: the failure is the card's one reason; the other one (never surveyed) is counted after it, in the fold.
  assert.equal(text(cardOf(host, 'repo/demo').querySelector('[data-start-last-failed]')), 'The last run failed: GitHub said 404: no such repository');
});

test('a never-surveyed kind with no quick overview says how to survey it, once', async () => {
  const db = { kind: 'db', slug: 'aw', status: [{ words: 'not surveyed yet', at: null }], status_words: 'not surveyed yet',
    numbers: [num('tables', 'not_surveyed'), num('columns', 'not_surveyed'), num('kinds of data found', 'not_surveyed')], needs_you: [],
    button: { state: 'overview', words: 'Get a quick overview', enabled: false, run: null, why: 'Databases have no quick overview yet. Open it in the workbench to survey it.' },
    in_flight: false, in_flight_words: '', last_activity_at: null, published: null };
  const { host } = await mount({ list: { cards: [head('db', 'aw')], unread: [], unread_words: [], scope_words: 'x' }, cards: { 'db/aw': db } });
  const card = cardOf(host, 'db/aw');
  assert.equal(text(card.querySelector('[data-start-not-surveyed]')),
    'Not surveyed yet. Survey it in the workbench to count tables, columns and kinds of data found.');
  assert.equal(card.querySelector('[data-start-why]'), null, 'the reason is not said twice');
  assert.equal(card.querySelector('[data-start-status]'), null);
  assert.equal(card.querySelector('[data-start-button]').title, 'Opens this resource in the workbench.');
});


/** The page shell's hosts (index.html's ids), so showStart can draw the nav, top bar, sidebar and pane. */
async function shell(document) {
  const w = globalThis.window || document.defaultView;
  w.matchMedia = w.matchMedia || (() => ({ matches: false, addEventListener() {}, removeEventListener() {} }));
  const { readFileSync } = await import('node:fs');
  const html = readFileSync(new URL('../../resource_explorer/web/static/next/index.html', import.meta.url), 'utf8');
  for (const [, id] of html.matchAll(/id="([a-z0-9-]+)"/g)) {
    if (document.getElementById(id)) continue;
    const e = document.createElement('div'); e.id = id; document.body.appendChild(e);
  }
}

// ── slice d: organise it ────────────────────────────────────────────────────────────────────────────────────────

const card = (state, extra = {}) => ({
  status_words: '', numbers: [num('files', 'counted', 3)], needs_you: [], in_flight: false, in_flight_words: '',
  last_activity_at: null, published: false,
  button: { state, words: state, enabled: state !== 'up_to_date', in_flight: false, link: { type: 'repo', resource: 'x' } }, ...extra });
const NEEDS = card('review', { needs_you: [{ count: 2, words: '2 things to review', link: link('repo', 'x', 'a') }] });
const DONE = card('up_to_date');
const NEW = card('overview', { numbers: [num('files', 'not_surveyed')] });

test('every filter and order goes into the URL and comes back out the same', async () => {
  await env();
  const sv = await import('/static/next/start-view.js');
  assert.equal(sv.filtersToSearch(sv.DEFAULT_FILTERS), '?view=start', 'the default page is just view=start');
  assert.deepEqual(sv.filtersFromSearch('?view=start'), { ...sv.DEFAULT_FILTERS });
  const cases = [];
  for (const kind of ['all', ...sv.KIND_ORDER]) cases.push({ kind });
  for (const state of ['all', ...sv.STATES]) cases.push({ state });
  for (const order of Object.keys(sv.ORDERS)) cases.push({ order });
  for (const layout of ['cards', 'list']) cases.push({ layout });
  cases.push({ disp: ['investigating', 'ignored'] }, { disp: [] }, { disp: ['abandoned'] }, { q: 'sales db' });
  cases.push({ kind: 'db', state: 'up_to_date', disp: ['using'], q: 'x', order: 'survey', layout: 'list' });
  for (const c of cases) {
    const f = { ...sv.DEFAULT_FILTERS, ...c };
    const back = sv.filtersFromSearch(sv.filtersToSearch(f));
    assert.deepEqual(back, f, `round trip of ${JSON.stringify(c)}`);
  }
  assert.deepEqual(sv.filtersFromSearch('?view=start&kind=nope&state=zzz&order=x&layout=y&disp=bogus'),
    { ...sv.DEFAULT_FILTERS, disp: [] }, 'unknown values fall back; an unknown disposition is not chosen');
  assert.equal(sv.filtersFromSearch(`?view=start&disp=${sv.defaultDispositions().join(',')}`).disp, null, 'the default set is the default');
});

test('readUrl takes Start\'s filters from the URL, and a change on the page writes them back', async () => {
  // W2b: List is the default, so the URL names Cards (a person's own choice) and keeps it.
  const { window, document } = await env('?view=start&kind=db&state=all&order=name&layout=cards');
  backend({ list: { cards: [], unread: [], unread_words: [], scope_words: 'x' } });
  const app = await import('/static/next/app.js');
  app.readUrl();
  assert.equal(app.state.view, 'start');
  assert.deepEqual(app.state.startFilters, { kind: 'db', state: 'all', disp: null, q: '', order: 'name', layout: 'cards' });
  await shell(document);
  await app.showStart();
  assert.equal(window.location.search, '?view=start&kind=db&state=all&order=name&layout=cards', 'showStart keeps the filters in the URL');
});

test('Start opens on "Needs you"; abandoned and ignored resources are hidden until their chip is pressed', async () => {
  const list = { cards: [head('repo', 'a', { disposition: 'investigating' }), head('repo', 'b', { disposition: 'undecided' }),
    head('repo', 'gone', { disposition: 'ignored' }), head('db', 'old', { disposition: 'abandoned' })], unread: [], unread_words: [], scope_words: 'x' };
  const cards = { 'repo/a': NEEDS, 'repo/b': DONE, 'repo/gone': NEEDS, 'db/old': NEEDS };
  const { host, seen } = await mount({ list, cards, filters: {} });
  const keys = () => [...host.querySelectorAll('[data-start-card]')].map((e) => e.dataset.startCard);
  assert.deepEqual(keys(), ['repo/a'], 'needs you, and not the hidden dispositions');
  assert.equal(text(host.querySelector('[data-start-showing]')), '1 of 4 resources (2 hidden) · needs you');
  assert.equal(host.querySelector('[data-start-disp="ignored"]').getAttribute('aria-pressed'), 'false');
  assert.equal(host.querySelector('[data-start-disp="investigating"]').getAttribute('aria-pressed'), 'true');
  host.querySelector('[data-start-disp="ignored"]').click();
  await tick();
  assert.deepEqual(keys(), ['repo/a', 'repo/gone']);
  assert.deepEqual(seen.at(-1).disp, ['undecided', 'tracking', 'investigating', 'recommended', 'using', 'ignored', 'none', 'could_not_read'],
    'told to app.js for the URL');
  host.querySelector('[data-start-state="all"]').click();
  await tick();
  assert.deepEqual([...host.querySelectorAll('[data-start-section]')].map((e) => e.dataset.startSection), ['needs', 'rest'],
    '"Needs you" is its own first section');
  assert.deepEqual(keys(), ['repo/a', 'repo/gone', 'repo/b']);
});

test('a card still being read, or one that could not be read, is never counted as up to date or sorted as zero', async () => {
  const list = { cards: [head('repo', 'ok'), head('repo', 'bad'), head('repo', 'new')], unread: [], unread_words: [], scope_words: 'x' };
  const { host } = await mount({ list, cards: { 'repo/ok': DONE, 'repo/new': NEW }, failCard: 'repo/bad', filters: { state: 'all' } });
  const chip = (s) => text(host.querySelector(`[data-start-state="${s}"]`));
  assert.equal(chip('could_not_read'), 'Could not read 1');
  assert.equal(chip('up_to_date'), 'Up to date 1');
  assert.equal(chip('not_surveyed'), 'Not surveyed 1');
  host.querySelector('[data-start-state="up_to_date"]').click();
  await tick();
  assert.deepEqual([...host.querySelectorAll('[data-start-card]')].map((e) => e.dataset.startCard), ['repo/ok']);
  const sv = await import('/static/next/start-view.js');
  assert.equal(sv.cardState(undefined), 'reading');
  const a = sv.arrange([{ key: 'k', head: head('repo', 'k'), state: 'reading' }], { ...sv.DEFAULT_FILTERS, state: 'up_to_date' });
  assert.equal(a.shown, 0); assert.equal(a.counts.state.up_to_date || 0, 0); assert.equal(a.reading, 1);
  assert.match(sv.headerWords(a, { ...sv.DEFAULT_FILTERS, state: 'up_to_date' }), /1 still being read$/);
});

test('the orders: needs first, name, oldest survey first with never surveyed before it, disposition, last looked at', async () => {
  await env();
  const sv = await import('/static/next/start-view.js');
  const it = (slug, state, extra = {}) => ({ key: slug, state, head: head('repo', slug, extra) });
  const xs = [
    it('b', 'up_to_date', { surveyed_at: '2026-12-01T00:00:00Z', disposition: 'undecided', last_looked_at: '2026-12-07T00:00:00Z' }),
    it('a', 'needs', { surveyed_at: '2026-11-01T00:00:00Z', disposition: 'using', last_looked_at: null }),
    it('c', 'could_not_read', { surveyed_at: null, disposition: 'investigating', last_looked_at: '2026-12-01T00:00:00Z' }),
    it('d', 'not_surveyed', { surveyed_at: null, disposition: 'ignored', last_looked_at: '2026-12-08T00:00:00Z' }),
  ];
  const by = (o) => sv.orderItems(xs, o).map((x) => x.key);
  assert.deepEqual(by('needs'), ['a', 'd', 'c', 'b']);
  assert.deepEqual(by('name'), ['a', 'b', 'c', 'd']);
  assert.deepEqual(by('survey'), ['c', 'd', 'a', 'b'], 'never surveyed first, then the oldest survey');
  assert.deepEqual(by('disposition'), ['c', 'a', 'b', 'd']);
  assert.deepEqual(by('looked'), ['d', 'b', 'c', 'a'], 'newest first; never looked at last, not as the epoch');
});

test('search, kind tabs with counts, the list layout and the coloured kind badge', async () => {
  const list = { cards: [head('repo', 'sales', { name: 'Sales repo', disposition: 'undecided' }),
    head('db', 'salesdb', { name: 'Sales DB', disposition: 'undecided' }), head('filesystem', 'lab', { disposition: 'undecided' })],
  unread: [], unread_words: [], scope_words: 'x' };
  const { host, ctl } = await mount({ list, cards: { 'repo/sales': DONE, 'db/salesdb': DONE, 'filesystem/lab': DONE }, filters: { state: 'all' } });
  const keys = () => [...host.querySelectorAll('[data-start-card]')].map((e) => e.dataset.startCard);
  const search = host.querySelector('[data-start-search]');
  search.value = 'sales'; search.dispatchEvent(new globalThis.window.Event('input'));
  await tick();
  assert.deepEqual(keys().sort(), ['db/salesdb', 'repo/sales']);
  assert.equal(host.querySelector('[data-start-search]'), search, 'the search box is not redrawn under the typist');
  assert.equal(text(host.querySelector('[data-start-kind-tab="db"]')), 'Databases 1');
  assert.equal(text(host.querySelector('[data-start-kind-tab="filesystem"]')), 'File systems 0 of 1', 'out of how many there are');
  host.querySelector('[data-start-kind-tab="db"]').click();
  await tick();
  assert.deepEqual(keys(), ['db/salesdb']);
  assert.match(text(host.querySelector('[data-start-showing]')), /^1 of 3 resources · databases · matching/);
  const badge = host.querySelector('[data-start-kind-badge="db"]');
  assert.equal(text(badge), 'database', 'the kind is in words, not colour alone');
  assert.match(badge.getAttribute('style'), /--c-kind-db\)/);
  host.querySelector('[data-start-layout-choice="list"]').click();
  await tick();
  assert.equal(host.querySelector('[data-start-card]').dataset.startLayout, 'list');
  assert.ok(host.querySelector('[data-start-card] [data-start-numbers]'), 'a list row still shows its numbers');
  assert.equal(ctl.filters().layout, 'list');
});

test('a section shows the first 24, then "Show all N"', async () => {
  const many = Array.from({ length: 30 }, (_, i) => head('repo', `r${String(i).padStart(2, '0')}`, { disposition: 'undecided' }));
  const cards = Object.fromEntries(many.map((h) => [`repo/${h.slug}`, DONE]));
  const { host } = await mount({ list: { cards: many, unread: [], unread_words: [], scope_words: 'x' }, cards, filters: { state: 'all' } });
  assert.equal(host.querySelectorAll('[data-start-card]').length, 24);
  const more = host.querySelector('[data-start-show-all="rest"]');
  assert.equal(text(more), 'Show all 30');
  more.click();
  await tick();
  assert.equal(host.querySelectorAll('[data-start-card]').length, 30);
});

test('while Start shows, its bar replaces the sidebar\'s filter box and disposition chips', async () => {
  const { document } = await env('?view=start');
  backend({ list: { cards: [], unread: [], unread_words: [], scope_words: 'x' } });
  const app = await import('/static/next/app.js');
  Object.assign(app.state, { resourceType: 'db', databases: [], databasesLoaded: true, groups: [], selected: new Set() });
  await shell(document);
  await app.showStart();
  const box = () => document.querySelector('#sidebar [data-sidebar-filters]');
  assert.equal(box().hidden, true);
  assert.equal(document.querySelector('#sidebar [data-sidebar-start-note]'), null, 'W2b H-9: no footnote about the bar');
  await app.openFromStart({ type: 'db', resource: 'aw' });
  assert.equal(app.state.view, '');
  assert.equal(box().hidden, false, 'back in the workbench, the sidebar filters return');
});

test('with no disposition chip chosen nothing unplaced is hidden; a chosen chip shows only its own cards', async () => {
  const list = { cards: [head('repo', 'a', { disposition: 'undecided' }), head('repo', 'old', { disposition: 'abandoned' }),
    head('open_data', 'rain', { disposition: 'undecided' }), head('db', 'unread', { disposition: null, disposition_state: 'could_not_read' }),
    head('filesystem', 'bare', { disposition: null, disposition_state: 'none' })],
  unread: [], unread_words: [], scope_words: 'x' };
  const cards = { 'repo/a': DONE, 'repo/old': DONE, 'open_data/rain': DONE, 'db/unread': DONE, 'filesystem/bare': DONE };
  const { host, ctl } = await mount({ list, cards, filters: { state: 'all' } });
  const keys = () => [...host.querySelectorAll('[data-start-card]')].map((e) => e.dataset.startCard).sort();
  assert.deepEqual(keys(), ['db/unread', 'filesystem/bare', 'open_data/rain', 'repo/a'], 'the default: all but abandoned and ignored');
  ctl.setFilters({ disp: ['abandoned'] });                              // walk 2: "abandoned" alone
  await tick();
  assert.deepEqual(keys(), ['repo/old'], 'only the abandoned: no open data, nothing unplaced');
  ctl.setFilters({ disp: ['none'] });
  await tick();
  assert.deepEqual(keys(), ['filesystem/bare'], '"no disposition" can be chosen on purpose');
  ctl.setFilters({ disp: ['could_not_read'] });
  await tick();
  assert.deepEqual(keys(), ['db/unread'], 'a failed read is "could not read", never "no disposition"');
  const chip = (d) => text(host.querySelector(`[data-start-disp="${d}"]`));
  assert.equal(chip('none'), 'no disposition 1');
  assert.equal(chip('could_not_read'), 'could not read 1');
  assert.equal(text(cardOf(host, 'db/unread').querySelector('[data-start-disposition]')), 'could not read');
  ctl.setFilters({ disp: null });
  await tick();
  assert.equal(text(cardOf(host, 'open_data/rain').querySelector('[data-start-disposition]')), 'undecided', 'open data has a disposition');
});

test('the "could not read" disposition chip is offered only when a disposition could not be read', async () => {
  const { host } = await mount({ list: { cards: [head('repo', 'a', { disposition: 'undecided' })], unread: [], unread_words: [], scope_words: 'x' },
    cards: { 'repo/a': DONE } });
  assert.equal(host.querySelector('[data-start-disp="could_not_read"]'), null);
  assert.ok(host.querySelector('[data-start-disp="none"]'), '"no disposition" is always offered');
});

test('each card says when it was last imported and last surveyed, as two facts', async () => {
  const imported = new Date(Date.now() - 3 * 86400000).toISOString();
  const list = { cards: [head('open_data', 'rain', { disposition: 'undecided', surveyed_at: null, imported_at: imported, last_looked_at: imported }),
    head('repo', 'a', { disposition: 'undecided', surveyed_at: '2026-12-01T00:00:00Z' }),
    head('repo', 'new', { disposition: 'undecided', surveyed_at: null })], unread: [], unread_words: [], scope_words: 'x' };
  const cards = { 'open_data/rain': DONE, 'repo/a': DONE, 'repo/new': NEW };
  const { host } = await mount({ list, cards, filters: { state: 'all', order: 'survey' } });
  const dates = (k) => [...cardOf(host, k).querySelectorAll('[data-start-date]')].map(text);
  assert.deepEqual(dates('open_data/rain'), ['imported 3d ago', 'not surveyed'], 'never merged: the import is not a survey');
  assert.deepEqual(dates('repo/new'), ['not surveyed']);
  assert.match(dates('repo/a')[0], /^surveyed /);
  const order = [...host.querySelectorAll('[data-start-card]')].map((e) => e.dataset.startCard);
  assert.equal(order.at(-1), 'repo/a', 'no survey time sorts before the oldest survey: an import is not a survey');
});

test('the import order: oldest import first, and a kind with no import after every one that has', async () => {
  await env();
  const sv = await import('/static/next/start-view.js');
  const it = (kind, slug, imported_at) => ({ key: slug, state: 'up_to_date', head: head(kind, slug, { imported_at }) });
  const xs = [it('repo', 'r', null), it('open_data', 'new', '2026-12-07T00:00:00Z'), it('open_data', 'old', '2026-10-01T00:00:00Z'),
    it('db', 'd', null)];
  assert.deepEqual(sv.orderItems(xs, 'imported').map((x) => x.key), ['old', 'new', 'd', 'r']);
  assert.equal(sv.ORDERS.imported, 'Time since last import');
  assert.equal(sv.filtersFromSearch('?view=start&order=imported').order, 'imported', 'kept in the URL');
});

test('Needs you counts "not published yet" only for a resource taken on; "Not published" counts every one', async () => {
  await env();
  const sv = await import('/static/next/start-view.js');
  const notPub = (taken) => card('up_to_date', { needs_attention: taken, not_published: true, published: false,
    needs_you: [{ count: null, words: 'not published yet', counts: taken, not_published: true, link: link('repo', 'x', 'publish') }] });
  assert.equal(sv.cardState(notPub(true)), 'needs', 'investigating, using or tracking: in Needs you');
  assert.equal(sv.cardState(notPub(false)), 'up_to_date', 'undecided: a plain line on the card, not Needs you');
  const items = [['a', notPub(true)], ['b', notPub(false)], ['c', notPub(false)], ['d', DONE]]
    .map(([slug, d]) => ({ key: slug, head: head('repo', slug, { disposition: 'undecided' }), state: sv.cardState(d), facts: sv.cardFacts(d) }));
  const a = sv.arrange(items, { ...sv.DEFAULT_FILTERS, state: 'all' });
  assert.equal(a.counts.state.needs, 1);
  assert.equal(a.counts.state.not_published, 3, 'its own count, whatever the disposition');
  const only = sv.arrange(items, { ...sv.DEFAULT_FILTERS, state: 'not_published' });
  assert.deepEqual([...only.needs, ...only.rest].map((x) => x.key).sort(), ['a', 'b', 'c']);
});

test('the Not published and Stale chips sit beside Needs you, and a stale card offers its fix', async () => {
  const stale = card('survey_again', { needs_attention: false, not_published: false, published: true,
    stale: { stale: true, fix: 'survey', why: 'surveyed 45 days ago', limit_days: 30, source_words: '' },
    button: { state: 'survey_again', words: 'Survey again', enabled: true, in_flight: false, run: 'repo_scouting_scan' } });
  const reimport = card('reimport', { needs_attention: false, not_published: false, published: true,
    stale: { stale: true, fix: 'import', why: 'the source changed 2026-12-01, after the last import 2026-11-01', source_words: '' },
    button: { state: 'reimport', words: 'Re-import', enabled: false, in_flight: false, run: null,
      why: 'This dataset was not imported from a portal, so there is no portal to re-import it from. Open it in the workbench.' } });
  const list = { cards: [head('repo', 'demo', { disposition: 'undecided' }), head('open_data', 'rain', { disposition: 'undecided' }),
    head('repo', 'ok', { disposition: 'undecided' })], unread: [], unread_words: [], scope_words: 'x' };
  const { host, calls } = await mount({ list, cards: { 'repo/demo': stale, 'open_data/rain': reimport, 'repo/ok': DONE }, filters: { state: 'all' } });
  const chips = [...host.querySelectorAll('[data-start-state]')].map((b) => b.dataset.startState);
  assert.deepEqual(chips.slice(0, 4), ['all', 'needs', 'not_published', 'stale']);
  assert.equal(text(host.querySelector('[data-start-state="stale"]')), 'Stale 2', 'one card, one count');
  // W2b H-1/H-4: stale is the one reason line, and its age is said there once (the head does not say it again).
  assert.match(text(cardOf(host, 'repo/demo').querySelector('[data-start-reason="stale"]')), /^stale: surveyed 45 days ago/);
  assert.equal(cardOf(host, 'repo/demo').querySelector('[data-start-dates]').hidden, true);
  const off = cardOf(host, 'open_data/rain').querySelector('[data-start-button]');
  assert.equal(off.disabled, false, 'not a silent disabled button');
  assert.equal(text(off), 'Open it in the workbench');
  assert.match(text(cardOf(host, 'open_data/rain').querySelector('[data-start-why]')), /no portal to re-import it from/, 'its reason as text');
  cardOf(host, 'repo/demo').querySelector('[data-start-button]').click();
  await tick();
  assert.ok(calls.some((c) => c.method === 'POST' && /\/api\/projects\/demo\/scouting-scan$/.test(c.url)), 'Survey again is the same press');
});

test('Re-import runs the existing one-dataset re-read from its portal', async () => {
  await env();
  const calls = backend({ list: { cards: [], unread: [], unread_words: [], scope_words: 'x' } });
  const sv = await import('/static/next/start-view.js');
  await sv.runOverview('open_data', 'rain', () => {}, 'open_data_reimport');
  assert.ok(calls.some((c) => c.method === 'POST' && /\/api\/open-data\/datasets\/rain\/analyses\/external_data_scout\/run\?pressed_on=Resource%20Explorer%20Home$/.test(c.url)));
});

test('counts say what they are out of, and the header and "All" use one total', async () => {
  await env();
  const sv = await import('/static/next/start-view.js');
  assert.equal(sv.countWords(12, 12), '12', 'nothing narrowing: the plain count');
  assert.equal(sv.countWords(1, 12), '1 of 12');
  const dbs = Array.from({ length: 12 }, (_, i) => ({ key: `d${i}`, state: 'up_to_date', facts: {},
    head: head('db', `d${i}`, { disposition: i === 0 ? 'abandoned' : 'undecided' }) }));
  const gone = { key: 'g', state: 'up_to_date', facts: {}, head: head('repo', 'g', { disposition: 'ignored' }) };
  const items = [...dbs, gone];
  const a = sv.arrange(items, { ...sv.DEFAULT_FILTERS, state: 'all', disp: ['abandoned'] });
  assert.equal(sv.countWords(a.counts.kind.db, a.of.kind.db), '1 of 12', 'walk 2: Databases reads "1 of 12" under a narrowing filter');
  const d = sv.arrange(items, { ...sv.DEFAULT_FILTERS, state: 'all' });
  assert.equal(sv.headerWords(d, { ...sv.DEFAULT_FILTERS, state: 'all' }), '11 of 13 resources (2 hidden)');
  assert.equal(sv.countWords(d.counts.state.all, d.of.state.all), '11 of 13', '"All" counts out of the same total as the header');
});

test('the search box has room for its whole placeholder and grows with the window', async () => {
  await env();
  const sv = await import('/static/next/start-view.js');
  const box = /<input type="search" data-start-search[^>]*>/.exec(sv.controlsHtml(sv.DEFAULT_FILTERS))[0];
  const placeholder = /placeholder="([^"]+)"/.exec(box)[1];
  const minCh = Number(/min-width: (\d+)ch/.exec(box)[1]);
  assert.ok(minCh >= placeholder.length + 2, `${minCh}ch holds "${placeholder}"`);
  assert.match(box, /flex: 1 1 /, 'it grows with the bar');
});

// ── Part 1: getting back ────────────────────────────────────────────────────────────────────────────────────────

/** The whole app on Start, with the page shell, a list of two repositories and their cards. */
async function appOnStart(search) {
  const { document, window } = await env(search);
  const list = { cards: [head('repo', 'demo', { disposition: 'undecided' }), head('repo', 'zeta', { disposition: 'undecided' })],
    unread: [], unread_words: [], scope_words: 'x' };
  backend({ list, cards: { 'repo/demo': DONE, 'repo/zeta': DONE } });
  const api = await import('/static/re-api.js');
  api.clearCache();
  const app = await import('/static/next/app.js');
  Object.assign(app.state, { resourceType: 'repo', selectedSlug: null, stage: 'scouting', subTab: 'questions', workListSlug: null,
    projects: [{ slug: 'demo', display_name: 'demo' }, { slug: 'zeta', display_name: 'zeta' }], databases: [], databasesLoaded: true,
    filesystems: [], filesystemsLoaded: true, groups: [], selected: new Set() });
  await shell(document);
  app.readUrl();
  app.installHistory(window);
  await app.showStart();
  await tick(80);
  return { document, window, app };
}
const popped = (window) => new Promise((r) => window.addEventListener('popstate', () => r(), { once: true }));

test('Back from a card returns to Start with its filters and scroll; Forward returns to the workbench', async () => {
  const { document, window, app } = await appOnStart('?view=start&state=all&order=name');
  const startUrl = window.location.search;
  assert.equal(startUrl, '?view=start&state=all&order=name');
  const before = window.history.length;
  document.getElementById('content').scrollTop = 120;
  await app.openFromStart({ type: 'repo', resource: 'demo', stage: 'curate' });
  assert.equal(app.state.view, '');
  assert.equal(window.history.length, before + 1, 'opening a card is a new history entry');
  assert.equal(window.history.state.fromStart, true);
  assert.match(window.location.search, /resource=demo/);
  assert.ok(document.getElementById('back-to-start'), '"← Home" shows on a workbench reached from Resource Explorer Home');

  let wait = popped(window);
  window.history.back();
  await wait;
  await tick(120);
  assert.equal(app.state.view, 'start', 'Back lands on Start');
  assert.equal(window.location.search, startUrl, 'with the same filters and order');
  assert.deepEqual(app.state.startFilters, { kind: 'all', state: 'all', disp: null, q: '', order: 'name', layout: 'list' });
  assert.equal(document.getElementById('content').scrollTop, 120, 'and scrolled where it was');
  assert.ok(document.querySelector('[data-start-card="repo/demo"]'));

  wait = popped(window);
  window.history.forward();
  await wait;
  await tick(120);
  assert.equal(app.state.view, '', 'Forward returns to the workbench');
  assert.equal(app.state.selectedSlug, 'demo');
  assert.equal(app.state.stage, 'curate');
});

test('changes within one view replace the entry; only moving between Start and the workbench adds one', async () => {
  const { document, window, app } = await appOnStart('?view=start&state=all');
  const before = window.history.length;
  document.querySelector('[data-start-kind-tab="repo"]').click();
  document.querySelector('[data-start-state="up_to_date"]').click();
  await tick();
  assert.equal(window.history.length, before, 'filters do not flood Back');
  assert.match(window.location.search, /kind=repo/);
  await app.openFromStart({ type: 'repo', resource: 'demo' });
  app.openCurate({ tab: 'curate_describe' });
  await tick(60);
  assert.equal(window.history.length, before + 1, 'a stage change in the workbench does not add one');
  assert.equal(window.history.state.fromStart, true, 'and keeps the way back');
  await app.showStart();                                    // the header's Start link
  assert.equal(window.history.length, before + 2);
  assert.equal(window.history.state.fromStart, false);
  await app.openFromStart({ type: 'repo', resource: 'demo' });   // leave Start: its timers stop with it
});

test('"← Start" goes Back to Start as it was', async () => {
  const { document, window, app } = await appOnStart('?view=start&state=all&order=name');
  await app.openFromStart({ type: 'repo', resource: 'demo' });
  const wait = popped(window);
  document.getElementById('back-to-start').click();
  await wait;
  await tick(120);
  assert.equal(app.state.view, 'start');
  assert.equal(window.location.search, '?view=start&state=all&order=name');
  await app.openFromStart({ type: 'repo', resource: 'demo' });   // leave Start: its timers stop with it
});

test('the Start button sits at the right of the top bar, just left of Activity, drawn as a button a size up', async () => {
  const { readFileSync } = await import('node:fs');
  const html = readFileSync(new URL('../../resource_explorer/web/static/next/index.html', import.meta.url), 'utf8');
  const start = html.indexOf('id="start-open-btn"');
  const activity = html.indexOf('id="activity-open-btn"');
  const right = html.lastIndexOf('class="ml-auto', start);
  assert.ok(start > 0 && activity > start, 'Start comes just before Activity');
  assert.ok(right > html.indexOf('Resource Explorer</span>'), 'in the right-hand group, not beside the title');
  assert.equal(html.slice(start, activity).split('<button').length - 1, 1, 'nothing between them but Activity\'s own tag');
  const tag = html.slice(start, activity);
  assert.doesNotMatch(tag, /underline/, 'a button, not an underlined word');
  assert.match(tag, /rounded-sm border /);
  assert.match(tag, /text-subtab/, 'bigger than the bar\'s 12px text');
});

test('open data gets a disposition from its page, through the same store as the other kinds', async () => {
  const { document } = await env();
  const calls = backend({ list: { cards: [], unread: [], unread_words: [], scope_words: 'x' } });
  const app = await import('/static/next/app.js');
  await shell(document);
  app.state.openData = [{ slug: 'rain', title: 'Rain', disposition: 'undecided' }];
  const slot = document.createElement('div');
  document.body.appendChild(slot);
  app.mountOpenDataDisposition(slot, 'rain');
  const on = slot.querySelector('[data-disp="undecided"]');
  assert.match(on.className, /border-accent /, 'a dataset nobody has decided on shows as undecided');
  slot.querySelector('[data-disp="investigating"]').click();
  await tick();
  assert.ok(calls.some((c) => c.method === 'POST' && /\/api\/discovery\/disposition\/open_data\/rain$/.test(c.url)));
  assert.equal(app.state.openData[0].disposition, 'investigating');
  const { openDataRowsHtml } = await import('/static/next/open-data-kind.js');
  assert.match(openDataRowsHtml(app.state.openData, true, ''), /data-od-disposition-word>investigating</, 'the sidebar row says it');
});

test('an open data import time that could not be read says so, never "not imported"', async () => {
  await env();
  const sv = await import('/static/next/start-view.js');
  assert.equal(sv.importedWords({ kind: 'open_data', imported_at: null, import_unread: true }), 'import time could not be read');
  assert.equal(sv.importedWords({ kind: 'open_data', imported_at: null }), 'not imported');
  assert.match(sv.importedWords({ kind: 'open_data', imported_at: '2026-12-01T00:00:00Z' }), /^imported /);
});

test('the Ask rail starts closed at 1100px and below, where it would cover the page', async () => {
  const { window } = await env('');
  const app = await import('/static/next/app.js');
  const at = (w) => { window.matchMedia = (q) => ({ matches: w <= Number((q.match(/max-width:\s*(\d+)px/) || [])[1]),
    addEventListener() {}, removeEventListener() {} }); return app.railCrowdsPage(); };
  assert.equal(app.RAIL_CROWDS_AT, 1100);
  assert.equal(at(900), true);
  assert.equal(at(1100), true);
  assert.equal(at(1101), false);
  assert.equal(at(1400), false);
});

test('a repaint of the shell keeps Start: no card is read again', async () => {
  const { host, calls, ctl } = await mount({ list: { cards: [head('repo', 'demo')], unread: [], unread_words: [], scope_words: 'x' },
    cards: { 'repo/demo': REPO_NEW } });
  const reads = () => calls.filter((c) => /\/api\/start/.test(c.url)).length;
  const before = reads();
  assert.equal(ctl.reuse(host, { investigation: '', filters: { state: 'all' } }), true);
  await tick(40);
  assert.equal(reads(), before, 'nothing read again');
  assert.ok(cardOf(host, 'repo/demo'), 'the card is still there');
  assert.equal(ctl.reuse(host, { investigation: 'inv-1', filters: {} }), false, 'another investigation mounts afresh');
});

test('an open dataset\'s "not published yet" link finds its publish block', async () => {
  const { document } = await env('');
  const { scrollToSection } = await import('/static/next/start-view.js');
  const page = document.createElement('div');
  page.innerHTML = '<div data-od-publish></div>';
  document.body.appendChild(page);
  assert.equal(await scrollToSection(document, 'publish', { tries: 1, intervalMs: 0 }), true);
});

test('the card says "last activity", what it counts, not "last looked at"', async () => {
  await env('');
  const { START_WORDS } = await import('/static/next/start-view.js');
  assert.equal(START_WORDS.lookedAt(''), 'no activity yet');
  assert.match(START_WORDS.lookedAt('2026-12-01T10:00:00Z'), /^last activity /);
});

test('a count kept from an older survey says when it was counted', async () => {
  await env('');
  const { numberHtml } = await import('/static/next/start-view.js');
  const host = document.createElement('div');
  host.innerHTML = numberHtml({ label: 'files', label_one: 'file', value: 12, state: 'counted', words: '12', as_of: '2026-12-01T10:00:00' });
  assert.equal(text(host.querySelector('[data-start-as-of]')), '(counted 2026-12-01)');
  host.innerHTML = numberHtml({ label: 'files', label_one: 'file', value: 12, state: 'counted', words: '12' });
  assert.equal(host.querySelector('[data-start-as-of]'), null, 'a count from the newest survey needs no date');
  host.innerHTML = numberHtml({ label: 'files', label_one: 'file', value: 12, state: 'counted', words: '12', as_of: '2026-12-01T10:00:00' });
  assert.match(host.firstElementChild.title, /earlier survey/);
});

test('every Start hover line is short and also the accessible description', async () => {
  await env('');
  const sv = await import('/static/next/start-view.js');
  const words = (t) => t.trim().split(/\s+/).length;
  for (const [name, table] of [['BUTTON_HELP', sv.BUTTON_HELP], ['LINE_HELP', sv.LINE_HELP], ['NUMBER_HELP', sv.NUMBER_HELP], ['STATE_HELP', sv.STATE_HELP]]) {
    for (const [k, t] of Object.entries(table)) assert.ok(words(t) <= 12, `${name}.${k} is ${words(t)} words`);
  }
  assert.ok(words(sv.DISPOSITION_HELP) <= 12, `DISPOSITION_HELP is ${words(sv.DISPOSITION_HELP)} words`);
  const host = document.createElement('div');
  for (const state of ['overview', 'review', 'publish', 'up_to_date', 'survey_again', 'match', 'reimport']) {
    host.innerHTML = sv.buttonHtml({ state, words: 'x', enabled: state !== 'up_to_date', run: 'r' });
    const b = host.querySelector(state === 'up_to_date' ? '[data-start-up-to-date]' : 'button');   // W2b H-3: a state, not a button
    assert.equal(b.title, sv.BUTTON_HELP[state], state);
    assert.equal(b.getAttribute('aria-description'), b.title, state);
  }
  // Never promises Egeria is untouched: an Egeria-led file system's overview starts Egeria's own Folder Survey.
  assert.doesNotMatch(sv.BUTTON_HELP.overview, /Egeria/);
  assert.match(sv.BUTTON_HELP.publish, /^Opens Publish, where you send/);
  host.innerHTML = sv.numberHtml({ label: 'files', state: 'not_counted_yet', words: 'not counted yet' });
  assert.equal(host.firstElementChild.title, sv.NUMBER_HELP.not_counted_yet);
});

test('a card title is bigger and bold (the project owner, 2026-12-08, and again 2026-12-14)', async () => {
  const { host } = await mount({ list: { cards: [head('repo', 'demo')], unread: [], unread_words: [], scope_words: 'x' },
    cards: { 'repo/demo': REPO_NEW } });
  const name = cardOf(host, 'repo/demo').querySelector('[data-start-name]');
  // 14px (sub-tab) -> 17px (question) on 2026-12-08 -> 19px (card-title) in the accent ink on 2026-12-14.
  assert.ok(name.classList.contains('text-card-title') && name.classList.contains('text-accent-ink'));
  assert.ok(name.classList.contains('font-bold'));
  assert.ok(!name.classList.contains('text-subtab') && !name.classList.contains('font-semibold'));
});

// The project owner's naming (2026-12-14, "Go with Home"): the header button says Home, beside "Resource Explorer";
// headings, help and messages say "Resource Explorer Home". The view's id, `?view=start` and /api/start stay, so
// every old link still opens it (the readUrl test above).
test('the view is called Home: the header button, its help and the page heading', async () => {
  const { readFile } = await import('node:fs/promises');
  const html = await readFile(new URL('../../resource_explorer/web/static/next/index.html', import.meta.url), 'utf8');
  const btn = html.match(/<button id="start-open-btn"[\s\S]*?<\/button>/)[0];
  assert.match(btn, />Home<\/button>$/);
  assert.match(btn, /title="Resource Explorer Home: every resource in scope, and what needs you"/);
  await env();
  const { START_WORDS } = await import('/static/next/start-view.js');
  assert.equal(START_WORDS.title, 'Resource Explorer Home');
  assert.equal((await import('/static/next/start-view.js')).startRequested('?view=start'), true, 'old links still open it');
});
