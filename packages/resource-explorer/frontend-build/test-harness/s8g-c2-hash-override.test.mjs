/** Behavior: S8g C2, "Go beyond the limits…" under a capped hash pass. W2b part 3 (G-3): it sits on the steps the cap
 *  limits, Assessment's content hashes and Duplicate files; Scouting's walk measures keep a one-line pointer.
 *
 *  Real fs-survey.js, confirm-dialog.js and re-api.js against a jsdom DOM; only fetch is stubbed.
 *
 *  - offered only under a capped pass: it says what it reads and how long, and offers its press;
 *  - the press asks once, in the server's own words (the cost, the source, the ceiling); Cancel starts nothing;
 *  - "yes" posts once and says it runs in the background;
 *  - a caller who may not sees the cap and the server's reason, never the press;
 *  - a pass running now shows its own line and a Cancel that posts the cancel;
 *  - a failed read of the offer is said, never a silent absence;
 *  - a full pass offers nothing.
 */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { makeDomEnvironment, ensureLoaderRegistered } from './dom-harness.mjs';
import { autoAnswerConfirm } from './confirm-kit.mjs';

const tick = (ms = 40) => new Promise((r) => setTimeout(r, ms));
const text = (el) => el.textContent.replace(/\s+/g, ' ').trim();

const RE = { state: 're_only', sentence: 'only Resource Explorer can read this path · checked 2026-12-14', checked_date: '2026-12-14',
  surveyor: 'Resource Explorer', why: '', decided: true, path: '/x/tree' };
const CAPPED = { state: 'capped', percent_bytes: '5%', words: 'capped: covers 5% of bytes · hashed 120 of 2,400 files' };
const FULL = { state: 'full', percent_bytes: '100%', words: 'full: every file under the limit was hashed · covers 100% of bytes' };
const EXT = (coverage) => ({
  run_id: '2026-12-14T10:00:00', surveyed_at: '2026-12-14T10:00:00', led_by: 're', capped_words: '',
  folders: { folders_with_files: 3, deepest_folder_depth: 1, largest_folders: [], depth_histogram: [] },
  owners: { distinct_owners: 1, distinct_groups: 1, world_readable_files: 0 }, modes: { '0644': 2400 },
  hashing: { algorithm: 'SHA-256', limit_bytes: 10485760, off: false, hashed_files: 120, hashed_bytes: 1000, over_limit_files: 0,
    secret_named_files: 0, symlink_files: 0, unreadable_files: 0, over_budget_files: 2280, coverage },
  narratives_summary: { folders: 3, folders_with_narrative: 0, files_read: 0, stopped_at_read_cap: false, read_cap: 1000 },
  narratives: [], narratives_not_shown: 0, not_walked_by_name: {}, rows: { kept: true, files: 2400, runs_kept: 1, error: '' },
  report_guid: '', published: false, publish: null,
});
const VIEW = (coverage) => ({ state: 'measured', reach: RE, leads: RE.surveyor, surveyor: 'Resource Explorer',
  surveyed_at: '2026-12-14T10:00:00', report_guid: '', published: false, publish: null, report_sentence: '', detail_lines: [], limits: null,
  extensions: EXT(coverage), results: { measured: true, counts: { files: 2400 }, times: {}, file_types: [], extensions: [],
    inaccessible: { count: 0, listed: [], requested: false } }, derived: { steps: [] }, stage_surveys: STAGE_SURVEYS });
// Assessment's steps where Resource Explorer leads (filesystem_stage_surveys.STEPS), with their plan ids.
const STEP = (id, label, kind = 'analysis') => ({ id, n: 0, label, kind, cost_words: 'reads every file', estimate: { words: 'not measured yet' } });
const STAGE_SURVEYS = { rule: 'any survey can run at any stage', threshold_minutes: 10, stages: [
  { stage: 'scouting', label: 'Scouting', default: true, ask: false, estimate: { words: 'not measured yet' },
    steps: [STEP('check', 'Check', 'check'), STEP('walk', 'Detail every file (names, sizes and times only)', 'press')] },
  { stage: 'assessment', label: 'Assessment', default: false, ask: false, estimate: { words: 'not measured yet' },
    steps: [STEP('hashes', 'Content hashes', 'press'), STEP('suggest', 'Layout suggestions (from names)'), STEP('layout', 'Layout conformance'),
      STEP('permissions', 'Permissions'), STEP('duplicates', 'Duplicate files'), STEP('activity', 'File activity')] }] };
const CONFIRM = 'One run only: hashes 2,280 files (38.0 GB) the last pass did not. Time: not measured here yet; could take hours. '
  + 'It reads from the source over SMB; writes nothing. Files already hashed are not read again; files with secret-looking names are '
  + 'still skipped. Ceiling: at most 100.0 GB or about 8 hours of hashing (the default). You can cancel it at any time and keep what is done.';
const OFFER = (over = {}) => ({ offered: true, can_press: true, refusal: '', running: null, press: 'survey', files: 2280,
  bytes: 38_000_000_000, what: 'hashes 2,280 files (38.0 GB) the last pass did not', estimate: 'not measured here yet; could take hours',
  source: 'reads from the source over SMB; writes nothing', ceiling: 'at most 100.0 GB or about 8 hours of hashing', confirm: CONFIRM, ...over });

function backend({ view = VIEW(CAPPED), offer = OFFER(), offerFails = false } = {}) {
  const calls = [];
  globalThis.fetch = async (url, options = {}) => {
    const u = String(url);
    const method = (options.method || 'GET').toUpperCase();
    calls.push({ method, url: u });
    const ok = (b) => ({ ok: true, status: 200, json: async () => b });
    if (method === 'GET' && /\/folder-survey$/.test(u)) return ok(view);
    if (method === 'GET' && /\/hash-beyond-limits$/.test(u)) {
      if (offerFails) return { ok: false, status: 500, json: async () => ({ detail: 'the registry could not be read' }) };
      return ok(offer);
    }
    if (method === 'POST' && /\/hash-beyond-limits$/.test(u)) return ok({ status: 'started', activity_id: 'act-1', run_id: 'r-1' });
    if (method === 'POST' && /\/hash-beyond-limits\/cancel$/.test(u)) {
      return ok({ status: 'cancelling', activity_id: 'act-1', words: 'cancelling: hashing stops at the next file; what is done is kept' });
    }
    if (method === 'GET' && /\/api\/activity\/\?/.test(u)) return ok([]);
    return ok({});
  };
  return calls;
}

async function setUp(opts = {}, stage = 'assessment') {
  const { document, window } = makeDomEnvironment();
  const calls = backend(opts);
  ensureLoaderRegistered();
  globalThis.location = window.location; globalThis.getComputedStyle = window.getComputedStyle.bind(window); globalThis.history = window.history;
  const api = await import('/static/re-api.js');
  api.clearCache();
  const app = await import('/static/next/app.js');
  app.state.me = { user_id: 'cora' };
  const fs = await import('/static/next/fs-survey.js');
  const host = document.createElement('div');
  document.body.appendChild(host);
  await fs.mountFolderSurvey(host, 'share', { stage });
  await tick(120);
  return { host, calls, document };
}
const line = (host) => host.querySelector('[data-fs-stage-step="hashes"] [data-fs-hash-override]');
const posts = (calls, re) => calls.filter((c) => c.method === 'POST' && re.test(c.url));

test('under a capped pass it says what it reads and how long, and offers its press', async () => {
  const { host } = await setUp();
  const l = line(host);
  assert.equal(l.dataset.fsHashOverride, 'offered');
  assert.match(text(l), /hashes 2,280 files \(38\.0 GB\) the last pass did not · not measured here yet; could take hours/);
  assert.equal(text(l.querySelector('[data-fs-hash-override-act="start"]')), 'Go beyond the limits…');
});

test('the press asks once in the server\'s words; Cancel starts nothing; yes posts once', async () => {
  const s = await setUp();
  const no = autoAnswerConfirm(s.document, { answer: false });
  line(s.host).querySelector('[data-fs-hash-override-act="start"]').click();
  await tick(150);
  no.stop();
  assert.equal(no.asked.length, 1);
  assert.match(no.asked[0], /^Go beyond the hashing limits for one run\?/);
  assert.ok(no.asked[0].includes(CONFIRM), 'the cost, the source and the ceiling, as the server said them');
  assert.equal(posts(s.calls, /\/hash-beyond-limits$/).length, 0, 'nothing started');
  const yes = autoAnswerConfirm(s.document, { answer: true });
  line(s.host).querySelector('[data-fs-hash-override-act="start"]').click();
  await tick(150);
  yes.stop();
  assert.equal(posts(s.calls, /\/hash-beyond-limits$/).length, 1);
  assert.match(text(line(s.host)), /started: it runs in the background, and Resource Explorer Home shows its progress/);
});

test('a caller who may not sees the cap and the reason, never the press', async () => {
  const why = 'Only the owner of an investigation that holds this file system, or a member of ResourceExplorerCurators or ResourceExplorerAdmins, can go beyond the hashing limits.';
  const { host } = await setUp({ offer: OFFER({ can_press: false, refusal: why, refusal_kind: 'rights' }) });
  assert.equal(line(host).dataset.fsHashOverride, 'refused');
  assert.match(text(line(host)), new RegExp(`Going beyond the limits: ${why.replace(/[.?]/g, '\\$&')}`));
  assert.equal(host.querySelector('[data-fs-hash-override-act]'), null);
  assert.match(text(host.querySelector('[data-fs-stage-step="hashes"] [data-fs-step-coverage]')), /capped: covers 5% of bytes/, 'the cap is said on the step');
});

test('a pass running now shows its line and a Cancel that posts the cancel', async () => {
  const s = await setUp({ offer: OFFER({ running: { activity_id: 'act-1', words: 'hashing beyond the limits: 400 of 2,280 files' } }) });
  assert.equal(line(s.host).dataset.fsHashOverride, 'running');
  assert.match(text(line(s.host)), /Going beyond the limits: hashing beyond the limits: 400 of 2,280 files/);
  line(s.host).querySelector('[data-fs-hash-override-act="cancel"]').click();
  await tick(100);
  assert.equal(posts(s.calls, /\/hash-beyond-limits\/cancel$/).length, 1);
  assert.match(text(line(s.host)), /cancelling: hashing stops at the next file; what is done is kept/);
});

test('a failed read of the offer is said', async () => {
  const { host } = await setUp({ offerFails: true });
  assert.equal(line(host).dataset.fsHashOverride, 'error');
  assert.match(text(line(host)), /could not read whether a pass beyond the limits can run/);
});

test('a full pass offers nothing, and the offer is not even asked for', async () => {
  const { host, calls } = await setUp({ view: VIEW(FULL) });
  assert.equal(line(host), null);
  assert.equal(calls.filter((c) => /\/hash-beyond-limits/.test(c.url)).length, 0);
});

test('W2b G-3: the offer sits on the content-hash step and on Duplicate files; Scouting keeps a pointer', async () => {
  const { host } = await setUp();
  for (const id of ['hashes', 'duplicates']) {
    assert.equal(host.querySelector(`[data-fs-stage-step="${id}"] [data-fs-hash-override]`).dataset.fsHashOverride, 'offered', id);
  }
  for (const id of ['suggest', 'layout', 'permissions', 'activity']) assert.equal(host.querySelector(`[data-fs-stage-step="${id}"] [data-fs-hash-override]`), null, id);
  const scouting = (await setUp({}, 'scouting')).host;
  assert.equal(scouting.querySelector('[data-fs-hash-override="offered"]'), null, 'no press on Scouting');
  assert.match(text(scouting.querySelector('[data-fs-hash-override="elsewhere"]')), /offered on Assessment, on its content-hash step/);
});
