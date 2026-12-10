/** Behavior: RE layout L3, "Since the earlier check" in the Layout profiles section (drift between the two newest kept
 *  layout checks, GET /layout-drift).
 *
 *  Real fs-survey.js, fs-layout-profiles.js and re-api.js against a jsdom DOM; only fetch is stubbed. Every path, profile
 *  and reason here is SYNTHETIC.
 *
 *  - which two checks are compared, and the retention, in words;
 *  - per profile: the counts in words, the new, resolved and changed lists (capped, the rest counted);
 *  - every case the route says was not compared is shown in its own words, never as "no change";
 *  - a drift read that fails is said under the result, and the rest of the section is unaffected.
 */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { makeDomEnvironment, ensureLoaderRegistered } from './dom-harness.mjs';

const tick = (ms = 40) => new Promise((r) => setTimeout(r, ms));
const text = (el) => el.textContent.replace(/\s+/g, ' ').trim();

const REACH = { state: 're_only', sentence: 'only Resource Explorer can read this path · checked 2026-12-10', surveyor: 'Resource Explorer', decided: true };
const PROFILES = ['alpha-sweep', 'beta-repo'].map((id) => ({ id, version: '1.0', status: 'stable', applies_to: 'any', declares_conformance: id === 'alpha-sweep',
  words: `A synthetic ${id} layout.`, source: 'shipped', ok: true }));
const DATA = { slug: 'lab', chosen: ['alpha-sweep', 'beta-repo'], available: PROFILES, changed_at: '' };
const VIEW = { state: 'none', reach: REACH, leads: REACH.surveyor, surveyor: '', extensions: { rows: { kept: true, files: 40 }, led_by: 're' },
  file_profiles: null, price: { priced: false, words: 'not priced' }, derived: { steps: [] } };
const RETENTION = 'compares the latest two checks; older ones are not kept';
const f = (path, status = 'unexpected') => ({ path, kind: 'file', status, rule_id: 'R-synthetic', reason: 'synthetic' });

const COMPARED = {
  slug: 'lab', retention: RETENTION, keep_runs: 2, latest_run: '2026-12-02T10:00:00+00:00', earlier_run: '2026-12-01T10:00:00+00:00',
  state: 'compared', words: '',
  profiles: [
    { profile_id: 'alpha-sweep', version: '0.2.0', state: 'compared', words: '25 new · 1 resolved · 4 unchanged (1 changed)',
      counts: { new: 25, resolved: 1, unchanged: 4, changed: 1 },
      new: Array.from({ length: 22 }, (_, i) => f(`run=${i}/extra.txt`)), new_more: 3,
      resolved: [f('old/stray.txt')], resolved_more: 0, changed_items: [f('dp=001/kpis.json', 'missing')] },
    { profile_id: 'beta-repo', version: '1.0', state: 'recognised_only', words: 'recognised only, no findings to compare' },
  ],
};
const ABSENT = {
  slug: 'lab', retention: RETENTION, keep_runs: 2, latest_run: '2026-12-02T10:00:00+00:00', earlier_run: '2026-12-01T10:00:00+00:00',
  state: 'compared', words: '',
  profiles: [
    { profile_id: 'alpha-sweep', version: '0.2.0', state: 'configuration_changed', words: 'configuration changed, not compared: overlay added' },
    { profile_id: 'beta-repo', version: '1.0', state: 'earlier_did_not_check', words: "not compared: the earlier check didn't check this profile" },
  ],
};
const NOTHING = { slug: 'lab', retention: RETENTION, keep_runs: 2, latest_run: '2026-12-02T10:00:00+00:00', earlier_run: '', state: 'latest_measured_nothing',
  words: 'not compared: the latest check measured nothing (synthetic: too many files)', profiles: [] };
const NO_RUNS = { slug: 'lab', retention: RETENTION, keep_runs: 2, latest_run: '', earlier_run: '', state: 'no_runs',
  words: 'not compared: no layout check has been kept yet', profiles: [] };

function backend(drift) {
  globalThis.fetch = async (url, options = {}) => {
    const u = String(url);
    const method = (options.method || 'GET').toUpperCase();
    const ok = (b) => ({ ok: true, status: 200, json: async () => b });
    if (method === 'GET' && /\/folder-survey$/.test(u)) return ok(VIEW);
    if (method === 'GET' && /\/layout-profiles$/.test(u)) return ok(DATA);
    if (method === 'GET' && /\/layout-drift$/.test(u)) {
      if (drift === 'fail') return { ok: false, status: 500, statusText: 'Server Error', json: async () => ({ detail: 'synthetic failure' }), text: async () => 'synthetic failure' };
      return ok(drift);
    }
    return ok({});
  };
}

async function setUp(drift) {
  const { document, window } = makeDomEnvironment();
  backend(drift);
  ensureLoaderRegistered();
  globalThis.location = window.location;
  globalThis.getComputedStyle = window.getComputedStyle.bind(window);
  globalThis.history = window.history;
  const api = await import('/static/re-api.js');
  api.clearCache();
  const app = await import('/static/next/app.js');
  app.state.me = { user_id: 'dan' };
  const fs = await import('/static/next/fs-survey.js');
  const host = document.createElement('div');
  document.body.appendChild(host);
  await fs.mountFolderSurvey(host, 'lab');
  await tick();
  host.querySelector('[data-fs-section="layout"]').open = true;
  return { host };
}
const drift = (host) => host.querySelector('[data-fs-drift]');
const prof = (host, id) => host.querySelector(`[data-fs-drift-profile="${id}"]`);

test('which two checks are compared and the retention are said', async () => {
  const { host } = await setUp(COMPARED);
  const d = drift(host);
  assert.ok(d, 'the block is drawn');
  assert.match(text(d), /^Since the earlier check/);
  assert.match(text(d), /the check of 2026-12-01 to the check of 2026-12-02 · compares the latest two checks; older ones are not kept · paths stay in Resource Explorer · nothing published/);
});

test('a compared profile shows its counts in words and its lists, capped with the rest counted', async () => {
  const { host } = await setUp(COMPARED);
  const p = prof(host, 'alpha-sweep');
  assert.equal(p.dataset.fsDriftState, 'compared');
  assert.match(text(p), /alpha-sweep 0\.2\.0 · 25 new · 1 resolved · 4 unchanged \(1 changed\)/);
  const nl = p.querySelector('[data-fs-drift-list="new"]');
  assert.equal(nl.querySelectorAll('li:not([data-fs-drift-more])').length, 20, 'at most 20 drawn');
  assert.equal(text(nl.querySelector('[data-fs-drift-more]')), 'and 5 more', '2 not drawn + 3 the route did not send');
  assert.match(text(p.querySelector('[data-fs-drift-list="resolved"]')), /old\/stray\.txt · R-synthetic · unexpected/);
  assert.match(text(p.querySelector('[data-fs-drift-list="changed"]')), /dp=001\/kpis\.json/);
  assert.equal(text(prof(host, 'beta-repo')).includes('recognised only, no findings to compare'), true);
});

test('every case not compared is said in its own words, never as no change', async () => {
  const { host } = await setUp(ABSENT);
  assert.match(text(prof(host, 'alpha-sweep')), /configuration changed, not compared: overlay added/);
  assert.match(text(prof(host, 'beta-repo')), /not compared: the earlier check didn't check this profile/);
  assert.ok(prof(host, 'alpha-sweep').querySelector('.text-state-warn'), 'said as a caveat');
  assert.doesNotMatch(text(drift(host)), /no change/);
  assert.equal(drift(host).querySelectorAll('[data-fs-drift-list]').length, 0, 'no list when not compared');
});

test('a latest check that measured nothing, and no kept check at all, are said', async () => {
  let { host } = await setUp(NOTHING);
  assert.equal(drift(host).dataset.fsDriftState, 'latest_measured_nothing');
  assert.match(text(drift(host).querySelector('[data-fs-drift-words]')), /not compared: the latest check measured nothing \(synthetic: too many files\)/);
  ({ host } = await setUp(NO_RUNS));
  assert.match(text(drift(host)), /not compared: no layout check has been kept yet/);
  assert.doesNotMatch(text(drift(host)), /no change/);
});

test('a drift read that fails is said, and the rest of the section is unaffected', async () => {
  const { host } = await setUp('fail');
  const d = drift(host);
  assert.equal(d.dataset.fsDriftState, 'unreadable');
  assert.match(text(d), /^drift could not be read: /);
  assert.ok(host.querySelector('[data-fs-layout-list]'), 'the chooser is still drawn');
  assert.equal(host.querySelector('[data-fs-layout-error]'), null, 'not the layout read error');
});
