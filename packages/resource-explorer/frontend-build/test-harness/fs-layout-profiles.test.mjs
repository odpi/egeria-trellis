/** Behavior: F1 step 2 stage B, the "Layout profiles" section of a file system's Survey card (2026-12-02).
 *
 *  Real fs-survey.js, fs-layout-profiles.js and re-api.js against a jsdom DOM; only fetch is stubbed. Every path, rule and
 *  profile here is SYNTHETIC (D-LP-3): nothing from any testbed.
 *
 *  - the section sits above "Derived from the walk", lists the profiles with a plain mark (checks conformance / recognises only);
 *  - Save sends exactly the ticked ids, at most 5 can be ticked, a refusal is said and the card stays;
 *  - Check layout is off, with its reason, until a choice is saved and a walk has kept its rows; pressed, it queues the one
 *    step, polls it, and repaints from the re-read;
 *  - each stored state is said in the step's own words: scored (rules, examples, "and N more"), recognised only (never
 *    "conformant", never a score), unreadable, and every absence; a capped walk and the reach words are shown;
 *  - nothing here calls a publish route; the Derive press is one server run, which runs the step with the others.
 */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { makeDomEnvironment, ensureLoaderRegistered } from './dom-harness.mjs';

const tick = (ms = 40) => new Promise((r) => setTimeout(r, ms));
const text = (el) => el.textContent.replace(/\s+/g, ' ').trim();
const STEP_ID = 'fs_layout_conformance';

const REACH = { state: 're_only', sentence: 'only Resource Explorer can read this path · checked 2026-12-02', surveyor: 'Resource Explorer', decided: true };
const PROFILES = [
  { id: 'alpha-sweep', version: '1.2', status: 'stable', applies_to: 'a campaign tree', declares_conformance: true, words: 'A synthetic campaign layout.' },
  { id: 'beta-dataset', version: '1.0', status: 'stable', applies_to: 'a dataset', declares_conformance: true, words: 'A synthetic dataset layout.' },
  { id: 'gamma-repo', version: '1.0', status: 'stable', applies_to: 'a repository', declares_conformance: false, words: 'A synthetic repository layout.' },
  { id: 'delta-docs', version: '1.0', status: 'stable', applies_to: 'docs', declares_conformance: false, words: 'A synthetic docs layout.' },
  { id: 'eps-misc', version: '1.0', status: 'stable', applies_to: 'misc', declares_conformance: false, words: 'A synthetic misc layout.' },
  { id: 'zeta-extra', version: '1.0', status: 'stable', applies_to: 'misc', declares_conformance: false, words: 'A synthetic extra layout.' },
];
const DATA = (chosen = [], changed_at = '') => ({ slug: 'lab', chosen, available: PROFILES, changed_at });

const checkedBlock = (over = {}) => ({ profile_id: 'alpha-sweep', version: '1.2', declares_conformance: true, state: 'checked', score: 0.75,
  headline: '75% conformant · 3 of 4 checked items', checked: 4, conformant: 3, findings_total: 5, by_kind_status: {}, not_checked_files: 2,
  content_fields: 'not checked: no file content is read',
  rules: [{ rule_id: 'closed-set', kind: 'allowed_only', status: 'not allowed', count: 25, examples: ['a/x.tmp', 'a/y.tmp', '(a file with a secret-looking name)'], more: 22 },
    { rule_id: 'required-path', kind: 'required', status: 'missing', count: 1, examples: ['b'], more: 0 }], rules_more: 3, ...over });
const recBlock = () => ({ profile_id: 'gamma-repo', version: '1.0', declares_conformance: false, state: 'recognised_only',
  recognition: { files: 120, classified_share: 0.71, hidden_share: 0.09, unclassified_share: 0.2 } });
const badBlock = () => ({ profile_id: 'beta-dataset', version: '1.0', state: 'unreadable', reason: 'the profile could not be loaded: gone' });

const RESULT = (over = {}) => ({ measure: 'fs_layout_conformance', scope: 'lab', state: 'measured', state_words: 'measured', summary: 'alpha-sweep 1.2: 75% conformant', reason: '',
  values: { asOf: '2026-12-02T14:00:00', 'Files Walked': 120, 'Walk Capped': 'no', 'Profiles Chosen': 1, 'Profiles Checked': 1, Findings: 5,
    Profiles: JSON.stringify([checkedBlock()]), 'Rules Note': 'name and depth checks are unaffected by reach', 'Reach Words': '' }, ...over });
const STEP = (over = {}) => ({ analysis_id: STEP_ID, step: STEP_ID, name: 'File System Layout Conformance', description: '', intent: 'discovery',
  installed: true, missing_reason: '', run: '2026-12-02T14:30:00', results: [RESULT()], ...over });
const EXT = { rows: { kept: true, files: 120 }, led_by: 're' };
const VIEW = ({ steps = [STEP()], extensions = EXT } = {}) =>
  ({ state: 'none', reach: REACH, leads: REACH.surveyor, surveyor: '', extensions, file_profiles: null, price: { priced: false, words: 'not priced' }, derived: { steps } });

/** `server` = { views: [..], layout: [..] } read in order (the last repeats); `put` and `run` can be made to fail. */
function backend({ views = [VIEW()], layouts = [DATA()], putFails = null, layoutFails = false, runFails = false } = {}) {
  const calls = [];
  let v = 0; let l = 0;
  globalThis.fetch = async (url, options = {}) => {
    const u = String(url);
    const method = (options.method || 'GET').toUpperCase();
    const body = options.body ? JSON.parse(options.body) : undefined;
    calls.push({ method, url: u, body });
    const ok = (b) => ({ ok: true, status: 200, json: async () => b });
    if (method === 'GET' && /\/folder-survey$/.test(u)) return ok(views[Math.min(v++, views.length - 1)]);
    if (method === 'GET' && /\/layout-profiles$/.test(u)) {
      if (layoutFails) return { ok: false, status: 500, statusText: 'registry down', json: async () => ({ detail: 'registry down' }) };
      return ok(layouts[Math.min(l++, layouts.length - 1)]);
    }
    if (method === 'PUT' && /\/layout-profiles$/.test(u)) {
      if (putFails) return { ok: false, status: putFails.status, statusText: 'refused', json: async () => ({ detail: putFails.detail }) };
      return ok({ slug: 'lab', chosen: body.profile_ids, added: body.profile_ids, removed: [] });
    }
    if (method === 'POST' && /\/derive$/.test(u)) return ok({ status: 'started', press: 'derive', activity_id: 'act-derive', run_id: 'r-d' });
    const run = /\/analyses\/([^/]+)\/run$/.exec(u);
    if (method === 'POST' && run) {
      if (runFails) return { ok: false, status: 403, statusText: 'forbidden', json: async () => ({ detail: 'no write permission' }) };
      return ok({ status: 'started', activity_id: `act-${run[1]}`, run_id: `r-${run[1]}` });
    }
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
  return { document, host, calls, fs };
}
const section = (host) => host.querySelector('[data-fs-section="layout"]');
const btn = (host, act) => host.querySelector(`[data-fs-act="${act}"]`);
const open = (host) => { section(host).open = true; return section(host); };

test('the section sits above "Derived from the walk" and lists the profiles with a plain mark', async () => {
  const { host } = await setUp({ layouts: [DATA(['alpha-sweep'], '2026-12-01T09:00:00')] });
  const secs = [...host.querySelectorAll('details[data-fs-section]')].map((d) => d.dataset.fsSection);
  assert.ok(secs.indexOf('layout') >= 0 && secs.indexOf('layout') < secs.indexOf('derived'), secs.join(','));
  const sec = open(host);
  assert.match(text(sec.querySelector('summary')), /Layout profiles · 1 chosen/);
  const rows = [...sec.querySelectorAll('[data-fs-layout-profile-row]')];
  assert.equal(rows.length, PROFILES.length);
  const mark = (id) => text(sec.querySelector(`[data-fs-layout-profile-row="${id}"] [data-fs-layout-mark]`));
  assert.equal(mark('alpha-sweep'), 'checks conformance');
  assert.equal(mark('gamma-repo'), 'recognises only');
  assert.equal(sec.querySelector('[data-fs-layout-pick="alpha-sweep"]').checked, true);
  assert.equal(sec.querySelector('[data-fs-layout-pick="gamma-repo"]').checked, false);
  assert.match(text(sec.querySelector('[data-fs-layout-status]')), /^1 chosen · saved 2026-12-01$/);
  assert.match(text(sec.querySelector('[data-fs-layout]')), /No file is opened and no content is read/);
});

test('"Browse all layouts" opens the Portal page in a new tab, and is absent when no Portal address was set', async () => {
  const url = 'https://portal.example/tech-catalog?view=layouts#data-assets';
  const { host } = await setUp({ layouts: [{ ...DATA(), browse_url: url }] });
  const a = open(host).querySelector('[data-fs-layout-browse]');
  assert.equal(text(a), 'Browse all layouts');
  assert.equal(a.getAttribute('href'), url);
  assert.equal(a.getAttribute('target'), '_blank');
  assert.equal(a.getAttribute('rel'), 'noopener');
  for (const none of ['', undefined]) {
    const { host: other } = await setUp({ layouts: [{ ...DATA(), browse_url: none }] });
    assert.equal(open(other).querySelector('[data-fs-layout-browse]'), null);
  }
});

test('Save sends exactly the ticked ids; nothing is saved by ticking; a saved choice is re-read', async () => {
  const { host, calls } = await setUp({ layouts: [DATA([]), DATA(['alpha-sweep', 'gamma-repo'], '2026-12-02T10:00:00')] });
  open(host);
  assert.equal(btn(host, 'layout-save').disabled, true, 'nothing ticked yet: nothing to save');
  host.querySelector('[data-fs-layout-pick="alpha-sweep"]').click();
  host.querySelector('[data-fs-layout-pick="gamma-repo"]').click();
  assert.equal(calls.filter((c) => c.method === 'PUT').length, 0, 'ticking stores nothing');
  assert.match(text(host.querySelector('[data-fs-layout-status]')), /2 selected · not saved yet/);
  assert.equal(btn(host, 'layout-save').disabled, false);
  btn(host, 'layout-save').click();
  await tick(80);
  const puts = calls.filter((c) => c.method === 'PUT');
  assert.equal(puts.length, 1);
  assert.deepEqual(puts[0].body, { profile_ids: ['alpha-sweep', 'gamma-repo'] });
  assert.match(text(host.querySelector('[data-fs-layout-status]')), /^2 chosen · saved 2026-12-02$/);
  assert.equal(host.querySelector('[data-fs-layout-pick="gamma-repo"]').checked, true);
});

test('at most five can be ticked: the rest are disabled until one is unticked', async () => {
  const { host } = await setUp();
  open(host);
  for (const id of ['alpha-sweep', 'beta-dataset', 'gamma-repo', 'delta-docs', 'eps-misc']) host.querySelector(`[data-fs-layout-pick="${id}"]`).click();
  const sixth = host.querySelector('[data-fs-layout-pick="zeta-extra"]');
  assert.equal(sixth.disabled, true, 'the sixth cannot be ticked');
  host.querySelector('[data-fs-layout-pick="eps-misc"]').click();
  assert.equal(host.querySelector('[data-fs-layout-pick="zeta-extra"]').disabled, false);
});

test('a refused Save says why and the card stays; signed out, Save and the ticks are off with the reason', async () => {
  const refused = await setUp({ putFails: { status: 400, detail: 'unknown layout profile id(s): nope' } });
  open(refused.host);
  refused.host.querySelector('[data-fs-layout-pick="alpha-sweep"]').click();
  btn(refused.host, 'layout-save').click();
  await tick(80);
  assert.ok(refused.host.querySelector('[data-fs-layout-profile-row]'), 'the list is still there');
  assert.match(text(refused.host.querySelector('[data-fs-layout-error]')), /unknown layout profile id/);
  const out = await setUp({}, { signedIn: false });
  open(out.host);
  assert.equal(btn(out.host, 'layout-save').disabled, true);
  assert.equal(out.host.querySelector('[data-fs-layout-pick="alpha-sweep"]').disabled, true);
  assert.match(text(out.host.querySelector('[data-fs-layout-why]')), /sign in to save a choice/);
});

test('Check layout is off, with its reason, until a choice is saved and a walk has kept its rows', async () => {
  const none = await setUp({ views: [VIEW({ steps: [STEP({ run: '', results: [] })] })], layouts: [DATA([])] });
  open(none.host);
  // W2b part 3 (F-3): nothing chosen is said once, in the answer; the body is the choice, with no Check press to explain.
  assert.equal(btn(none.host, 'layout-check'), null);
  assert.equal(text(none.host.querySelector('[data-fs-layout-why]')), '');
  assert.equal(text(none.host.querySelector('[data-fs-layout-status]')), '');
  assert.match(text(section(none.host).querySelector('summary')), /^Layout profiles · no layout profile chosen$/);
  assert.equal((text(section(none.host)).match(/no layout profile chosen|none chosen|not established|not checked yet/g) || []).length, 1, 'said once');
  none.host.querySelector('[data-fs-layout-pick="alpha-sweep"]').click();
  assert.match(text(none.host.querySelector('[data-fs-layout-why]')), /save the choice first/);
  const nowalk = await setUp({ views: [VIEW({ extensions: { rows: { kept: false }, led_by: 're' } })], layouts: [DATA(['alpha-sweep'])] });
  open(nowalk.host);
  assert.equal(btn(nowalk.host, 'layout-check').disabled, true);
  assert.match(text(nowalk.host.querySelector('[data-fs-layout-why]')), /Check layout is off: detail every file first/);
});

test('Check layout queues the one step, polls it and repaints from the re-read; nothing is published', async () => {
  const before = VIEW({ steps: [STEP({ run: '', results: [] })] });
  const { host, calls } = await setUp({ views: [before, VIEW()], layouts: [DATA(['alpha-sweep'])] });
  open(host);
  assert.match(text(host.querySelector('[data-fs-layout-result]')), /not checked yet/);
  assert.equal(btn(host, 'layout-check').disabled, false);
  btn(host, 'layout-check').click();
  await tick(900);
  const runs = calls.filter((c) => c.method === 'POST' && /\/analyses\/[^/]+\/run$/.test(c.url));
  assert.equal(runs.length, 1);
  assert.match(runs[0].url, /\/analyses\/fs_layout_conformance\/run$/);
  assert.match(text(host.querySelector('[data-fs-layout-result]')), /measured/);
  assert.ok(!calls.some((c) => c.method !== 'GET' && /publish/.test(c.url)), 'no publish route is written to (the card only reads what is published)');
  assert.equal(calls.filter((c) => c.method === 'PUT').length, 0, 'Check layout never changes the choice');
});

test('a refused or failed Check layout says so in the section', async () => {
  const { host } = await setUp({ runFails: true, layouts: [DATA(['alpha-sweep'])] });
  open(host);
  btn(host, 'layout-check').click();
  await tick(120);
  assert.match(text(host.querySelector('[data-fs-layout-error]')), /no write permission/);
});

test('a scored profile: headline, counts, the rules that fired with their examples and "and N more"', async () => {
  const { host } = await setUp({ layouts: [DATA(['alpha-sweep'])] });
  const r = open(host).querySelector('[data-fs-layout-result]');
  const b = r.querySelector('[data-fs-layout-block="alpha-sweep"]');
  assert.equal(b.dataset.fsLayoutState, 'checked');
  assert.match(text(b), /alpha-sweep 1\.2 · 75% conformant · 3 of 4 checked items/);
  assert.match(text(b), /checked 4 · conformant 3 · findings 5 · 2 files this profile does not check/);
  const rule = b.querySelector('[data-fs-layout-rule="closed-set"]');
  assert.match(text(rule), /closed-set · allowed_only · not allowed · 25/);
  assert.match(text(rule), /a\/x\.tmp · a\/y\.tmp · \(a file with a secret-looking name\) · and 22 more/);
  assert.match(text(b), /and 3 more finding groups not shown/);
  assert.match(text(b), /content fields not checked: no file content is read/);
  assert.match(text(r), /from the file detail of 2026-12-02 · 120 files detailed/);
  assert.match(text(r), /names and sizes only · no file opened · checking publishes nothing/);
  assert.match(text(r), /name and depth checks are unaffected by reach/);
});

test('a profile that declares no rules is recognised only: no score, never conformant', async () => {
  const profiles = JSON.stringify([recBlock()]);
  const { host } = await setUp({ layouts: [DATA(['gamma-repo'])],
    views: [VIEW({ steps: [STEP({ results: [RESULT({ state: 'not_established', state_words: 'not established', summary: 'not measured · recognised only: gamma-repo 1.0: recognised only',
      reason: 'the chosen profiles declare no conformance checks', values: { asOf: '2026-12-02T14:00:00', 'Files Walked': 120, 'Walk Capped': 'no', Profiles: profiles } })] })] })] });
  const b = open(host).querySelector('[data-fs-layout-block="gamma-repo"]');
  assert.equal(b.dataset.fsLayoutState, 'recognised_only');
  assert.match(text(b), /recognised only · this profile sets no conformance checks/);
  assert.match(text(b), /120 files · classified 71% · hidden 9% · unclassified 20%/);
  assert.doesNotMatch(text(b), /conformant|score/i);
  assert.match(text(host.querySelector('[data-fs-layout-result]')), /not established/);
});

const notHere = (over) => ({ profile_id: 'alpha-sweep', version: '1.2', declares_conformance: true, state: 'not_here',
  reason: "this layout doesn't start at this folder", starts_at: [], starts_more: 0, starts_not_tried: 0, units_below: 0, names_units: true, ...over });

for (const [name, over, words] of [
  ['two folders', { starts_at: ['store/a', 'store/<b>'], units_below: 2 },
    ". It was found at: store/a, store/<b>. Make one of these a resource of its own to check it there."],
  ['one folder', { starts_at: ['store/a'], units_below: 1 }, '. It was found at: store/a. Make it a resource of its own to check it there.'],
  ['more than are named', { starts_at: ['store/a'], starts_more: 4, starts_not_tried: 2, units_below: 7 },
    '. It was found at: store/a and 4 more. Make one of these a resource of its own to check it there. 2 more places were not tried.'],
  ['nothing below', {}, ', and nothing it describes was found below.'],
  ['things below but no start', { units_below: 1 }, '. 1 thing it describes was recognised below, but no folder where the layout starts.'],
  ['one directly below, which may only be misnamed', { starts_at: ['tablet_run1'], units_below: 1, unit_directly_below: true },
    ". It was found at: tablet_run1. Make it a resource of its own to check it there. Or, if this is the right folder, check that folder's name."],
  ['one directly below that is no start', { units_below: 1, unit_directly_below: true },
    ". 1 thing it describes was recognised below, but no folder where the layout starts. Or, if this is the right folder, check that folder's name."],
  ['a profile that names no units', { names_units: false },
    '. This profile does not name anything to look for below, so Resource Explorer cannot say where it starts.'],
]) {
  test(`a layout that does not start here has no score and says where it does: ${name}`, async () => {
    const { host } = await setUp({ layouts: [DATA(['alpha-sweep'])],
      views: [VIEW({ steps: [STEP({ results: [RESULT({ state: 'not_established', state_words: 'not established',
        summary: "not measured · alpha-sweep 1.2: not checked: this layout doesn't start at this folder", reason: "this layout doesn't start at this folder",
        values: { asOf: '2026-12-02T14:00:00', 'Files Walked': 120, 'Walk Capped': 'no', Profiles: JSON.stringify([notHere(over)]) } })] })] })] });
    const b = open(host).querySelector('[data-fs-layout-block="alpha-sweep"]');
    assert.equal(b.dataset.fsLayoutState, 'not_here');
    assert.equal(text(b.querySelector('[data-fs-layout-not-here]')), `Not checked: this layout doesn't start at this folder${words}`);
    assert.equal(b.querySelector('[data-fs-layout-headline]'), null);
    assert.doesNotMatch(text(host.querySelector('[data-fs-layout-result]')), /conformant|score|%|findings/i);
  });
}

test('an unreadable profile is said by name, with its reason, next to a scored one', async () => {
  const profiles = JSON.stringify([checkedBlock(), badBlock()]);
  const { host } = await setUp({ layouts: [DATA(['alpha-sweep', 'beta-dataset'])],
    views: [VIEW({ steps: [STEP({ results: [RESULT({ values: { asOf: '2026-12-02T14:00:00', 'Files Walked': 120, Profiles: profiles } })] })] })] });
  const sec = open(host);
  assert.equal(sec.querySelector('[data-fs-layout-block="alpha-sweep"]').dataset.fsLayoutState, 'checked');
  const bad = sec.querySelector('[data-fs-layout-block="beta-dataset"]');
  assert.equal(bad.dataset.fsLayoutState, 'unreadable');
  assert.match(text(bad), /beta-dataset 1\.0 · unreadable/);
  assert.match(text(bad), /the profile could not be loaded: gone/);
});

test('every absence is said in the step\'s own words, never as an empty result', async () => {
  const ABSENT = [
    ['not_established', 'not measured · no profile chosen', 'no layout profile is chosen for this file system'],
    ['not_established', 'not measured · walk first: no walk yet', 'no walk has kept per-file rows for this file system yet'],
    ['nothing_found', 'the walk found no files, so there was nothing to check', ''],
    ['not_established', 'not measured · too many files to check here (1,200,000)', 'the walk holds 1,200,000 files, more than the 1,000,000 this step checks in one run'],
  ];
  for (const [state, summary, reason] of ABSENT) {
    const { host } = await setUp({ layouts: [DATA(['alpha-sweep'])],
      views: [VIEW({ steps: [STEP({ results: [RESULT({ state, state_words: state.replace('_', ' '), summary, reason, values: { asOf: '2026-12-02T14:00:00' } })] })] })] });
    const r = open(host).querySelector('[data-fs-layout-result]');
    assert.equal(r.dataset.fsLayoutResultState, state);
    assert.match(text(r), new RegExp(summary.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')), summary);
    if (reason) assert.match(text(r), new RegExp(reason.slice(0, 20)));
    assert.equal(r.querySelector('[data-fs-layout-block]'), null, 'no profile block is drawn for an absence');
  }
});

test('a capped walk says so; a copy or mount says so; a stored result that cannot be read says so', async () => {
  const capped = await setUp({ layouts: [DATA(['alpha-sweep'])],
    views: [VIEW({ steps: [STEP({ results: [RESULT({ values: { asOf: '2026-12-02T14:00:00', 'Files Walked': 50, 'Walk Capped': 'yes',
      'Reach Words': 'a copy, not the original, taken 2026-12-01; name and depth checks are unaffected by reach', Profiles: JSON.stringify([checkedBlock()]) } })] })] })] });
  const r = open(capped.host).querySelector('[data-fs-layout-result]');
  assert.match(text(r), /the file detail stopped at a limit, so this is the part it reached/);
  assert.match(text(r), /a copy, not the original, taken 2026-12-01/);
  const broken = await setUp({ layouts: [DATA(['alpha-sweep'])],
    views: [VIEW({ steps: [STEP({ results: [RESULT({ values: { asOf: '2026-12-02T14:00:00', Profiles: '{not json' } })] })] })] });
  assert.match(text(open(broken.host).querySelector('[data-fs-layout-unreadable]')), /the stored result could not be read/);
});

test('a step that is not installed says why; a failed read of the profiles says so and leaves the rest of the card', async () => {
  const gone = await setUp({ views: [VIEW({ steps: [STEP({ installed: false, missing_reason: 'step not installed here: fs_layout_conformance', run: '', results: [] })] })], layouts: [DATA(['alpha-sweep'])] });
  const r = open(gone.host).querySelector('[data-fs-layout-result]');
  assert.equal(r.dataset.fsLayoutResultState, 'not_installed');
  assert.match(text(r), /step not installed here/);
  assert.equal(btn(gone.host, 'layout-check').disabled, true);
  const down = await setUp({ layoutFails: true });
  assert.match(text(open(down.host).querySelector('[data-fs-layout-error]')), /the layout profiles could not be read: .*registry down/);
  assert.equal(down.host.querySelector('[data-fs-layout-profile-row]'), null, 'no list is drawn from nothing');
  assert.ok(down.host.querySelector('[data-fs-section="derived"]'), 'the rest of the card is still there');
});

test('the Derive press is ONE server run (the step runs with the others there), and the generic derived list keeps its own line', async () => {
  const other = { analysis_id: 'fs_duplicates', step: 'fs_duplicates', name: 'fs duplicates', description: '', intent: 'analysis', installed: true, missing_reason: '', run: '', results: [] };
  const { host, calls } = await setUp({ views: [VIEW({ steps: [other, STEP()] })], layouts: [DATA(['alpha-sweep'])] });
  assert.ok(host.querySelector('[data-fs-step="fs_layout_conformance"]'), 'the generic derived list shows the step');
  btn(host, 'derive').click();
  await tick(1500);
  const posts = calls.filter((c) => c.method === 'POST');
  assert.deepEqual(posts.map((c) => c.url.replace(/^.*\/lab\//, '')), ['derive'], 'one run; the page starts no step itself');
  assert.ok(calls.some((c) => c.method === 'GET' && /\/api\/activity\/act-derive$/.test(c.url)), 'the run\'s own row is followed');
});

test('the section counts toward the card: SECTION_KEYS has layout before derived and sectionRows answers for it', async () => {
  const { fs } = await setUp();
  assert.deepEqual(fs.SECTION_KEYS.slice(-2), ['layout', 'derived']);
  assert.deepEqual(Object.keys(fs.sectionRows({})).sort(), [...fs.SECTION_KEYS].sort());
  assert.equal(fs.PRESS_FILLS['layout-save'], 'layout');
  assert.equal(fs.PRESS_FILLS['layout-check'], 'layout');
});

// ── RE layout L1: profiles of the owner's own, from one folder; never hidden when they do not load ──────────────

const OWN = [
  ...PROFILES.slice(0, 2),
  { id: 'my-layout', source: 'user', path: '/synthetic/profiles/my-layout.yaml', ok: true, reason: '', version: '0.1.0', status: 'proposed',
    applies_to: 'any', declares_conformance: true, words: 'A synthetic profile of the owner\'s own.' },
  { id: 'half-done', source: 'user', path: '/synthetic/profiles/half-done.yaml', ok: false,
    reason: '/synthetic/profiles/half-done.yaml: missing key(s) roles', version: '', status: '', applies_to: '', declares_conformance: false, words: '' },
  { id: 'alpha-sweep', source: 'user', path: '/synthetic/profiles/alpha-sweep.yaml', ok: false,
    reason: "profile id 'alpha-sweep' is also a shipped profile; a profile of your own needs an id of its own", version: '', status: '',
    applies_to: '', declares_conformance: false, words: '' },
];
const DIR_OK = { state: 'ok', path: '/synthetic/profiles', words: 'your own profiles are read from /synthetic/profiles' };

test('a profile of the owner\'s own is marked "yours" and can be ticked', async () => {
  const { host } = await setUp({ layouts: [{ ...DATA(), available: OWN, profiles_dir: DIR_OK }] });
  const sec = open(host);
  const row = sec.querySelector('[data-fs-layout-profile-row="my-layout"]');
  assert.equal(row.dataset.fsLayoutSource, 'user');
  assert.equal(text(row.querySelector('[data-fs-layout-yours]')), 'yours');
  assert.match(row.querySelector('[data-fs-layout-yours]').getAttribute('title'), /\/synthetic\/profiles\/my-layout\.yaml/);
  assert.ok(row.querySelector('[data-fs-layout-pick="my-layout"]'), 'it can be ticked');
  assert.equal(sec.querySelector('[data-fs-layout-profile-row="beta-dataset"] [data-fs-layout-yours]'), null, 'a shipped one is not marked');
});

test('a profile that does not load is listed with its reason and has no tick box', async () => {
  const { host } = await setUp({ layouts: [{ ...DATA(), available: OWN, profiles_dir: DIR_OK }] });
  const sec = open(host);
  const half = sec.querySelector('[data-fs-layout-profile-row="half-done"]');
  assert.ok(half.hasAttribute('data-fs-layout-unavailable'));
  assert.match(text(half), /cannot be chosen/);
  assert.match(text(half.querySelector('[data-fs-layout-reason]')), /missing key\(s\) roles/);
  assert.equal(sec.querySelector('[data-fs-layout-pick="half-done"]'), null);
  const clash = sec.querySelector('[data-fs-layout-profile-row="alpha-sweep"][data-fs-layout-source="user"]');
  assert.match(text(clash.querySelector('[data-fs-layout-reason]')), /also a shipped profile/);
  assert.ok(sec.querySelector('[data-fs-layout-profile-row="alpha-sweep"][data-fs-layout-source="shipped"] [data-fs-layout-pick="alpha-sweep"]'),
    'the shipped profile of that id can still be ticked');
});

test('a layout with rules that cannot be checked has no tick box, except where it was chosen earlier, so it can be taken off', async () => {
  const reason = "a rule can't be checked, because no folder can be given the pattern needed: RQ-notes needs the pattern PG-site (site_{n})";
  const available = [PROFILES[0], { ...PROFILES[1], id: 'my-layout', source: 'user', ok: false, reason }];
  const free = open((await setUp({ layouts: [{ ...DATA(), available, profiles_dir: DIR_OK }] })).host);
  assert.equal(free.querySelector('[data-fs-layout-pick="my-layout"]'), null);
  assert.equal(text(free.querySelector('[data-fs-layout-profile-row="my-layout"] [data-fs-layout-reason]')), reason);
  const held = open((await setUp({ layouts: [{ ...DATA(['my-layout'], '2026-12-02'), available, profiles_dir: DIR_OK }] })).host);
  const pick = held.querySelector('[data-fs-layout-pick="my-layout"]');
  assert.ok(pick.checked && !pick.disabled);
  assert.match(text(held.querySelector('[data-fs-layout-profile-row="my-layout"]')), /cannot be chosen/);
  pick.checked = false;
  pick.dispatchEvent(new globalThis.window.Event('change', { bubbles: true }));
  assert.equal(held.querySelector('[data-fs-act="layout-save"]').disabled, false, 'taking it off can be saved');
  const reused = [PROFILES[0], { ...PROFILES[0], source: 'user', ok: false, reason: 'also a shipped profile' }];
  const both = open((await setUp({ layouts: [{ ...DATA(['alpha-sweep'], '2026-12-02'), available: reused, profiles_dir: DIR_OK }] })).host);
  assert.equal(both.querySelectorAll('[data-fs-layout-pick="alpha-sweep"]').length, 1, 'one tick box per id');
});

test('a result says which rules were not checked, beside the score; one without them says nothing', async () => {
  const { layoutResultHtml } = await import('/static/next/fs-layout-profiles.js');
  const draw = (b) => { const el = globalThis.document.createElement('div');
    el.innerHTML = layoutResultHtml(STEP({ results: [RESULT({ values: { ...RESULT().values, Profiles: JSON.stringify([b]) } })] })); return el; };
  const said = draw(checkedBlock({ uncheckable_rules: [{ rule_id: 'RQ-notes', kind: 'required', patterns: ['PG-site'], names: ['site_{n}'] }] }))
    .querySelector('[data-fs-layout-uncheckable]');
  assert.match(text(said), /RQ-notes can't be checked: no folder can be given the pattern PG-site \(site_\{n\}\)/);
  assert.match(text(said), /The score says nothing about these rules/);
  assert.equal(draw(checkedBlock()).querySelector('[data-fs-layout-uncheckable]'), null);
});

test('the words do not say the result is never published', async () => {
  const { LAYOUT_WORDS } = await import('/static/next/fs-layout-profiles.js');
  assert.doesNotMatch(LAYOUT_WORDS.basis, /never published|stays here/);
  assert.match(LAYOUT_WORDS.basis, /If Egeria can't survey this folder, the result can be published from Curate/);
});

test('the folder of the owner\'s own profiles is said in words: unset, missing, in use', async () => {
  for (const [dir, cls] of [[{ state: 'not_set', path: '', words: 'no user profiles directory set (LAYOUT_PROFILES_DIR): only the shipped profiles are listed' }, 'text-ink-muted'],
    [{ state: 'missing', path: '/synthetic/gone', words: 'the user profiles directory /synthetic/gone is set but does not exist' }, 'text-state-warn'],
    [DIR_OK, 'text-ink-muted']]) {
    const { host } = await setUp({ layouts: [{ ...DATA(), profiles_dir: dir }] });
    const line = open(host).querySelector('[data-fs-layout-dir]');
    assert.equal(line.dataset.fsLayoutDir, dir.state);
    assert.equal(text(line), dir.words);
    assert.ok(line.classList.contains(cls), `${dir.state}: ${line.className}`);
  }
});

test('a shipped row whose id a profile of the owner\'s own reuses says so, and can still be ticked', async () => {
  const note = "a profile of your own uses this id too (/synthetic/profiles/beta-dataset.yaml); yours is refused, and this shipped profile is the one used";
  const available = [
    PROFILES[0],
    { ...PROFILES[1], source: 'shipped', ok: true, reason: '', shadowed_by: ['/synthetic/profiles/beta-dataset.yaml'], note },
    { id: 'beta-dataset', source: 'user', path: '/synthetic/profiles/beta-dataset.yaml', ok: false,
      reason: "profile id 'beta-dataset' is also a shipped profile; a profile of your own needs an id of its own", version: '', status: '',
      applies_to: '', declares_conformance: false, words: '', shadowed_by: [], note: '' },
  ];
  const { host } = await setUp({ layouts: [{ ...DATA(), available, profiles_dir: DIR_OK }] });
  const sec = open(host);
  const shipped = sec.querySelector('[data-fs-layout-profile-row="beta-dataset"][data-fs-layout-source="shipped"]');
  assert.equal(text(shipped.querySelector('[data-fs-layout-note]')), note);
  assert.ok(shipped.querySelector('[data-fs-layout-pick="beta-dataset"]'), 'the shipped profile can still be ticked');
  assert.ok(sec.querySelector('[data-fs-layout-profile-row="beta-dataset"][data-fs-layout-source="user"][data-fs-layout-unavailable]'));
  assert.equal(sec.querySelector('[data-fs-layout-profile-row="alpha-sweep"] [data-fs-layout-note]'), null, 'no note where nothing reuses the id');
});

test('a block that checked nothing says so, with no score and no "findings 0", kept results included', async () => {
  const { layoutResultHtml } = await import('/static/next/fs-layout-profiles.js');
  const el = globalThis.document.createElement('div');
  const b = checkedBlock({ score: 1, headline: '100% conformant; 0 findings', checked: 0, conformant: 0, findings_total: 0, rules: [], rules_more: 0 });
  el.innerHTML = layoutResultHtml(STEP({ results: [RESULT({ summary: '', values: { ...RESULT().values, Profiles: JSON.stringify([b]) } })] }));
  const block = el.querySelector('[data-fs-layout-block="alpha-sweep"]');
  assert.equal(block.dataset.fsLayoutState, 'nothing_checked');
  assert.match(block.textContent, /nothing was checked: this layout covers nothing/);
  assert.doesNotMatch(block.textContent, /100%|findings 0|conformant/);
});
