/** Behavior: "Units recognised" in the Layout profiles section (GET /layout-units): one line per profile with the list folded
 *  under it, every absence in the route's own words, and a failed read said. Real fs-survey.js, fs-layout-profiles.js and
 *  re-api.js against a jsdom DOM; only fetch is stubbed. Every path and profile here is SYNTHETIC. */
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
const KEPT = { slug: 'lab', run: '2026-12-02T10:00:00', state: 'kept', words: '', profiles: [
  { profile_id: 'alpha-sweep', version: '0.2.0', chosen: true, walk_run: '2026-12-01T10:00:00', state: 'recognised', count: 68, more: 66,
    words: '2 campaigns, 66 design points recognised', units: [
      { path: 'sweep-a', kind: 'campaign', label: 'campaign', tokens: { cid: 'a' } },
      { path: 'sweep-a/dp=1<b>', kind: 'design-point', label: 'design point', part_of: 'sweep-a', tokens: { n: '1', p: '12.5' } }] },
  { profile_id: 'beta-repo', version: '1.0', chosen: false, walk_run: '', state: 'before_units', count: null, more: 0, units: [], words: 'units not kept: synthetic' }] };

function backend(units) {
  const asked = [];
  globalThis.fetch = async (url) => {
    const u = String(url);
    const ok = (b) => ({ ok: true, status: 200, json: async () => b });
    if (/\/folder-survey$/.test(u)) return ok(VIEW);
    if (/\/layout-profiles$/.test(u)) return ok(DATA);
    if (/\/layout-units/.test(u)) {
      asked.push(u);
      if (units === 'fail') return { ok: false, status: 500, statusText: 'Server Error', json: async () => ({ detail: 'synthetic failure' }) };
      return ok(units);
    }
    return ok({});
  };
  return asked;
}

async function setUp(units) {
  const { document, window } = makeDomEnvironment();
  const asked = backend(units);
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
  return { host, asked };
}
const prof = (host, id) => host.querySelector(`[data-fs-units-profile="${id}"]`);

test('each profile has one line, with its units folded under it', async () => {
  const { host, asked } = await setUp(KEPT);
  assert.match(asked[0], /\/layout-units\?limit=200$/);
  const p = prof(host, 'alpha-sweep');
  assert.equal(p.tagName, 'DETAILS');
  assert.equal(p.open, false, 'folded');
  assert.match(text(p.querySelector('summary')), /alpha-sweep 0\.2\.0 · 2 campaigns, 66 design points recognised · from the file detail of 2026-12-01 · show 2/);
  const rows = [...p.querySelectorAll('li')].map(text);
  assert.deepEqual(rows, ['sweep-a · campaign · cid a', 'sweep-a/dp=1<b> · design point · n 1, p 12.5', 'and 66 more']);
  assert.equal(p.querySelector('li b'), null, 'names are escaped');
});

test('a profile with nothing kept says why, and that it is no longer chosen', async () => {
  const { host } = await setUp(KEPT);
  const p = prof(host, 'beta-repo');
  assert.equal(p.tagName, 'DIV');
  assert.match(text(p), /beta-repo 1\.0 · units not kept: synthetic · no longer chosen/);
  assert.doesNotMatch(text(p), /recognised/, 'never a count');
});

test('a run-level absence is said in the words of the route', async () => {
  const { host } = await setUp({ slug: 'lab', run: '', state: 'no_walk', words: 'no units: synthetic, walk first', profiles: [] });
  assert.match(text(host.querySelector('[data-fs-units-state="no_walk"]')), /Units recognised.*no units: synthetic, walk first/);
});

test('a failed read is said, and the rest of the section is unaffected', async () => {
  const { host } = await setUp('fail');
  assert.match(text(host.querySelector('[data-fs-units]')), /the recognised units could not be read: .*synthetic failure/);
  assert.ok(host.querySelector('[data-fs-layout-list]'));
});
