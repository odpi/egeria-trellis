/** Behavior: RE layout L5, "Compare with Egeria" in the Layout profiles section (GET/POST /layout-compare).
 *
 *  Real fs-survey.js, fs-layout-profiles.js and re-api.js against a jsdom DOM; only fetch is stubbed. Every name here is
 *  SYNTHETIC.
 *
 *  - a stored comparison is said as of when it ran, never as the folder now: Agree, Known gap and Disagreement counts,
 *    with the lists on demand (closed), and both scores with their formulas, on separate lines, never blended;
 *  - an absence state is said in its own words, with no counts and never "0 disagreements"; where it helps, the card
 *    says to run Egeria's folder survey again;
 *  - Known gap is a count only when Resource Explorer's own check ran for the profile, labelled with that check's time;
 *    otherwise the check's own words, never "0";
 *  - a chosen profile with no stored comparison says "not compared yet" and offers the press;
 *  - the press asks for a queued run, follows its activity row, and re-reads; loading the card writes nothing;
 *  - a comparison that cannot be read is said, and the rest of the section stands.
 */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { makeDomEnvironment, ensureLoaderRegistered } from './dom-harness.mjs';

const tick = (ms = 40) => new Promise((r) => setTimeout(r, ms));
const text = (el) => el.textContent.replace(/\s+/g, ' ').trim();

const REACH = { state: 'egeria', sentence: 'Egeria can read this path · checked 2026-12-10', surveyor: 'Egeria', decided: true };
const PROFILES = ['alpha-sweep', 'beta-dataset'].map((id) => ({ id, version: '1.0', status: 'stable', applies_to: 'any',
  declares_conformance: true, words: `A synthetic ${id} layout.`, source: 'shipped', ok: true }));
const DATA = { slug: 'lab', chosen: ['alpha-sweep', 'beta-dataset'], available: PROFILES, changed_at: '' };
const VIEW = { state: 'none', reach: REACH, leads: REACH.surveyor, surveyor: '', extensions: { rows: { kept: true, files: 40 }, led_by: 'egeria' },
  file_profiles: null, price: { priced: false, words: 'not priced' }, derived: { steps: [] } };

const EGERIA_FORMULA = "Egeria: (checks - violations) * 100 // checks, a check being each entry and each missing required segment";
const RESULT = {
  state: 'compared', compared: true, report_guid: 'rep-1', counts: { agree: 2, known_gap: 1, disagreement: 1 },
  agree: [
    { finding_id: 'f1', violationType: 'MISSING_REQUIRED', offendingPath: 'campaign=x', resource_explorer: {}, egeria: { expectedPattern: 'kpis.json' } },
    { finding_id: 'f2', violationType: 'UNEXPECTED_DIRECTORY', offendingPath: 'campaign=x/dp_7_bad', resource_explorer: {}, egeria: {},
      hint: { hint: 'misnamed', looks_like: 'PG-dp-any' } }],
  known_gap: [{ gap: 5, owner: 'the project owner, then Egeria', path: 'campaign=x/notes.bin', kind: 'content-type', status: 'mismatch' }],
  disagreement: [{ finding_id: 'f3', violationType: 'UNEXPECTED_FILE', offendingPath: 'campaign=x/stray.txt', only: 'egeria' }],
  scores: { egeria: { score: 92, checked: 42, violations: 3, formula: EGERIA_FORMULA },
    resource_explorer_parity: { score: 95, checked: 42, violations: 2, formula: 'the same formula, over Resource Explorer\'s own reading of the folder' } },
  count_note: '',
  re_check: { state: 'checked', run_id: '2026-12-11T00:30:00+00:00', words: '' },
};
const STORED = { profile_id: 'alpha-sweep', stored: true, profile_version: '1.0', state: 'compared',
  compared_at: '2026-12-11T02:10:00+00:00', report_guid: 'rep-1', report_time: '2026-12-11T01:40:00+00:00',
  layout_qualified_name: 'TrellisRE::DirectorySchemaType::alpha-sweep::1.0::abcd1234', egeria_fingerprint: 'a'.repeat(64),
  re_fingerprint: 'a'.repeat(64), counts: RESULT.counts, result: RESULT };
const NO_FP_WORDS = "Not comparable: Egeria's survey ran without change detection, so it can't be shown that both engines saw the same folder: run Egeria's folder survey again";
const ABSENT = { profile_id: 'beta-dataset', stored: true, profile_version: '1.0', state: 'no_fingerprint',
  compared_at: '2026-12-11T02:11:00+00:00', report_guid: 'rep-1', report_time: '2026-12-11T01:40:00+00:00', counts: {},
  result: { state: 'no_fingerprint', words: NO_FP_WORDS, compared: false } };
const NOT_YET = { profile_id: 'beta-dataset', stored: false, state: 'not_compared_yet', words: 'Not compared yet: press Compare with Egeria' };
const CMP = (rows) => ({ slug: 'lab', profiles: rows });

let CALLS;
let STATE;
function backend() {
  CALLS = [];
  globalThis.fetch = async (url, options = {}) => {
    const u = String(url);
    const method = (options.method || 'GET').toUpperCase();
    CALLS.push({ u, method, body: options.body ? JSON.parse(options.body) : null });
    const ok = (b) => ({ ok: true, status: 200, json: async () => b });
    if (method === 'GET' && /\/folder-survey$/.test(u)) return ok(VIEW);
    if (method === 'GET' && /\/layout-profiles$/.test(u)) return ok(DATA);
    if (method === 'GET' && /\/layout-drift$/.test(u)) return ok({ state: 'no_runs', words: 'not compared', profiles: [] });
    if (method === 'GET' && /\/layout-publish$/.test(u)) return ok({ slug: 'lab', blocked: '', profiles: [] });
    if (method === 'GET' && /\/layout-compare$/.test(u)) {
      if (STATE.readFails) return { ok: false, status: 500, statusText: 'Server Error', json: async () => ({ detail: 'synthetic: registry down' }), text: async () => 'synthetic: registry down' };
      return ok(STATE.read);
    }
    if (method === 'POST' && /\/layout-compare$/.test(u)) return ok(STATE.press);
    if (method === 'GET' && /\/api\/activity\/act-9$/.test(u)) return ok(STATE.activity);
    return ok({});
  };
}

async function setUp(read, { press = null, activity = null, readFails = false } = {}) {
  STATE = { read, press, activity, readFails };
  const { document, window } = makeDomEnvironment();
  backend();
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
  return { host };
}
const row = (host, id) => host.querySelector(`[data-fs-compare-row="${id}"]`);
const writes = () => CALLS.filter((c) => c.method !== 'GET');

test('a stored comparison: as of when it ran, counts with the lists on demand, both scores apart', async () => {
  const { host } = await setUp(CMP([STORED, NOT_YET]));
  const block = host.querySelector('[data-fs-compare]');
  assert.match(text(block), /^Compare with Egeria\s*compares Egeria's newest folder survey .* writes nothing to Egeria/);
  const a = row(host, 'alpha-sweep');
  assert.equal(a.dataset.fsCompareState, 'compared');
  assert.equal(text(a.querySelector('[data-fs-compare-as-of]')),
    "as of 2026-12-11 02:10 UTC · Egeria's survey of 2026-12-11 01:40 UTC · a past result, not the folder now");
  const counts = Object.fromEntries([...a.querySelectorAll('[data-fs-compare-count]')]
    .map((el) => [el.dataset.fsCompareCount, text(el.querySelector('summary') || el)]));
  assert.match(counts.agree, /^Agree 2 · show 2$/);
  assert.match(counts.known_gap, /^Known gap 1 · from Resource Explorer's check of 2026-12-11 00:30 UTC · show 1$/);
  assert.match(counts.disagreement, /^Disagreement 1 · show 1$/);
  for (const d of a.querySelectorAll('details[data-fs-compare-count]')) assert.equal(d.open, false, 'the lists are on demand');
  const agree = [...a.querySelectorAll('[data-fs-compare-list="agree"] li')].map(text);
  assert.deepEqual(agree, ['campaign=x/kpis.json · missing', 'campaign=x/dp_7_bad · unexpected folder · looks like a misnamed PG-dp-any']);
  assert.match(text(a.querySelector('[data-fs-compare-list="disagreement"]')), /campaign=x\/stray\.txt · unexpected file · Egeria only/);
  assert.match(text(a.querySelector('[data-fs-compare-list="known_gap"]')), /campaign=x\/notes\.bin · content-type · gap 5 · the project owner, then Egeria/);
  const eg = text(a.querySelector('[data-fs-compare-score="egeria"]'));
  const re = text(a.querySelector('[data-fs-compare-score="resource_explorer"]'));
  assert.equal(eg, `Egeria's score 92 (42 checked, 3 violations) · ${EGERIA_FORMULA}`);
  assert.equal(re, "Resource Explorer's parity score 95 (42 checked, 2 violations) · the same formula, over Resource Explorer's own reading of the folder");
  assert.ok(a.querySelector('[data-fs-act="layout-compare"]'), 'the press is offered again');
  assert.deepEqual(writes(), [], 'loading the card writes nothing');
});

test('an absence state is said in its own words, with no counts, and points at the survey', async () => {
  const { host } = await setUp(CMP([STORED, ABSENT]));
  const b = row(host, 'beta-dataset');
  assert.equal(b.dataset.fsCompareState, 'no_fingerprint');
  assert.match(text(b.querySelector('[data-fs-compare-words]')), new RegExp(NO_FP_WORDS.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')));
  assert.equal(b.querySelector('[data-fs-compare-count]'), null, 'no counts for a comparison that did not run');
  assert.doesNotMatch(text(b), /0 disagreements?|Disagreement 0/);
  assert.match(text(b.querySelector('[data-fs-compare-run-survey]')), /^Run Egeria's folder survey \(on Scouting\)/);
  assert.match(text(b.querySelector('[data-fs-compare-as-of]')), /^as of 2026-12-11 02:11 UTC/);
});

test('a chosen profile never compared says so and offers the press', async () => {
  const { host } = await setUp(CMP([NOT_YET]));
  const b = row(host, 'beta-dataset');
  assert.equal(b.dataset.fsCompareState, 'not_compared_yet');
  assert.match(text(b), /Not compared yet: press Compare with Egeria/);
  assert.equal(b.querySelector('[data-fs-compare-as-of]'), null);
  assert.equal(text(b.querySelector('[data-fs-act="layout-compare"]')), 'Compare with Egeria');
});

test('the press asks for a queued run, follows it, and the card re-reads the stored result', async () => {
  const { host } = await setUp(CMP([NOT_YET]), {
    press: { status: 'started', slug: 'lab', press: 'layout-compare', activity_id: 'act-9', run_id: 'r-9' },
    activity: { id: 'act-9', status: 'ok', summary: 'Compare layout with Egeria (beta-dataset) · by tester · beta-dataset: 2 agree',
      detail: JSON.stringify({ press: 'Compare layout with Egeria (beta-dataset)', press_id: 'layout-compare', stage: 'finished' }) } });
  STATE.read = CMP([{ ...STORED, profile_id: 'beta-dataset' }]);
  row(host, 'beta-dataset').querySelector('[data-fs-act="layout-compare"]').click();
  await tick(200);
  const [sent] = writes();
  assert.match(sent.u, /\/api\/filesystems\/lab\/layout-compare$/);
  assert.deepEqual(sent.body, { profile_id: 'beta-dataset', queued: true });
  assert.ok(CALLS.some((c) => c.method === 'GET' && /\/api\/activity\/act-9$/.test(c.u)), 'the run is followed');
  assert.equal(row(host, 'beta-dataset').dataset.fsCompareState, 'compared');
  assert.equal(host.querySelector('[data-fs-compare-error]'), null);
});

test('a refused press says the server\'s reason', async () => {
  const { host } = await setUp(CMP([NOT_YET]));
  globalThis.fetch = ((orig) => async (url, options = {}) => {
    if (/\/layout-compare$/.test(String(url)) && (options.method || 'GET') === 'POST') {
      return { ok: false, status: 400, statusText: 'Bad Request', json: async () => ({ detail: 'beta-dataset is not a chosen layout profile of lab' }), text: async () => 'beta-dataset is not a chosen layout profile of lab' };
    }
    return orig(url, options);
  })(globalThis.fetch);
  row(host, 'beta-dataset').querySelector('[data-fs-act="layout-compare"]').click();
  await tick(120);
  assert.match(text(host.querySelector('[data-fs-compare-error]')), /not a chosen layout profile/);
});

test('a comparison that cannot be read is said, and the rest of the section stands', async () => {
  const { host } = await setUp(null, { readFails: true });
  assert.match(text(host.querySelector('[data-fs-compare-read-failed]')), /^the comparison could not be read: .*synthetic: registry down/);
  assert.ok(host.querySelector('[data-fs-layout-profile-row="alpha-sweep"]'), 'the profiles list still draws');
});

test('with no kept Resource Explorer check, Known gap says so instead of a count', async () => {
  const words = "Resource Explorer's own check hasn't run for this profile";
  const result = { ...RESULT, counts: { ...RESULT.counts, known_gap: null }, known_gap: [],
    re_check: { state: 'no_run', run_id: '', words } };
  const { host } = await setUp(CMP([{ ...STORED, counts: result.counts, result }]));
  const gap = row(host, 'alpha-sweep').querySelector('[data-fs-compare-count="known_gap"]');
  assert.ok(gap.hasAttribute('data-fs-compare-gap-unknown'));
  assert.equal(text(gap), `Known gap · ${words}`);
  assert.doesNotMatch(text(gap), /\b0\b/);
});

// ── L5 fixes: which Resource Explorer number is which; several layout rules on one folder ─────────────────────────────
test("Resource Explorer's own check is a line of its own under the two scores, with the known gaps outside both", async () => {
  const result = { ...RESULT, re_check: { ...RESULT.re_check, check: { percent: 91, findings_total: 5, checked: 57, conformant: 52 } } };
  const { host } = await setUp(CMP([{ ...STORED, result }]));
  const scores = row(host, 'alpha-sweep').querySelector('[data-fs-compare-scores]');
  const lines = [...scores.children].map((el) => el.dataset.fsCompareScore);
  assert.deepEqual(lines, ['egeria', 'resource_explorer', 'own_check'], 'beneath both scores, never blended into them');
  assert.equal(text(scores.querySelector('[data-fs-compare-score="own_check"]')),
    "Resource Explorer's own check (alpha-sweep rules): 91%, 5 findings; the 1 known gap is not counted in either score above");
});

test("the own check line says one finding, and leaves out a known gap count of none", async () => {
  const result = { ...RESULT, counts: { ...RESULT.counts, known_gap: 0 }, known_gap: [],
    re_check: { ...RESULT.re_check, check: { percent: 97, findings_total: 1, checked: 40, conformant: 39 } } };
  const { host } = await setUp(CMP([{ ...STORED, counts: result.counts, result }]));
  assert.equal(text(row(host, 'alpha-sweep').querySelector('[data-fs-compare-score="own_check"]')),
    "Resource Explorer's own check (alpha-sweep rules): 97%, 1 finding");
});

test('no own check line without a kept check that ran for the profile, or without its score', async () => {
  const words = "Resource Explorer's own check hasn't run for this profile";
  for (const re_check of [{ state: 'no_run', run_id: '', words, check: { percent: 91, findings_total: 5 } },
    { state: 'checked', run_id: 'r', words: '' }, { state: 'checked', run_id: 'r', words: '', check: { percent: null, findings_total: 5 } }]) {
    const result = { ...RESULT, re_check };
    const { host } = await setUp(CMP([{ ...STORED, result }]));
    const a = row(host, 'alpha-sweep');
    assert.equal(a.querySelector('[data-fs-compare-score="own_check"]'), null, JSON.stringify(re_check));
    assert.doesNotMatch(text(a.querySelector('[data-fs-compare-scores]')), /own check/);
  }
});

test("what only Egeria reports is listed apart from Agree, by its reason", async () => {
  const only = (path, why) => ({ finding_id: path, violationType: 'UNEXPECTED_DIRECTORY', offendingPath: path, resource_explorer: {}, egeria: {}, only: 'egeria', why });
  const result = { ...RESULT, counts: { ...RESULT.counts, egeria_only: 3 }, full_check: { state: 'ran', words: '' },
    egeria_only: [only('x/a=1', 'incomplete'), only('x/a=2', 'incomplete'), only('x/run.log', 'hidden')] };
  const { host } = await setUp(CMP([{ ...STORED, counts: result.counts, result }]));
  const line = (why) => host.querySelector(`[data-fs-compare-count="egeria_only_${why}"]`);
  assert.match(text(line('incomplete')), /^Only Egeria reports this: the published layout is incomplete 2 · show 2\s?x\/a=1 · unexpected folder\s?x\/a=2 · unexpected folder$/);
  assert.match(text(line('hidden')), /^Only Egeria reports this: this layout tells Resource Explorer to leave it out 1 · show 1/);
  assert.match(text(host.querySelector('[data-fs-compare-count="agree"]')), /^Agree 2 /);
});

test("nothing is drawn for only Egeria when there is none or for an older comparison; a full check that did not run is said", async () => {
  for (const extra of [{}, { egeria_only: [], full_check: { state: 'ran', words: '' } }]) {
    const { host } = await setUp(CMP([{ ...STORED, result: { ...RESULT, ...extra } }]));
    assert.equal(host.querySelector('[data-fs-compare-count^="egeria_only"], [data-fs-compare-full-not-run]'), null);
  }
  const { host } = await setUp(CMP([{ ...STORED, result: { ...RESULT, egeria_only: [], full_check: { state: 'not_run', words: 'the full check could not run (synthetic)' } } }]));
  assert.equal(text(host.querySelector('[data-fs-compare-full-not-run]')), 'the full check could not run (synthetic)');
});

test("a layout that does not start here says so beside the two scores", async () => {
  const words = "Resource Explorer's own check didn't apply: this layout doesn't start at this folder";
  const result = { ...RESULT, counts: { ...RESULT.counts, known_gap: null }, known_gap: [], re_check: { state: 'not_here', run_id: 'r', words } };
  const { host } = await setUp(CMP([{ ...STORED, counts: result.counts, result }]));
  const scores = host.querySelector('[data-fs-compare-scores]');
  assert.equal(text(scores.firstElementChild), "This layout doesn't start at this folder, so neither score says how well the data follows it.");
  assert.equal(scores.querySelectorAll('[data-fs-compare-score]').length, 2, 'both engines ran, so both scores stay');
  assert.match(text(host.querySelector('[data-fs-compare-gap-unknown]')), /own check didn't apply/);
  const plain = await setUp(CMP([STORED]));
  assert.equal(plain.host.querySelector('[data-fs-compare-scores-not-here]'), null);
});

test('several layout rules: the rules are named and the card never sends the user to survey again', async () => {
  const words = "Not compared: Egeria's newest folder survey checked this folder against 2 layout rules "
    + "(trial-Nested-Campaign-Rule, trial-Nested-Readme-Rule), and none of them is this profile's";
  const two = { ...ABSENT, state: 'two_layout_checks',
    result: { state: 'two_layout_checks', compared: false, words, rules: ['trial-Nested-Campaign-Rule', 'trial-Nested-Readme-Rule'] } };
  const { host } = await setUp(CMP([STORED, two]));
  const b = row(host, 'beta-dataset');
  assert.equal(b.dataset.fsCompareState, 'two_layout_checks');
  assert.match(text(b.querySelector('[data-fs-compare-words]')), /trial-Nested-Campaign-Rule, trial-Nested-Readme-Rule\), and none of them is this profile's/);
  assert.equal(b.querySelector('[data-fs-compare-run-survey]'), null);
  assert.doesNotMatch(text(b), /survey again|Run Egeria's folder survey/);
});

test('a known gap Egeria caught under a nested rule is listed apart, naming the rule and its folder', async () => {
  const dp4 = 'campaign=x/dp=004';
  const result = { ...RESULT, counts: { ...RESULT.counts, caught_elsewhere: 1 },
    caught_elsewhere: [{ gap: 1, finding_id: 'g4', path: `${dp4}/kpis.json`, kind: 'structure', status: 'missing',
      caught_by: { rule: 'trial-Design-Point-Rule', folder: dp4, egeria: { violationType: 'MISSING_REQUIRED', offendingPath: dp4, expectedPattern: 'kpis.json' } } }],
    re_check: { ...RESULT.re_check, check: { percent: 91, findings_total: 5 } } };
  const { host } = await setUp(CMP([{ ...STORED, counts: result.counts, result }]));
  const a = row(host, 'alpha-sweep');
  const caught = a.querySelector('[data-fs-compare-count="caught_elsewhere"]');
  assert.match(text(caught.querySelector('summary')), /^Caught by Egeria under another layout-standard rule 1 · show 1$/);
  assert.equal(caught.open, false);
  assert.equal(text(caught.querySelector('li')), `${dp4}/kpis.json · structure missing · trial-Design-Point-Rule on ${dp4}`);
  assert.doesNotMatch(text(a.querySelector('[data-fs-compare-list="known_gap"]')), /kpis\.json/, 'not a known gap');
  assert.equal(text(a.querySelector('[data-fs-compare-score="own_check"]')),
    "Resource Explorer's own check (alpha-sweep rules): 91%, 5 findings; the 1 known gap and the 1 caught under another layout-standard rule are not counted in either score above");
});

test('nothing is drawn for caught findings when there are none', async () => {
  const result = { ...RESULT, counts: { ...RESULT.counts, caught_elsewhere: 0 }, caught_elsewhere: [] };
  const { host } = await setUp(CMP([{ ...STORED, counts: result.counts, result }]));
  assert.equal(row(host, 'alpha-sweep').querySelector('[data-fs-compare-count="caught_elsewhere"]'), null);
});

// ── Egeria's folder layout specification (0583): its findings alone, "conforms" apart from "no layout" ───────────────
const SPEC_WORDS = "Egeria's findings on their own: Egeria checked this folder against its folder layout specification. Not comparable: the folder has changed since Egeria's survey (2026-12-20): run Egeria's folder survey again";
const KINDS = ['MISSING_REQUIRED', 'UNEXPECTED_FILE', 'UNEXPECTED_DIRECTORY', 'TOO_MANY', 'MISNAMED', 'MISSING_CONTENT_FIELD',
  'INVALID_CONTENT_VALUE', 'UNREADABLE_CONTENT'];
const specRow = (findings) => ({ profile_id: 'alpha-sweep', stored: true, profile_version: '1.0', state: 'specification',
  compared_at: '2026-12-20T02:10:00+00:00', report_guid: 'rep-2', report_time: '2026-12-20T01:40:00+00:00',
  counts: { egeria_violations: findings.length },
  result: { state: 'specification', compared: false, words: SPEC_WORDS, findings,
    layout_specification: 'DataFolderLayoutSpecification::alpha-sweep::1.0',
    by_violation_type: Object.fromEntries(KINDS.map((k) => [k, findings.filter((f) => f.violationType === k).length])),
    scores: { egeria: { score: findings.length ? 80 : 100, checked: 10, unchecked: 2, violations: findings.length } } } });
const NO_LAYOUT_WORDS = 'No layout: this profile has no layout bound to the folder in Egeria, so there is nothing to compare and nothing conforms or fails';

test('a specification survey with violations: Egeria alone, every kind counted, each finding with its rule', async () => {
  const findings = [
    { violationType: 'MISNAMED', offendingPath: 'campaign=x/run-7.dat', expectedPattern: 'run-{n}.out', ruleId: 'alpha-sweep:names' },
    { violationType: 'MISSING_CONTENT_FIELD', offendingPath: 'campaign=x/params.json', expectedPattern: 'solver', ruleId: 'alpha-sweep:fields' }];
  const { host } = await setUp(CMP([specRow(findings)]));
  const a = row(host, 'alpha-sweep');
  assert.equal(a.dataset.fsCompareState, 'specification');
  assert.equal(text(a.querySelector('[data-fs-compare-spec-verdict="violations"]')), 'Egeria: 2 violations in 10 checks · score 80 (2 not checked)');
  assert.equal(a.querySelector('[data-fs-compare-spec-verdict="conforms"]'), null);
  assert.equal(text(a.querySelector('[data-fs-compare-spec-layout]')), 'checked against DataFolderLayoutSpecification::alpha-sweep::1.0');
  const kinds = [...a.querySelectorAll('[data-fs-compare-spec-type]')].map((li) => [li.dataset.fsCompareSpecType, text(li)]);
  assert.equal(kinds.length, 8, 'all eight kinds, 0 included');
  assert.deepEqual(kinds.find(([k]) => k === 'MISNAMED'), ['MISNAMED', 'misnamed · 1']);
  assert.deepEqual(kinds.find(([k]) => k === 'TOO_MANY'), ['TOO_MANY', 'more of these than the layout allows · 0']);
  const listed = [...a.querySelectorAll('[data-fs-compare-list="egeria_findings"] li')].map(text);
  assert.deepEqual(listed, ['campaign=x/run-7.dat · misnamed · rule alpha-sweep:names',
    'campaign=x/params.json · a required field is missing in the file · rule alpha-sweep:fields']);
  assert.equal(text(a.querySelector('[data-fs-compare-words]')), SPEC_WORDS);
  assert.doesNotMatch(text(a), /Agree|Disagreement|parity score/, 'nothing was compared');
  assert.deepEqual(writes(), []);
});

test('a specification survey that found nothing says conforms; a folder with no layout says no layout, never conforms', async () => {
  const noLayout = { profile_id: 'beta-dataset', stored: true, profile_version: '1.0', state: 'not_published',
    compared_at: '2026-12-20T02:11:00+00:00', report_guid: '', report_time: '', counts: {},
    result: { state: 'not_published', words: NO_LAYOUT_WORDS, compared: false } };
  const { host } = await setUp(CMP([specRow([]), noLayout]));
  const a = row(host, 'alpha-sweep');
  assert.equal(text(a.querySelector('[data-fs-compare-spec-verdict="conforms"]')), 'Egeria: conforms · no violations in 10 checks (2 not checked)');
  assert.match(text(a.querySelector('[data-fs-compare-count="egeria_findings"]')), /^Egeria found 0$/);
  const b = row(host, 'beta-dataset');
  assert.match(text(b.querySelector('[data-fs-compare-words]')), /^· No layout: /);
  assert.doesNotMatch(text(b), /conforms ·|score/);
  assert.equal(b.querySelector('[data-fs-compare-spec-verdict]'), null);
});

// Egeria counts every violation and lists only the first maxPathViolations (100 by default, 0 allowed).
const cappedRow = (total, listed) => {
  const r = specRow(Array.from({ length: listed }, (_, i) => ({ violationType: KINDS[i % 2], offendingPath: `run-${i}.dat`, ruleId: 'r' })));
  r.result.scores.egeria.violations = total;
  return r;
};

test('150 violations with 100 listed: the total is 150, and the kinds are of the first 100', async () => {
  const { host } = await setUp(CMP([cappedRow(150, 100)]));
  const a = row(host, 'alpha-sweep');
  assert.match(text(a.querySelector('[data-fs-compare-spec-verdict="violations"]')), /^Egeria: 150 violations/);
  assert.match(text(a.querySelector('[data-fs-compare-listed-of]')), /first 100 of its 150 violations/);
  assert.equal(text(a.querySelector('[data-fs-compare-spec-types] summary')), 'By kind, of the first 100 listed');
  assert.deepEqual([...a.querySelectorAll('[data-fs-compare-spec-type]')].map(text), ['missing · 50', 'unexpected file · 50'], 'no kind reads 0');
});

test('40 violations with none listed never reads as conforms or as none found', async () => {
  const { host } = await setUp(CMP([cappedRow(40, 0)]));
  const a = row(host, 'alpha-sweep');
  assert.equal(a.querySelector('[data-fs-compare-spec-verdict="conforms"]'), null);
  assert.match(text(a.querySelector('[data-fs-compare-spec-verdict="violations"]')), /^Egeria: 40 violations/);
  assert.match(text(a.querySelector('[data-fs-compare-listed-of]')), /lists none of its 40 violations/);
  assert.equal(a.querySelector('[data-fs-compare-spec-types]'), null);
  assert.equal(a.querySelector('[data-fs-compare-count="egeria_findings"]'), null);
});

test('no recorded count and an empty list is not said to conform; a whole list has no cut-short line', async () => {
  const { host } = await setUp(CMP([cappedRow(null, 0), { ...cappedRow(3, 3), profile_id: 'beta-dataset' }]));
  assert.ok(row(host, 'alpha-sweep').querySelector('[data-fs-compare-spec-verdict="not_recorded"]'));
  assert.equal(row(host, 'beta-dataset').querySelector('[data-fs-compare-listed-of]'), null);
});

test('a comparison with a cut-short list draws what is not in it apart from Disagreement', async () => {
  const result = { ...RESULT, counts: { ...RESULT.counts, not_listed: 1, egeria_listed: 100 },
    not_listed: [{ violationType: 'UNEXPECTED_FILE', offendingPath: 'late.dat', only: 'resource_explorer' }],
    scores: { ...RESULT.scores, egeria: { ...RESULT.scores.egeria, violations: 150 } } };
  const { host } = await setUp(CMP([{ ...STORED, counts: result.counts, result }]));
  const a = row(host, 'alpha-sweep');
  assert.match(text(a.querySelector('[data-fs-compare-listed-of]')), /first 100 of its 150/);
  assert.equal(text(a.querySelector('[data-fs-compare-list="not_listed"] li')), 'late.dat · unexpected file');
  assert.doesNotMatch(text(a.querySelector('[data-fs-compare-count="disagreement"]')), /late\.dat/);
});

// Live check, 2026-12-20: Compare's input is an Egeria survey newer than the publish (step_prerequisites). The card says
// it is missing, and the press asks before running the survey, the wait and Compare as ONE run; declined, nothing runs.
const NEEDS_SURVEY = { ...NOT_YET, profile_id: 'alpha-sweep', prerequisite: {
  why: "Egeria's newest folder survey of this folder ran before this layout was last published, so it did not check it",
  words: "Run Egeria's folder survey, then Wait for Egeria's survey report, then Compare layout with Egeria · 3 steps" } };

test('a missing survey is said beside Compare, and the press asks first; declined, nothing is written', async () => {
  const { host } = await setUp(CMP([NEEDS_SURVEY]));
  const a = row(host, 'alpha-sweep');
  assert.match(text(a.querySelector('[data-fs-compare-prereq-line]')),
    /^Egeria's newest folder survey of this folder ran before this layout was last published, so it did not check it · Compare offers to run Egeria's folder survey first$/);
  const btn = a.querySelector('[data-fs-act="layout-compare"]');
  assert.equal(btn.dataset.fsComparePrereq, NEEDS_SURVEY.prerequisite.words);
  btn.click();
  await tick();
  const dlg = host.ownerDocument.querySelector('[data-confirm-dialog]');
  assert.ok(dlg, 'the press asks before it runs anything');
  assert.match(text(dlg), /^Run Egeria's folder survey, then Wait for Egeria's survey report, then Compare layout with Egeria\?/);
  assert.match(text(dlg), /Egeria writes a new survey report; Compare writes nothing to Egeria/);
  dlg.querySelector('[data-confirm-no]').click();
  await tick();
  assert.deepEqual(writes(), [], 'declined: nothing runs');
});

test('accepted, the survey, the wait and Compare are ONE run of the prerequisite press, for this profile', async () => {
  const { host } = await setUp(CMP([NEEDS_SURVEY]));
  row(host, 'alpha-sweep').querySelector('[data-fs-act="layout-compare"]').click();
  await tick();
  host.ownerDocument.querySelector('[data-confirm-dialog] [data-confirm-yes]').click();
  await tick(80);
  const posts = writes();
  assert.equal(posts.length >= 1, true);
  assert.match(posts[0].u, /\/api\/filesystems\/lab\/with-prerequisites$/);
  assert.deepEqual(posts[0].body, { press: 'layout-compare', profile_id: 'alpha-sweep' });
  assert.equal(posts.filter((c) => /\/layout-compare$/.test(c.u)).length, 0, 'never Compare on its own');
});

// A specification survey compared with Resource Explorer's full check: the same groups, Egeria's checked and not checked.
const SPEC_COMPARED = (over = {}) => {
  const result = { state: 'compared', compared: true, layout_model: 'specification', report_guid: 'rep-3',
    layout_specification: 'DataFolderLayoutSpecification::alpha-sweep::1.0',
    counts: { agree: 1, disagreement: 2, egeria_only: 2, known_gap: 1, caught_elsewhere: 0 }, full_check: { state: 'ran', words: '' },
    agree: [{ finding_id: 'a1', violationType: 'MISNAMED', offendingPath: 'run-7', note: 'a rule of base-study' }],
    disagreement: [{ finding_id: 'd1', violationType: 'UNEXPECTED_FILE', offendingPath: 'x.txt', only: 'egeria' },
      { finding_id: 'd2', offendingPath: 'run-8/out.csv', kind: 'missing', only: 'resource_explorer', note: 'rule RQ-out' }],
    egeria_only: [{ finding_id: 'e1', violationType: 'UNEXPECTED_FILE', offendingPath: 'build/y', only: 'egeria', why: 'hidden' },
      { finding_id: 'e2', violationType: 'MISSING_CONTENT_FIELD', offendingPath: 'p.json', only: 'egeria', why: 'content' }],
    known_gap: [{ finding_id: 'g1', path: 'run-9/deck', kind: 'missing', status: 'missing', gap: null, note: 'rule RQ-deck · Egeria will not check RQ-deck: a reason' }],
    caught_elsewhere: [], looked_note: 'Egeria looked at 4 of 2,770 entries.',
    scores: { egeria: { score: 100, checked: 4, unchecked: 0, violations: 3, formula: "Egeria's own score" } }, ...over };
  return { ...STORED, state: 'compared', counts: result.counts, result };
};

test('a compared specification survey: both sides, what Egeria checked and did not, and how little it looked at', async () => {
  const { host } = await setUp(CMP([SPEC_COMPARED()]));
  const a = row(host, 'alpha-sweep');
  assert.equal(a.dataset.fsCompareState, 'compared');
  const list = (k) => [...a.querySelectorAll(`[data-fs-compare-list="${k}"] li`)].map(text);
  assert.deepEqual(list('agree'), ['run-7 · misnamed · a rule of base-study']);
  assert.deepEqual(list('disagreement'), ['x.txt · unexpected file · Egeria only', 'run-8/out.csv · missing · Resource Explorer only · rule RQ-out']);
  assert.deepEqual(list('egeria_only_hidden'), ['build/y · unexpected file']);
  assert.deepEqual(list('egeria_only_content'), ['p.json · a required field is missing in the file']);
  assert.deepEqual(list('known_gap'), ['run-9/deck · missing · rule RQ-deck · Egeria will not check RQ-deck: a reason']);
  assert.match(text(a.querySelector('[data-fs-compare-score="egeria"]')), /^Egeria's score 100 \(4 checked, 0 not checked, 3 violations\)/);
  assert.equal(a.querySelector('[data-fs-compare-score="resource_explorer"]'), null, 'there is no parity score to give');
  assert.match(text(a.querySelector('[data-fs-compare-scores] [data-fs-compare-note="looked_note"]')), /4 of 2,770/, 'beside the score');
  assert.doesNotMatch(text(a), /undefined|null|NaN/);
});

test('a specification survey of a changed folder says to survey again; one whose full check failed does not', async () => {
  const changed = specRow([]);
  changed.result.reason_state = 'changed';
  let { host } = await setUp(CMP([changed]));
  assert.match(text(row(host, 'alpha-sweep').querySelector('[data-fs-compare-run-survey]')), /^Run Egeria's folder survey/);
  ({ host } = await setUp(CMP([specRow([])])));
  assert.equal(row(host, 'alpha-sweep').querySelector('[data-fs-compare-run-survey]'), null);
});

test('a missing item is named: at the top, in a subfolder, by a pattern, and when no name was recorded', async () => {
  const missing = (offendingPath, egeria, resource_explorer = null) => ({ finding_id: `${offendingPath}${JSON.stringify(egeria)}`, violationType: 'MISSING_REQUIRED', offendingPath, egeria, resource_explorer });
  const agree = [missing('', { expectedPattern: 'README' }, { path: 'README', status: 'missing' }),
    missing('sub-01', { expectedPattern: 'anat/' }, { path: 'sub-01/anat/scan.nii', status: 'missing' }),
    missing('', { expectedPattern: 'sub-{sub:(?!x)[a-z]{2}\\}}_{ses:[0-9]+}/' }),
    missing('', {}, { path: 'CHANGES', status: 'missing' }),
    missing('', {}), missing('sub-02', {}),
    { finding_id: 'm', violationType: 'TOO_MANY', offendingPath: '', egeria: {}, resource_explorer: null },
    { finding_id: 'n', violationType: 'A_NEW_KIND', offendingPath: 'a.txt', egeria: {}, resource_explorer: null }];
  const { host } = await setUp(CMP([{ ...STORED, result: { ...RESULT, agree } }]));
  assert.deepEqual([...row(host, 'alpha-sweep').querySelectorAll('[data-fs-compare-list="agree"] li')].map(text), [
    'README · missing', 'sub-01/anat/ · missing', 'sub-{sub}_{ses}/ · missing', 'CHANGES · missing',
    'this folder · something required is missing here; its name was not recorded',
    'sub-02 · something required is missing here; its name was not recorded',
    'this folder · more of these than the layout allows', 'a.txt · A_NEW_KIND']);
});

test("Egeria's findings on their own name a missing item too", async () => {
  const { host } = await setUp(CMP([specRow([{ violationType: 'MISSING_REQUIRED', offendingPath: '', expectedPattern: 'participants.tsv', ruleId: 'alpha-sweep:need' }])]));
  assert.equal(text(row(host, 'alpha-sweep').querySelector('[data-fs-compare-list="egeria_findings"] li')), 'participants.tsv · missing · rule alpha-sweep:need');
});

test('every kind Egeria has is shown in words', async () => {
  const { COMPARE_WORDS } = await import('/static/next/fs-layout-profiles.js');
  for (const k of KINDS) assert.ok(COMPARE_WORDS.kinds[k], k);
});
