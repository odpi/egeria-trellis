/** Behavior: RE layout L2, the "Suggested from names" block of the Layout profiles section (2026-12-10).
 *
 *  Real fs-survey.js, fs-layout-profiles.js and re-api.js against a jsdom DOM; only fetch is stubbed. Every path, profile
 *  and reason here is SYNTHETIC.
 *
 *  - up to three suggestions, each with a fit word and bar (never decimals), its reasons and a Choose press;
 *  - Choose adds the profile id(s) to the SAVED choice through PUT /layout-profiles (the same route as Save), and nothing is
 *    chosen without the click; a composition chooses both parts; an already-chosen suggestion says "chosen";
 *  - Choose is off when signed out, or when it would pass the cap of five;
 *  - "Suggest from names" queues the one step; it is off with its reason until a walk has kept rows;
 *  - every absence is said: not run yet, no walk, nothing fits (the fallback is never a fit), too many files;
 *  - profiles a pyegeria without search_dirs cannot rank are named "not suggested yet"; a file that does not load is named;
 *  - the words say "suggested from names", never "detected".
 */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { makeDomEnvironment, ensureLoaderRegistered } from './dom-harness.mjs';

const tick = (ms = 40) => new Promise((r) => setTimeout(r, ms));
const text = (el) => el.textContent.replace(/\s+/g, ' ').trim();
const SUGGEST = 'fs_layout_suggest';

const REACH = { state: 're_only', sentence: 'only Resource Explorer can read this path · checked 2026-12-10', surveyor: 'Resource Explorer', decided: true };
const PROFILES = ['alpha-repo', 'beta-docs', 'gamma-sweep', 'delta-misc', 'eps-misc', 'zeta-misc', 'generic-fallback']
  .map((id) => ({ id, version: '1.0', status: 'stable', applies_to: 'any', declares_conformance: false, words: `A synthetic ${id} layout.`, source: 'shipped', ok: true }));
const DATA = (chosen = []) => ({ slug: 'lab', chosen, available: PROFILES, changed_at: '' });

const S1 = { kind: 'composition', profile_id: 'alpha-repo,beta-docs', choose: ['alpha-repo', 'beta-docs'], score: 0.61, fit: 'strong',
  reasons: ['a code repository (code cue) with a documentation site: docs'], source: 'shipped' };
const S2 = { kind: 'profile', profile_id: 'alpha-repo', choose: ['alpha-repo'], score: 0.61, fit: 'strong', version: '1.0',
  reasons: ['manifest names present: pom.xml', 'build manifest near the root: pom.xml'], source: 'shipped' };
const S3 = { kind: 'profile', profile_id: 'my-own', choose: ['my-own'], score: 0.31, fit: 'some', version: '0.1.0', reasons: ['grammar fit 0.40'], source: 'yours' };

const RESULT = (over = {}, values = {}) => ({ measure: SUGGEST, scope: 'lab', state: 'measured', state_words: 'measured',
  summary: 'suggested from names: alpha-repo,beta-docs (strong), alpha-repo (strong), my-own (some)', reason: '',
  values: { asOf: '2026-12-09T10:00:00', 'Files Walked': 40, 'Walk Capped': 'no', 'Profiles Suggested': 3,
    Suggestions: JSON.stringify([S1, S2, S3]), Fallback: '', 'Own Profiles Ranked': 'yes', 'Not Suggested Yet': '{}', 'Not Loaded': '[]',
    Words: 'suggested from names: nothing is chosen until you choose it', ...values }, ...over });
const STEP = (over = {}) => ({ analysis_id: SUGGEST, step: SUGGEST, name: 'File System Layout Suggestions', description: '', intent: 'assessment',
  installed: true, missing_reason: '', run: '2026-12-09T10:05:00', results: [RESULT()], ...over });
const EXT = { rows: { kept: true, files: 40 }, led_by: 're' };
const VIEW = ({ steps = [STEP()], extensions = EXT } = {}) =>
  ({ state: 'none', reach: REACH, leads: REACH.surveyor, surveyor: '', extensions, file_profiles: null, price: { priced: false, words: 'not priced' }, derived: { steps } });

function backend({ views = [VIEW()], layouts = [DATA()] } = {}) {
  const calls = [];
  let v = 0; let l = 0;
  globalThis.fetch = async (url, options = {}) => {
    const u = String(url);
    const method = (options.method || 'GET').toUpperCase();
    const body = options.body ? JSON.parse(options.body) : undefined;
    calls.push({ method, url: u, body });
    const ok = (b) => ({ ok: true, status: 200, json: async () => b });
    if (method === 'GET' && /\/folder-survey$/.test(u)) return ok(views[Math.min(v++, views.length - 1)]);
    if (method === 'GET' && /\/layout-profiles$/.test(u)) return ok(layouts[Math.min(l++, layouts.length - 1)]);
    if (method === 'PUT' && /\/layout-profiles$/.test(u)) return ok({ slug: 'lab', chosen: body.profile_ids, added: body.profile_ids, removed: [] });
    const run = /\/analyses\/([^/]+)\/run$/.exec(u);
    if (method === 'POST' && run) return ok({ status: 'started', activity_id: `act-${run[1]}`, run_id: `r-${run[1]}` });
    if (method === 'GET' && /\/api\/activity\/act-/.test(u)) return ok({ id: 'a', status: 'ok', summary: '1 annotation(s).' });
    return ok({});
  };
  return calls;
}

async function setUp(opts = {}, { signedIn = true } = {}) {
  const { document, window } = makeDomEnvironment();
  const calls = backend(opts);
  ensureLoaderRegistered();
  globalThis.location = window.location;
  globalThis.getComputedStyle = window.getComputedStyle.bind(window);
  globalThis.history = window.history;
  const api = await import('/static/re-api.js');
  api.clearCache();
  const app = await import('/static/next/app.js');
  app.state.me = signedIn ? { user_id: 'dan' } : null;
  const fs = await import('/static/next/fs-survey.js');
  const host = document.createElement('div');
  document.body.appendChild(host);
  await fs.mountFolderSurvey(host, 'lab');
  await tick();
  return { document, host, calls };
}
const block = (host) => { host.querySelector('[data-fs-section="layout"]').open = true; return host.querySelector('[data-fs-suggest]'); };
const row = (host, id) => host.querySelector(`[data-fs-suggest-row="${id}"]`);
const chooseBtn = (host, id) => row(host, id).querySelector('[data-fs-act="layout-choose"]');

test('up to three suggestions, above the chooser, each with a fit word and bar, its reasons and a Choose press', async () => {
  const { host } = await setUp();
  const b = block(host);
  assert.ok(b, 'the block is drawn');
  const list = host.querySelector('[data-fs-layout-list]');
  assert.ok(b.compareDocumentPosition(list) & 4, 'the suggestions sit above the chooser');
  const rows = [...b.querySelectorAll('[data-fs-suggest-row]')];
  assert.equal(rows.length, 3);
  assert.equal(text(row(host, 'alpha-repo').querySelector('[data-fs-suggest-fit]')), 'fit: strong');
  assert.doesNotMatch(text(b), /0\.61|0\.31/, 'no decimals');
  assert.match(text(row(host, 'alpha-repo').querySelector('[data-fs-suggest-reasons]')), /manifest names present: pom\.xml · build manifest near the root/);
  assert.equal(text(row(host, 'my-own').querySelector('[data-fs-suggest-badge]')), 'yours');
  assert.equal(text(row(host, 'alpha-repo,beta-docs').querySelector('[data-fs-suggest-badge]')), 'together');
  assert.match(text(b.querySelector('[data-fs-suggest-frame]')), /suggested from names: .* · names read from the file detail of 2026-12-09/);
  assert.doesNotMatch(text(b), /detected/i);
});

test('Choose adds the profile to the saved choice through the same PUT as Save; nothing is chosen without the click', async () => {
  const { host, calls } = await setUp({ layouts: [DATA(['gamma-sweep']), DATA(['gamma-sweep', 'my-own'])] });
  block(host);
  assert.equal(calls.filter((c) => c.method === 'PUT').length, 0, 'showing a suggestion stores nothing');
  chooseBtn(host, 'my-own').click();
  await tick(80);
  const puts = calls.filter((c) => c.method === 'PUT');
  assert.equal(puts.length, 1);
  assert.match(puts[0].url, /\/filesystems\/lab\/layout-profiles$/);
  assert.deepEqual(puts[0].body, { profile_ids: ['gamma-sweep', 'my-own'] });
  assert.equal(text(chooseBtn(host, 'my-own')), 'chosen');
  assert.equal(chooseBtn(host, 'my-own').disabled, true);
});

test('a composition chooses both of its parts', async () => {
  const { host, calls } = await setUp();
  block(host);
  chooseBtn(host, 'alpha-repo,beta-docs').click();
  await tick(80);
  assert.deepEqual(calls.filter((c) => c.method === 'PUT')[0].body, { profile_ids: ['alpha-repo', 'beta-docs'] });
});

test('Choose is off when signed out, and when it would pass the cap of five, with the reason', async () => {
  let { host } = await setUp({}, { signedIn: false });
  block(host);
  assert.equal(chooseBtn(host, 'alpha-repo').disabled, true);
  assert.match(chooseBtn(host, 'alpha-repo').title, /sign in/);
  ({ host } = await setUp({ layouts: [DATA(['gamma-sweep', 'delta-misc', 'eps-misc', 'zeta-misc'])] }));
  block(host);
  assert.equal(chooseBtn(host, 'alpha-repo').disabled, false, 'one more fits');
  assert.equal(chooseBtn(host, 'alpha-repo,beta-docs').disabled, true, 'two more do not');
  assert.match(chooseBtn(host, 'alpha-repo,beta-docs').title, /at most 5/);
});

test('Suggest from names queues the one step and repaints; it is off with its reason until a walk has kept rows', async () => {
  const { host, calls } = await setUp({ views: [VIEW({ steps: [STEP({ run: '', results: [] })] }), VIEW()] });
  const b = block(host);
  assert.equal(b.querySelector('[data-fs-suggest-state]').dataset.fsSuggestState, 'not_run');
  assert.match(text(b), /not suggested yet: press Suggest from names/);
  host.querySelector('[data-fs-act="layout-suggest"]').click();
  await tick(120);
  const runs = calls.filter((c) => c.method === 'POST' && /\/analyses\//.test(c.url));
  assert.equal(runs.length, 1);
  assert.match(runs[0].url, /\/analyses\/fs_layout_suggest\/run$/);
  assert.equal(block(host).querySelectorAll('[data-fs-suggest-row]').length, 3);
  const off = await setUp({ views: [VIEW({ steps: [STEP({ run: '', results: [] })], extensions: { rows: { kept: false } } })] });
  block(off.host);
  const press = off.host.querySelector('[data-fs-act="layout-suggest"]');
  assert.equal(press.disabled, true);
  assert.match(press.title, /Suggest is off: detail every file first/);
});

test('nothing fits: said in words, and the fallback is named as the fallback, never as a fit, with no Choose', async () => {
  const r = RESULT({ state: 'nothing_found', summary: 'no profile fits these names; generic hides build output only' },
    { 'Profiles Suggested': 0, Suggestions: '[]', Fallback: JSON.stringify({ profile_id: 'generic-fallback', version: '1.0', words: 'x', choose: ['generic-fallback'] }) });
  const { host } = await setUp({ views: [VIEW({ steps: [STEP({ results: [r] })] })] });
  const b = block(host);
  assert.match(text(b), /no profile fits these names; generic hides build output only/);
  assert.match(text(b.querySelector('[data-fs-suggest-fallback]')), /^generic-fallback is the fallback, not a fit$/);
  assert.equal(b.querySelectorAll('[data-fs-act="layout-choose"]').length, 0);
});

test('an absence is said with its reason: no walk, too many files', async () => {
  for (const [summary, reason] of [['not measured · suggest after a walk: no walk yet', 'no walk has kept per-file rows for this file system yet'],
    ['not measured · too many files to read here (1,000,001)', 'the walk holds 1,000,001 files']]) {
    const r = RESULT({ state: 'not_established', summary, reason }, {});
    delete r.values;
    const { host } = await setUp({ views: [VIEW({ steps: [STEP({ results: [r] })] })] });
    const b = block(host);
    assert.equal(b.querySelector('[data-fs-suggest-state]').dataset.fsSuggestState, 'not_established');
    assert.match(text(b), new RegExp(summary.replace(/[()]/g, '\\$&')));
    assert.match(text(b), new RegExp(reason));
  }
});

test('profiles a pyegeria without search_dirs cannot rank are named, and a file that does not load is named', async () => {
  const r = RESULT({}, { 'Own Profiles Ranked': 'no', Suggestions: JSON.stringify([S2]),
    'Not Suggested Yet': JSON.stringify({ yours: ['my-own', 'my-other'], trellis: ['tr-copies'] }),
    'Not Loaded': JSON.stringify([{ profile_id: 'broken', source: 'yours', reason: 'missing fields' }]) });
  const { host } = await setUp({ views: [VIEW({ steps: [STEP({ results: [r] })] })] });
  const b = block(host);
  const notYet = [...b.querySelectorAll('[data-fs-suggest-not-yet]')].map(text);
  // W2b part 5 (F-4): trellis's own profiles are not the folder's business: only the person's own are said.
  assert.deepEqual(notYet, ['your own profiles are not suggested yet (my-own, my-other): choose them by hand below']);
  assert.ok(!/trellis's own/.test(text(b)));
  assert.equal(text(b.querySelector('[data-fs-suggest-not-loaded="broken"]')), 'not ranked: broken · missing fields');
});

test('stored suggestions that cannot be read are said, never drawn as none', async () => {
  const r = RESULT({}, { Suggestions: '{not json' });
  const { host } = await setUp({ views: [VIEW({ steps: [STEP({ results: [r] })] })] });
  const b = block(host);
  assert.equal(b.querySelector('[data-fs-suggest-state]').dataset.fsSuggestState, 'unreadable');
  assert.match(text(b), /the stored suggestions could not be read/);
});

test('without the step installed the block says why', async () => {
  const { host } = await setUp({ views: [VIEW({ steps: [STEP({ installed: false, missing_reason: 'not installed: trellis-step-fs-layout-suggest', run: '', results: [] })] })] });
  assert.match(text(block(host)), /not installed: trellis-step-fs-layout-suggest/);
});
