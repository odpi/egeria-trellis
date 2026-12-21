/** Behavior: TR-71 T71-1, a file system's slow presses queued (SYNTHETIC data only).
 *
 *  Real fs-survey.js, fs-press-queue.js and re-api.js against a jsdom DOM; only fetch is stubbed.
 *  - the five slow presses post `{queued: true}`; Check again, Publish, Read Egeria's reports and Derive do not;
 *  - the card shows ONE line in the run's own words: queued, started HH:MM, finished HH:MM · outcome, or failed · reason;
 *  - a press that could not be queued here (no activity id in the answer) behaves as it always did: no line, the result is read;
 *  - the person leaves and comes back: the mount finds the running press from its activity row and follows it to the end;
 *  - a press nobody claims within the bound says so and the presses come back (not busy for ever);
 *  - no new control and no number is added by the line (the T71-0 baseline is its own test).
 */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { makeDomEnvironment, ensureLoaderRegistered } from './dom-harness.mjs';

const tick = (ms = 40) => new Promise((r) => setTimeout(r, ms));
const text = (el) => el.textContent.replace(/\s+/g, ' ').trim();

const RE = { state: 're_only', sentence: 'only Resource Explorer can read this path · checked 2026-12-02', checked_date: '2026-12-02', surveyor: 'Resource Explorer', why: '', decided: true, path: '/x/tree' };
const EGERIA = { ...RE, state: 'egeria', surveyor: "Egeria's Folder Survey", sentence: 'Egeria can read /x/tree · verified 2026-12-02' };
const VIEW = (reach = RE) => ({ state: 'none', reach, leads: reach.surveyor, surveyor: '', results: null, price: { priced: false, words: 'not priced' },
  extensions: { led_by: reach === RE ? 're' : 'egeria', rows: { kept: true, files: 120 } },
  file_profiles: { price: { walk: true, words: '30 data files, 1.0 MB to read; about 1 s' }, run: null },
  narrative_docs: { price: { priced: true, files: 3, words: 'reads 3 narrative files in full (1.0 KB)' }, run: null },
  class_match: { price: { priced: true, columns: 12, files: 5, words: 'matches 12 columns of 5 profiled files' }, run: null },
  derived: { steps: [] } });

const entry = (stage, extra = {}) => ({ id: 'act-1', status: stage === 'finished' ? (extra.status || 'ok') : 'running', summary: extra.summary,
  detail: JSON.stringify({ press: extra.what, press_id: extra.press, by: 'dan', stage, queued_at: extra.queued_at || new Date().toISOString(), finished_at: '2026-12-02T14:03:00+00:00' }) });

/** `script`: the activity entries `/api/activity/act-1` answers in order (the last repeats); `answer`: what the press POST answers. */
function backend({ view = VIEW(), script = [], answer = null, running = [], views = null } = {}) {
  const calls = [];
  let a = 0; let v = 0;
  globalThis.fetch = async (url, options = {}) => {
    const u = String(url);
    const method = (options.method || 'GET').toUpperCase();
    const body = options.body ? JSON.parse(options.body) : undefined;
    calls.push({ method, url: u, body });
    const ok = (b) => ({ ok: true, status: 200, json: async () => b });
    if (method === 'GET' && /\/folder-survey$/.test(u)) return ok(views ? views[Math.min(v++, views.length - 1)] : view);
    if (method === 'GET' && /\/layout-profiles$/.test(u)) return ok({ slug: 'lab', chosen: [], available: [], changed_at: '' });
    if (method === 'GET' && /\/api\/activity\/\?/.test(u)) return ok(running);
    if (method === 'GET' && /\/api\/activity\/act-1$/.test(u)) return ok(script[Math.min(a++, script.length - 1)] || { id: 'act-1', status: 'ok', summary: 'done' });
    if (method === 'POST' && /\/(folder-survey|walk-extensions|file-profiles|narrative-docs|class-match)$/.test(u)) return ok(answer || { status: 'started', slug: 'lab', press: 'x', activity_id: 'act-1', run_id: 'r-1' });
    return ok({});
  };
  return calls;
}

async function setUp(opts = {}) {
  const { document, window } = makeDomEnvironment();
  const calls = backend(opts);
  ensureLoaderRegistered();
  globalThis.location = window.location; globalThis.getComputedStyle = window.getComputedStyle.bind(window); globalThis.history = window.history;
  const api = await import('/static/re-api.js');
  api.clearCache();
  const app = await import('/static/next/app.js');
  app.state.me = { user_id: 'dan' };
  const fs = await import('/static/next/fs-survey.js');
  const host = document.createElement('div');
  document.body.appendChild(host);
  await fs.mountFolderSurvey(host, 'lab');
  await tick();
  return { host, calls };
}
const press = (host, act) => host.querySelector(`[data-fs-act="${act}"]`);
const line = (host) => { const e = host.querySelector('[data-fs-queued]'); return e ? text(e) : ''; };

test('the five slow presses post queued:true; the others do not', async () => {
  const sent = [];
  for (const [act, re] of [['survey', /folder-survey$/], ['profile', /file-profiles$/], ['read-narratives', /narrative-docs$/], ['match-classes', /class-match$/]]) {
    const { host, calls } = await setUp({ script: [entry('finished', { summary: 'Press · by dan · done', what: 'Press', press: act })] });
    press(host, act).click();
    await tick(1300);
    const posts = calls.filter((c) => c.method === 'POST' && re.test(c.url));
    assert.equal(posts.length, 1, act);
    assert.equal(posts[0].body.queued, true, act);
    sent.push(act);
  }
  const eg = await setUp({ view: VIEW(EGERIA), script: [entry('finished', { summary: 'Walk the folders beside Egeria\'s survey · by dan · measured 7 files · 2026-12-02', what: 'Measure', press: 'measure' })] });
  press(eg.host, 'measure').click();
  await tick(1300);
  assert.equal(eg.calls.find((c) => c.method === 'POST' && /walk-extensions$/.test(c.url)).body.queued, true);
  assert.deepEqual(sent, ['survey', 'profile', 'read-narratives', 'match-classes']);
  const { host, calls } = await setUp();
  press(host, 'check').click();
  await tick(100);
  const checks = calls.filter((c) => c.method === 'POST' && /\/reach$/.test(c.url));
  assert.equal(checks.length, 1);
  assert.ok(!('queued' in (checks[0].body || {})), 'Check again is not queued');
});

test('one line in the run\'s own words: queued, then started, then finished with the outcome', async () => {
  const seen = [];
  const { host } = await setUp({ script: [
    entry('queued', { summary: 'Read narrative files · by dan · queued', what: 'Read narrative files', press: 'read-narratives' }),
    entry('started', { summary: 'Read narrative files · by dan · started 14:02', what: 'Read narrative files', press: 'read-narratives' }),
    entry('finished', { summary: 'Read narrative files · by dan · 3 files, 9 passages', what: 'Read narrative files', press: 'read-narratives' })] });
  press(host, 'read-narratives').click();
  for (let i = 0; i < 40; i += 1) { await tick(60); const l = line(host); if (l && seen[seen.length - 1] !== l) seen.push(l); }
  assert.deepEqual(seen.slice(0, 3), ['Read narrative files · queued', 'Read narrative files · started 14:02', seen[2]]);
  assert.match(seen[2], /^Read narrative files · finished \d\d:\d\d · 3 files, 9 passages$/);
  assert.equal(host.querySelectorAll('[data-fs-queued]').length, 1, 'one line, never two');
  assert.equal(press(host, 'survey').disabled, false, 'the presses are back at the end');
});

test('a failed run says failed with its reason, and the card shows the failure sentence', async () => {
  const { host } = await setUp({ script: [entry('finished', { status: 'error', summary: 'Profile data files · by dan · refused · no walk has kept per-file rows', what: 'Profile data files', press: 'profile' })] });
  press(host, 'profile').click();
  await tick(1300);
  assert.equal(line(host), 'Profile data files · failed · refused · no walk has kept per-file rows');
  assert.match(text(host.querySelector('[data-fs-error]')), /Failed/);
});

test('a press that could not be queued here answers as it always did: no line, the result is read', async () => {
  const { host, calls } = await setUp({ answer: { columns: 12, established: 4, view: {} } });
  const reads = () => calls.filter((c) => c.method === 'GET' && /folder-survey$/.test(c.url)).length;
  const before = reads();
  press(host, 'match-classes').click();
  await tick(200);
  assert.equal(line(host), '');
  assert.equal(reads(), before + 1, 'the card read the survey again, as after any press');
  assert.ok(!calls.some((c) => /\/api\/activity\/act-1$/.test(c.url)), 'nothing was followed');
});

test('the person leaves and comes back: the mount finds the running press and follows it to the end', async () => {
  const running = [entry('started', { summary: 'Survey · by dan · started 14:02', what: 'Survey', press: 'survey' })];
  const { host } = await setUp({ running, script: [entry('finished', { summary: 'Survey · by dan · surveyed 120 files', what: 'Survey', press: 'survey' })] });
  await tick(1300);
  assert.match(line(host), /^Survey · finished \d\d:\d\d · surveyed 120 files$/);
  assert.equal(press(host, 'survey').disabled, false);
});

test('a press nobody claims within the bound says so, and the presses come back', async () => {
  const old = new Date(Date.now() - 11 * 60 * 1000).toISOString();
  const { host } = await setUp({ script: [entry('queued', { summary: 'Survey · by dan · queued', what: 'Survey', press: 'survey', queued_at: old })] });
  press(host, 'survey').click();
  await tick(1300);
  assert.match(line(host), /not started: no worker took it within 10 minutes/);
  assert.match(text(host.querySelector('[data-fs-error]')), /no worker took it within 10 minutes/);
  assert.equal(press(host, 'survey').disabled, false);
});

test('the line adds no control and no number of its own', async () => {
  const { host } = await setUp({ script: [entry('queued', { summary: 'Survey · by dan · queued', what: 'Survey', press: 'survey' }),
    entry('finished', { summary: 'Survey · by dan · done', what: 'Survey', press: 'survey' })] });
  const controlsBefore = host.querySelectorAll('button, input, summary').length;
  press(host, 'survey').click();
  await tick(200);
  assert.equal(host.querySelectorAll('button, input, summary').length, controlsBefore);
  assert.doesNotMatch(line(host), /\d/);
});

test('a page load with no press shows the same unclaimed words for the old queued row', async () => {
  const old = new Date(Date.now() - 11 * 60 * 1000).toISOString();
  const row = entry('queued', { summary: 'Survey · by dan · queued', what: 'Survey', press: 'survey', queued_at: old });
  const { host } = await setUp({ running: [row], script: [row] });
  await tick(1300);
  assert.match(line(host), /^Survey · queued · not started: no worker took it within 10 minutes/);
  assert.match(text(host.querySelector('[data-fs-error]')), /no worker took it within 10 minutes/);
  assert.equal(press(host, 'survey').disabled, false, 'the presses are back; pressing again clears the row');
});
