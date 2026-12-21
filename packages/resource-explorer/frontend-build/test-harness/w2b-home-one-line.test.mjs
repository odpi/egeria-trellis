/** Behavior: W2b part 1, Home: one line, one press (findings H-1 to H-11, K-4, K-5, K-8). SYNTHETIC data only.
 *
 *  Real start-view.js against a jsdom DOM; only fetch is stubbed.
 *  - List is the default view; a person who chose Cards keeps it;
 *  - each resource says in ONE line why it needs you (a fixed order: failed > stale > not matched > not published > no
 *    description), with "+N more", and has exactly ONE primary press; the rest is behind "more";
 *  - "Up to date" is a state, never a button; a stale resource's press is never Publish;
 *  - "no owner recorded" is said once for the page; the kind and disposition filters are folded; a chip's hidden
 *    resources are said in words;
 *  - a long press label wraps inside its column (no nowrap, no shrink-0).
 */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { makeDomEnvironment, ensureLoaderRegistered } from './dom-harness.mjs';

const tick = (ms = 30) => new Promise((r) => setTimeout(r, ms));
const text = (el) => el.textContent.replace(/\s+/g, ' ').trim();

const head = (kind, slug, extra = {}) => ({ kind, slug, name: slug, owner: null, owner_words: 'no owner recorded', last_looked_at: null,
  described: true, disposition: 'investigating', workbench: { type: kind, resource: slug }, ...extra });
const num = (label, state, value = null) => ({ label, state, value, words: state === 'counted' ? String(value) : state.replace(/_/g, ' ') });
const link = (kind, slug, section) => ({ type: kind, resource: slug, stage: 'curate', tab: 'curate_describe', section });
const card = (kind, slug, extra = {}) => ({ kind, slug, status: [], status_words: '', numbers: [num('files', 'counted', 3)], needs_you: [],
  in_flight: false, in_flight_words: '', last_activity_at: null, published: true, stale: { stale: false },
  button: { state: 'up_to_date', words: 'Up to date', enabled: false, in_flight: false }, ...extra });

// The longest press label seen on the walk (K-4), on a failure card (K-5).
const LONG = "Measure beside Egeria's survey (with narrative heads), then Profile data files, then Match data classes · 3 steps";
const CARDS = {
  'filesystem/failed': card('filesystem', 'failed', {
    last_run_failed: 'refused · the mount cannot be reached', needs_attention: true,
    last_run_problem: { line: 'Profile data files did not finish', why: 'the mount cannot be reached',
      action: { kind: 'open', words: 'Open where it ran', link: { type: 'filesystem', resource: 'failed', stage: 'analysis' } } },
    stale: { stale: true, why: 'surveyed 45 days ago', limit_days: 30 },
    button: { state: 'match', words: LONG, enabled: true, in_flight: false, run: 'filesystem_match', prerequisites: true, steps: [] } }),
  'db/stale': card('db', 'stale', {
    stale: { stale: true, fix: 'survey', why: 'surveyed 45 days ago', limit_days: 30 }, needs_attention: true,
    needs_you: [{ count: null, words: 'not published yet', not_published: true, counts: true, link: link('db', 'stale', 'publish') },
      { count: null, words: 'no description yet', counts: true, link: link('db', 'stale', 'description') }],
    button: { state: 'survey_again', words: 'Survey again', enabled: true, in_flight: false, run: 'database_scouting', steps: [] } }),
  'repo/fresh': card('repo', 'fresh'),
  'filesystem/unmatched': card('filesystem', 'unmatched', { needs_attention: true,
    numbers: [num('files', 'counted', 9), num('kinds of data found', 'not_matched')],
    needs_you: [{ count: null, words: 'not published yet', not_published: true, counts: true, link: link('filesystem', 'unmatched', 'publish') }],
    button: { state: 'match', words: 'Match data classes', enabled: true, in_flight: false, run: 'filesystem_match', steps: [{ label: 'Match' }] } }),
};
const LIST = { cards: Object.keys(CARDS).map((k) => head(...k.split('/'))), unread: [], unread_words: [], scope_words: 'x' };

async function env() {
  delete globalThis.localStorage;
  const { document, window } = makeDomEnvironment();
  Object.defineProperty(globalThis, 'localStorage', { value: window.localStorage, configurable: true, writable: true });
  ensureLoaderRegistered();
  globalThis.location = window.location; globalThis.history = window.history; globalThis.getComputedStyle = window.getComputedStyle.bind(window);
  window.history.replaceState(null, '', '/next/');
  globalThis.fetch = async (url) => {
    const u = String(url);
    const ok = (b) => ({ ok: true, status: 200, json: async () => b });
    if (/\/api\/start(\?|$)/.test(u)) return ok(LIST);
    const m = u.match(/\/api\/start\/([\w-]+)\/([\w-]+)$/);
    return ok(m ? CARDS[`${m[1]}/${m[2]}`] : {});
  };
  return { document, window };
}

async function mount(filters = { state: 'all' }) {
  const { document, window } = await env();
  (await import('/static/re-api.js')).clearCache();
  const sv = await import('/static/next/start-view.js');
  const host = document.createElement('div');
  document.body.appendChild(host);
  const ctl = sv.mountStart(host, { flightMs: 0, listMs: 0, filters: sv.filtersFromSearch(`?${new URLSearchParams(filters)}`) });
  await ctl.ready;
  await tick(60);
  return { host, sv, ctl, window };
}
const cardOf = (host, key) => host.querySelector(`[data-start-card="${key}"]`);

test('Home renders List by default; a person who chose Cards keeps it', async () => {
  const { host, ctl, sv } = await mount();
  assert.equal(sv.DEFAULT_FILTERS.layout, 'list');
  assert.ok([...host.querySelectorAll('[data-start-card]')].every((c) => c.dataset.startLayout === 'list'));
  ctl.setFilters({ layout: 'cards' });
  assert.equal(globalThis.localStorage.getItem(sv.LAYOUT_KEY), 'cards');
  assert.equal(sv.filtersFromSearch('?view=start').layout, 'cards', 'the choice is kept for the next visit');
  assert.equal(sv.filtersFromSearch('?view=start&layout=list').layout, 'list', 'a link that names a layout still wins');
});

test('every resource row has exactly one primary press, and no button reads "Up to date"', async () => {
  const { host } = await mount();
  for (const el of host.querySelectorAll('[data-start-card]')) {
    const press = el.querySelector('[data-start-press]');
    assert.ok(press, el.dataset.startCard);
    assert.equal(press.querySelectorAll('button, [data-start-up-to-date]').length, 1, `${el.dataset.startCard}: one press`);
    assert.ok(![...el.querySelectorAll('button')].some((b) => /up to date/i.test(text(b))), 'a state, never a button');
  }
  assert.equal(text(cardOf(host, 'repo/fresh').querySelector('[data-start-press]')), '✓ Up to date');
  assert.equal(cardOf(host, 'repo/fresh').querySelector('[data-start-reason]'), null, 'nothing needs you: no reason line');
});

test('one reason line, in the fixed order, with "+N more"; the rest is behind "more"', async () => {
  const { host } = await mount();
  const reason = (k) => cardOf(host, k).querySelector('[data-start-reason]');
  // failed > stale: the failure is the line, and the press is the next action (K-5), never said twice.
  assert.equal(reason('filesystem/failed').dataset.startReason, 'failed');
  assert.equal(text(reason('filesystem/failed')), 'Profile data files did not finish +2 more');
  assert.equal(cardOf(host, 'filesystem/failed').querySelector('[data-start-next]'), null);
  const fold = cardOf(host, 'filesystem/failed').querySelector('details[data-start-more]');
  assert.ok(fold && !fold.open, '"more" is closed until asked');
  assert.ok(fold.querySelector('[data-start-why-more]') && fold.querySelector('[data-start-problem-open]'), '"Why?" and "Open where it ran" are in the fold');
  // W2c H6: the workbench is a small link under the press, not in the fold.
  assert.ok(!fold.querySelector('[data-start-open]') && cardOf(host, 'filesystem/failed').querySelector('[data-start-press-links] [data-start-open]'));
  // stale > not published > no description.
  assert.equal(text(reason('db/stale')), 'stale: surveyed 45 days ago +2 more');
  // not matched > not published.
  assert.equal(text(reason('filesystem/unmatched')), 'data classes not matched yet +1 more');
  const sv = await import('/static/next/start-view.js');
  assert.deepEqual(sv.cardReasons(CARDS['db/stale']).map((r) => r.kind), ['stale', 'not_published', 'no_description']);
});

test('a stale resource\'s press is its re-survey, never Publish; its age is said once', async () => {
  const { host } = await mount();
  const el = cardOf(host, 'db/stale');
  assert.equal(text(el.querySelector('[data-start-press] button')), 'Survey again');
  assert.ok(![...el.querySelectorAll('[data-start-press] button')].some((b) => /publish/i.test(text(b))));
  assert.equal(el.querySelector('[data-start-stale]'), null, 'not said again in the fold');
  assert.equal(el.querySelector('[data-start-dates]').hidden, true, 'nor in the head');
});

test('a long press label wraps inside its column in both views (K-4)', async () => {
  for (const layout of ['list', 'cards']) {
    const { host } = await mount({ state: 'all', layout });
    const b = cardOf(host, 'filesystem/failed').querySelector('[data-start-press] button');
    assert.equal(text(b), LONG);
    for (const cls of ['whitespace-normal', 'break-words', 'max-w-full']) assert.ok(b.classList.contains(cls), `${layout}: ${cls}`);
    assert.ok(!b.classList.contains('shrink-0') && !b.classList.contains('whitespace-nowrap'), layout);
  }
});

test('"no owner recorded" is said once for the page, not on each card (H-7)', async () => {
  const { host } = await mount();
  assert.equal(text(host.querySelector('[data-start-owner-note]')), 'No resource has an owner recorded.');
  assert.ok(![...host.querySelectorAll('[data-start-what]')].some((e) => /owner/.test(text(e))));
  const sv = await import('/static/next/start-view.js');
  assert.match(sv.cardHeadHtml(head('open_data', 'rain', { owner: 'erin', owner_words: 'imported by erin' })), /imported by erin/);
});

test('the bar is one row of state chips; kind and disposition are folded; hidden resources are said (H-8)', async () => {
  const { host, ctl } = await mount({ state: 'needs' });
  const fold = host.querySelector('details[data-start-more-filters]');
  assert.ok(fold && !fold.open, 'folded while at their defaults');
  assert.ok(fold.querySelector('[data-start-kind-tab="all"]') && fold.querySelector('[data-start-disps]'));
  assert.equal(text(fold.querySelector('[data-start-kind-tab="all"]')).replace(/\s+\d.*$/, ''), 'All kinds', 'says what it counts');
  assert.equal(host.querySelector('[data-start-chips-host] [data-start-disps]'), null);
  ctl.setFilters({ kind: 'db' });
  const needs = host.querySelector('[data-start-state="needs"]');
  assert.equal(text(needs), 'Needs you 1 · 2 hidden', 'the others are named as hidden, never a bare "1 of 3"');
  assert.match(needs.title, /hidden by the kind, disposition or search filters/);
  assert.equal(text(host.querySelector('[data-start-more-filters-said]')), 'databases');
});
