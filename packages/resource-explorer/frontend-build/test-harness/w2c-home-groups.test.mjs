/** Behavior: W2c H4. Home's "Needs you" is grouped by what to do, and one press can start a whole group. SYNTHETIC data only. */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { makeDomEnvironment, ensureLoaderRegistered } from './dom-harness.mjs';

const text = (el) => (el ? el.textContent.replace(/\s+/g, ' ').trim() : null);
const tick = (ms = 0) => new Promise((r) => setTimeout(r, ms));
const until = async (f, what) => { for (let i = 0; i < 400; i += 1) { const v = f(); if (v) return v; await tick(10); } throw new Error(`never: ${what}`); };
const PRESS = {
  survey_again: { state: 'survey_again', words: 'Survey again', enabled: true, run: 'repo_scouting_scan' },
  publish: { state: 'publish', words: 'Publish', enabled: true, link: { type: 'repo', resource: 'x', section: 'publish' } },
  attend: { state: 'attend', words: 'Add a description', enabled: true, link: { type: 'repo', resource: 'x', section: 'description' } },
};
const card = (slug, press, extra = {}) => ({ kind: 'repo', slug, numbers: [], status: [], needs_you: [], in_flight: false, needs_attention: true,
  published: true, surveyed_at: '2026-10-01T10:00:00Z', stale: { stale: false, counts: false }, button: { ...PRESS[press] }, ...extra });
const plan = (extra = {}) => ({ state: 'survey_again', run: 'repo_scouting_scan', prerequisites: false, may: true, why: '', words: 'about 2 minutes, as its last run here',
  seconds: 120, ask: false, ...extra });

/** A page over `cards` ([slug, press, extra]); `plans` by slug. Each scan ends on its second read, and its card is then up to date. */
async function mount(cards, { plans = {}, refuse = [], fail = [], before = () => {}, needsLeft = [] } = {}) {
  const { document, window } = makeDomEnvironment();
  ensureLoaderRegistered();
  const store = new Map(cards.map(([slug, press, extra]) => [slug, card(slug, press, extra)]));
  const log = [];
  const reads = {};
  let going = 0; let most = 0;
  globalThis.localStorage?.clear?.();
  globalThis.fetch = async (url, opts = {}) => {
    const u = String(url).split('?')[0];
    const ok = (body) => ({ ok: true, status: 200, json: async () => body, text: async () => JSON.stringify(body) });
    if (/\/api\/start$/.test(u)) return ok({ investigation: null, unread_words: [], cards: [...store.values()].map((c) => ({ kind: c.kind, slug: c.slug, name: `Name ${c.slug}`, disposition: 'using', surveyed_at: c.surveyed_at })) });
    let m = u.match(/\/api\/start\/repo\/([\w-]+)\/press$/);
    if (m) { log.push(`plan ${m[1]}`); return ok(plans[m[1]] || plan()); }
    m = u.match(/\/api\/start\/repo\/([\w-]+)$/);
    if (m) { before(m[1], store, log); return ok(store.get(m[1])); }
    m = u.match(/\/api\/projects\/([\w-]+)\/scouting-scan$/);
    if (m) {
      if (refuse.includes(m[1])) { const body = { detail: 'you may not start an action on this resource' }; return { ok: false, status: 403, json: async () => body, text: async () => JSON.stringify(body) }; }
      log.push(`start ${m[1]}`); going += 1; most = Math.max(most, going);
      return ok({ slug: m[1], activity_id: `act-${m[1]}`, run_id: 'r' });
    }
    m = u.match(/\/api\/activity\/act-([\w-]+)$/);
    if (m) {
      reads[m[1]] = (reads[m[1]] || 0) + 1;
      if (reads[m[1]] < 2) return ok({ id: `act-${m[1]}`, status: 'running', summary: 'running', detail: '{}' });
      if (reads[m[1]] === 2) {
        going -= 1; log.push(`end ${m[1]}`);
        if (!fail.includes(m[1]) && !needsLeft.includes(m[1])) store.set(m[1], card(m[1], 'survey_again', { needs_attention: false, button: { state: 'up_to_date', words: 'Up to date', enabled: false } }));
      }
      return ok({ id: `act-${m[1]}`, status: fail.includes(m[1]) ? 'error' : 'ok', summary: fail.includes(m[1]) ? 'the clone failed' : 'done', detail: '{}' });
    }
    return ok([]);
  };
  (await import('/static/re-api.js')).clearCache();
  const sv = await import('/static/next/start-view.js');
  const host = document.createElement('div');
  document.body.replaceChildren(host);
  const ctl = sv.mountStart(host, { flightMs: 0, listMs: 0, watchMs: 0, filters: sv.filtersFromSearch('') });
  await ctl.ready;
  await tick(60);
  const open = async () => {
    host.querySelector('[data-start-group-press="survey_again"]').click();
    const box = await until(() => document.querySelector('[data-start-group-dialog]'), 'the window');
    await until(() => !/reading what it takes/.test(box.textContent), 'every plan read');
    return box;
  };
  return { host, document, window, ctl, sv, log, open, most: () => most, tickOf: (box, slug) => box.querySelector(`[data-start-group-tick="repo/${slug}"]`),
    rowOf: (box, slug) => text(box.querySelector(`[data-start-group-tick="repo/${slug}"]`).closest('li')) };
}
const ended = (host) => until(() => host.querySelector('[data-start-group-close]') && host.querySelector('[data-start-group-run]'), 'the group ended');

test('Needs you is grouped by the press its rows carry, each group with its count and a fold', async () => {
  const { host, ctl } = await mount([['a', 'publish'], ['b', 'survey_again'], ['c', 'survey_again'], ['d', 'attend'], ['e', 'publish'], ['f', 'publish']]);
  const groups = [...host.querySelectorAll('[data-start-section="needs"] [data-start-group]')];
  assert.deepEqual(groups.map((g) => text(g.querySelector('summary'))), ['Survey again · 2', 'Publish · 3', 'Add a description · 1']);
  for (const g of groups) assert.ok([...g.querySelectorAll('[data-start-press]')].every((p) => text(g.querySelector('summary')).startsWith(text(p))), 'heading and presses agree');
  groups[1].open = false;
  groups[1].dispatchEvent(new (host.ownerDocument.defaultView.Event)('toggle'));
  ctl.setFilters({ q: 'name' });
  assert.equal(host.querySelector('[data-start-group="publish"]').open, false, 'a folded group stays folded when the list is drawn again');
  assert.equal(host.querySelector('[data-start-group="survey_again"]').open, true);
});

test('a resource never surveyed has a group of its own, with the words of its press', async () => {
  const { groupItems } = await import('../../resource_explorer/web/static/next/start-groups.js');
  const cards = { new1: { button: { state: 'overview', words: 'Get a quick overview' } }, old: { button: PRESS.survey_again } };
  const groups = groupItems([{ key: 'old' }, { key: 'new1' }], (k) => cards[k]);
  assert.deepEqual(groups.map((g) => [g.id, g.words, g.items.length]), [['overview', 'Get a quick overview', 1], ['survey_again', 'Survey again', 1]]);
});

test('a long group shows its first rows, then all of them', async () => {
  const { host } = await mount(Array.from({ length: 9 }, (_, i) => [`r${i}`, 'publish']));
  const rows = () => host.querySelectorAll('[data-start-group="publish"] [data-start-card]').length;
  assert.equal(rows(), 6);
  host.querySelector('[data-start-show-all="needs:publish"]').click();
  assert.equal(rows(), 9);
});

test('only Survey again and Match have a group press, and only for more than one resource', async () => {
  const { host } = await mount([['a', 'publish'], ['b', 'publish'], ['c', 'survey_again'], ['d', 'attend'], ['e', 'attend']]);
  assert.equal(host.querySelectorAll('[data-start-group-press]').length, 0);
  const { GROUP_PRESSES } = await import('/static/next/start-groups.js');
  assert.deepEqual(Object.keys(GROUP_PRESSES), ['survey_again', 'match']);
});

test('the window lists each with what it takes; one the person may not survey cannot be ticked; a long one is not ticked', async () => {
  const { open, tickOf, rowOf, log, document } = await mount([['a', 'survey_again'], ['b', 'survey_again'], ['c', 'survey_again'], ['d', 'survey_again']],
    { plans: { b: plan({ may: false, why: 'you may not start an action on this resource', words: '' }), c: plan({ ask: true, seconds: 3600, words: 'about 60 minutes, as its last run here' }),
      d: plan({ seconds: null, words: 'not measured yet' }) } });
  const box = await open();
  assert.match(rowOf(box, 'a'), /^Name a about 2 minutes, as its last run here$/);
  assert.equal(tickOf(box, 'a').checked, true);
  assert.deepEqual([tickOf(box, 'b').disabled, tickOf(box, 'b').checked], [true, false]);
  assert.match(rowOf(box, 'b'), /may not start/);
  assert.deepEqual([tickOf(box, 'c').disabled, tickOf(box, 'c').checked], [false, false]);
  assert.match(rowOf(box, 'c'), /about 60 minutes.*not ticked/);
  assert.equal(text(box.querySelector('[data-start-group-total]')), 'About 2 minutes for the 1 that could be timed; 1 not timed yet.');
  assert.equal(text(box.querySelector('[data-start-group-go]')), 'Survey again: start 2');
  box.querySelector('[data-start-group-cancel]').click();
  await tick(30);
  assert.equal(document.querySelector('[data-start-group-dialog]'), null);
  assert.ok(!log.some((l) => l.startsWith('start')), 'nothing starts until confirmed');
});

test('the chosen ones run one at a time, each to its end, and the page says what it did', async () => {
  const { open, tickOf, host, log, most } = await mount([['a', 'survey_again'], ['b', 'survey_again'], ['c', 'survey_again'], ['d', 'survey_again']], { refuse: ['b'], fail: ['c'] });
  const box = await open();
  tickOf(box, 'd').click();
  box.querySelector('[data-start-group-go]').click();
  await until(() => /Survey again: 1 of 3 · Name a/.test(text(host.querySelector('[data-start-group-said]')) || ''), 'progress');
  const strip = await ended(host);
  assert.deepEqual(log.filter((l) => /^(start|end)/.test(l)), ['start a', 'end a', 'start c', 'end c'], 'd was not ticked');
  assert.equal(most(), 1);
  assert.equal(text(strip.querySelector('[data-start-group-said]')), 'Survey again: 1 done · 1 failed · 1 skipped');
  assert.match(text(strip.querySelector('[data-start-group-told="skipped"]')), /^Name b: skipped, .*may not start/);
  assert.match(text(strip.querySelector('[data-start-group-told="failed"]')), /^Name c: failed, .*clone failed/);
  strip.querySelector('[data-start-group-close]').click();
  assert.equal(host.querySelector('[data-start-group-run]'), null);
});

test('one that changed since it was chosen is skipped with the reason', async () => {
  let confirmed = false;
  const { open, host, log } = await mount([['a', 'survey_again'], ['b', 'survey_again'], ['c', 'survey_again']], {
    before: (slug, store) => {
      if (!confirmed) return;
      if (slug === 'a') store.set('a', card('a', 'survey_again', { in_flight: true }));
      if (slug === 'b') store.set('b', card('b', 'survey_again', { button: { ...PRESS.survey_again, run: 'repo_read_code_again', reads: 'Downloads the code again.' } }));
    } });
  const box = await open();
  confirmed = true;
  box.querySelector('[data-start-group-go]').click();
  const strip = await ended(host);
  assert.deepEqual(log.filter((l) => l.startsWith('start')), ['start c'], 'a costlier run than the one agreed to is not started');
  assert.match(text(strip), /Name a: skipped, a run is already going/);
  assert.match(text(strip), /Name b: skipped, what it needs has changed/);
});

test('Stop after this one lets the present run end and starts no other', async () => {
  const { open, host, log } = await mount([['a', 'survey_again'], ['b', 'survey_again'], ['c', 'survey_again']]);
  (await open()).querySelector('[data-start-group-go]').click();
  await until(() => log.includes('start a'), 'the first started');
  host.querySelector('[data-start-group-stop]').click();
  const strip = await ended(host);
  assert.deepEqual(log.filter((l) => /^(start|end)/.test(l)), ['start a', 'end a']);
  assert.match(text(strip), /1 done · 2 not started/);
});

test('leaving Home starts none of the ones not started yet', async () => {
  const { open, host, log } = await mount([['a', 'survey_again'], ['b', 'survey_again']]);
  (await open()).querySelector('[data-start-group-go]').click();
  await until(() => log.includes('start a'), 'the first started');
  host.innerHTML = '';
  await until(() => log.includes('end a'), 'the first ended');
  await tick(100);
  assert.ok(!log.includes('start b'));
});

test('when no worker picks a run up, the rest are not started', async () => {
  const { runGroup } = await import('/static/next/start-groups.js');
  const pressed = [];
  const again = { button: { state: 'survey_again', enabled: true, run: 'r' } };
  const r = await runGroup({ words: 'Survey again', total: 2, results: [] }, ['a', 'b'].map((key) => ({ key, plan: { run: 'r', prerequisites: false } })), 'survey_again',
    { alive: () => true, draw: () => {}, name: (k) => k, card: async () => again, press: async (k) => { pressed.push(k); return { failed: 'no worker has picked it up', waiting: true }; } });
  assert.deepEqual([pressed, r.results.length, r.over], [['a'], 1, true]);
});
