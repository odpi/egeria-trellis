/** Behavior: W2b part 5, Curate Publish table and wording (F-5, F-8, F-10, K-2, K-3). SYNTHETIC data only.
 *
 *  Real start-view.js, ui-cards.js and publish.js against a jsdom DOM; only fetch is stubbed.
 *  - K-2/K-3: a card whose press runs the walk first names it "Detail every file" and says its cost beside the press;
 *  - F-8: the "need you" tile says "nothing needs you" in words, never "∅ 0";
 *  - F-10: a file system with no survey report says its folder is cataloged and no report is published yet.
 *  (The Publish table's rows and the scope box have their own tests: curate-publish-table, native-stalled-actions.)
 */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { makeDomEnvironment, ensureLoaderRegistered } from './dom-harness.mjs';

const tick = (ms = 30) => new Promise((r) => setTimeout(r, ms));
const text = (el) => el.textContent.replace(/\s+/g, ' ').trim();

const head = (kind, slug) => ({ kind, slug, name: slug, owner: null, owner_words: 'no owner recorded', last_looked_at: null,
  described: true, disposition: 'investigating', workbench: { type: kind, resource: slug } });
const card = (kind, slug, extra = {}) => ({ kind, slug, status: [], status_words: '', numbers: [], needs_you: [],
  in_flight: false, in_flight_words: '', last_activity_at: null, published: true, stale: { stale: false },
  button: { state: 'up_to_date', words: 'Up to date', enabled: false, in_flight: false }, ...extra });

const COST = 'Detail every file reads names, sizes and times: about 12 minutes, as its last run here';
const CARDS = {
  'filesystem/chain': card('filesystem', 'chain', { needs_attention: true,
    numbers: [{ label: 'kinds of data found', state: 'not_matched', value: null, words: 'not matched' }],
    button: { state: 'match', words: 'Detail every file, then Profile data files, then Match data classes · 3 steps', enabled: true,
      in_flight: false, run: 'filesystem_match', prerequisites: true, reads: COST, steps: [] } }),
  'filesystem/plain': card('filesystem', 'plain', { needs_attention: true,
    button: { state: 'match', words: 'Match data classes', enabled: true, in_flight: false, run: 'filesystem_match', steps: [] } }),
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

test('K-2/K-3: the walk a chain adds is named as the workbench names it, and its cost sits beside the one press', async () => {
  const { host } = await mount();
  const press = cardOf(host, 'filesystem/chain').querySelector('[data-start-press]');
  assert.match(text(press.querySelector('button')), /^Detail every file, then Profile data files/);
  assert.doesNotMatch(text(press), /Measure beside/);
  const cost = press.querySelector('[data-start-press-cost]');
  assert.equal(text(cost.querySelector('summary')), 'what this reads');
  assert.equal(cost.open, false, 'the cost is one press away, not a paragraph on the row');
  assert.equal(text(cost.querySelector('[data-start-press-reads]')), COST);
  assert.equal(press.querySelectorAll('button').length, 1, 'the cost is words, not a second press');
  assert.equal(cardOf(host, 'filesystem/plain').querySelector('[data-start-press-cost]'), null, 'a press that runs nothing first has no cost line');
});

test('F-8: the need-you tile says "nothing needs you" in words; other zero tiles keep their glyph', async () => {
  await env();
  const { tileHtml } = await import('/static/next/ui-cards.js');
  const { document } = makeDomEnvironment();
  const host = document.createElement('div');
  host.innerHTML = tileHtml({ key: 'need_you', label: 'need you', opens: 'need_you', state: 'zero', figure: '0', zeroWords: 'nothing needs you' });
  assert.equal(text(host.querySelector('[data-tile-figure]')), 'nothing needs you');
  assert.doesNotMatch(text(host), /∅/);
  host.innerHTML = tileHtml({ key: 'x', label: 'x', opens: 'x', state: 'zero', figure: '0' });
  assert.match(text(host.querySelector('[data-tile-figure]')), /0$/);
});

test('F-10: a file system with no survey report says its folder is cataloged and no report is published yet', async () => {
  await env();
  const { noReportsWords, FS_NO_REPORTS_WORDS } = await import('/static/next/stages/publish.js');
  assert.equal(noReportsWords('filesystem'), FS_NO_REPORTS_WORDS);
  assert.match(FS_NO_REPORTS_WORDS, /^The folder is cataloged in Egeria; no survey report is published on it yet\.$/);
  assert.equal(noReportsWords('database'), 'Egeria holds no survey reports on this asset.');
});
