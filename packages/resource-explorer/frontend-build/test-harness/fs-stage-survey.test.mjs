/** Behavior: a file system's survey for each stage (SYNTHETIC data only).
 *
 *  Real fs-survey.js, fs-stage-survey.js, fs-press-queue.js and re-api.js against a jsdom DOM; only fetch is stubbed.
 *  - each stage shows its own survey: what it costs before it starts, then the one press (Scouting's is "Get a quick overview");
 *  - the press runs the steps in turn, one queued run each, each posted with its place in the survey (step N of M);
 *  - a failed step is said with its reason and the rest still run;
 *  - above the measured threshold it asks once; Cancel starts nothing;
 *  - Assessment's personal or sensitive data line says it needs Match data classes and offers that press;
 *  - a survey left mid-way (the page closed between steps) says where it stopped.
 */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { makeDomEnvironment, ensureLoaderRegistered } from './dom-harness.mjs';
import { autoAnswerConfirm } from './confirm-kit.mjs';

const tick = (ms = 40) => new Promise((r) => setTimeout(r, ms));
const text = (el) => el.textContent.replace(/\s+/g, ' ').trim();

const RE = { state: 're_only', sentence: 'only Resource Explorer can read this path · checked 2026-12-02', checked_date: '2026-12-02', surveyor: 'Resource Explorer', why: '', decided: true, path: '/x/tree' };
const step = (id, n, label, extra = {}) => ({ id, n, label, kind: 'press', press: '', content: '', analysis_id: '', cost_class: '3', cost_words: 'content',
  estimate: { measured: false, seconds: null, words: 'reads at most 64 KB · not measured yet' }, ...extra });
const PLAN = (ask = false) => ({ lead: 're', threshold_minutes: 10, rule: 'The stage is a suggested order, not a gate: any survey can run at any stage.',
  stages: [
    { stage: 'scouting', label: 'Scouting', default: true, ask: false, estimate: { seconds: null, words: 'not measured yet' },
      steps: [step('check', 1, 'Check', { kind: 'check' }), step('walk', 2, 'Survey (names, sizes and times only)', { press: 'survey', cost_words: 'metadata' })] },
    { stage: 'discovery', label: 'Discovery', default: false, ask: false, estimate: { seconds: null, words: 'not measured yet' },
      known: ['the file system is not cataloged in Egeria yet', "Egeria's own surveys: none read back yet"],
      steps: [step('heads', 1, 'Narrative file heads', { press: 'survey', content: 'heads' })] },
    { stage: 'assessment', label: 'Assessment', default: false, ask, estimate: { seconds: ask ? 1200 : null, words: ask ? 'about 20 minutes' : 'not measured yet' },
      sensitive: { state: 'needs', words: 'needs Match data classes (Analysis)', press: 'match-classes' },
      steps: [step('hashes', 1, 'Content hashes', { press: 'survey', content: 'hashes' }),
        step('permissions', 2, 'Permissions', { kind: 'analysis', analysis_id: 'fs_permissions', cost_words: 'stored' })] },
    { stage: 'analysis', label: 'Analysis', default: false, ask: false, estimate: { seconds: null, words: 'not measured yet' },
      steps: [step('profile', 1, 'Profile data files', { press: 'profile' })] }] });
const VIEW = (ask = false) => ({ state: 'none', reach: RE, leads: RE.surveyor, surveyor: '', results: null, price: { priced: false, words: 'not priced' },
  extensions: null, file_profiles: { price: null, run: null }, narrative_docs: null, class_match: null, derived: { steps: [] }, stage_surveys: PLAN(ask) });

const finished = (id, summary, status = 'ok') => ({ id, status, summary, detail: JSON.stringify({ stage: 'finished', finished_at: '2026-12-07T10:00:00+00:00' }) });

function backend({ view = VIEW(), activity = {}, running = [] } = {}) {
  const calls = [];
  globalThis.fetch = async (url, options = {}) => {
    const u = String(url);
    const method = (options.method || 'GET').toUpperCase();
    const body = options.body ? JSON.parse(options.body) : undefined;
    calls.push({ method, url: u, body });
    const ok = (b) => ({ ok: true, status: 200, json: async () => b });
    if (method === 'GET' && /\/folder-survey$/.test(u)) return ok(view);
    if (method === 'GET' && /\/layout-profiles$/.test(u)) return ok({ slug: 'lab', chosen: [], available: [], changed_at: '' });
    if (method === 'GET' && /\/api\/activity\/\?/.test(u)) return ok(running);
    const act = u.match(/\/api\/activity\/([\w-]+)$/);
    if (method === 'GET' && act) return ok(activity[act[1]] || finished(act[1], 'Press · by dan · done'));
    if (method === 'POST' && /\/analyses\/fs_permissions\/run/.test(u)) return ok({ status: 'started', activity_id: 'act-perm', run_id: 'r-2' });
    if (method === 'POST' && /\/(folder-survey|file-profiles|class-match)$/.test(u)) return ok({ status: 'started', slug: 'lab', press: 'x', activity_id: 'act-walk', run_id: 'r-1' });
    if (method === 'POST' && /\/reach$/.test(u)) return ok({ state: 're_only' });
    return ok({});
  };
  return calls;
}

async function setUp(stage, opts = {}) {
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
  await fs.mountFolderSurvey(host, 'lab', { stage });
  await tick();
  return { host, calls, document };
}
const runBtn = (host, stage) => host.querySelector(`[data-fs-stage-run="${stage}"]`);

test('each stage shows its own survey: the cost before it starts, then one press', async () => {
  const s = await setUp('scouting');
  const block = s.host.querySelector('[data-fs-stage-survey="scouting"]');
  assert.ok(block, 'the Scouting survey is drawn');
  assert.equal(text(runBtn(s.host, 'scouting')), 'Get a quick overview');
  assert.match(text(block.querySelector('[data-fs-stage-cost]')), /^before it starts: not measured yet$/);
  assert.equal(s.host.querySelectorAll('[data-fs-stage-survey]').length, 1, 'only this stage\'s survey');
  assert.ok(s.host.querySelector('[data-fs-act="survey"]'), 'the single Survey press stays on the card');
  const a = await setUp('assessment');
  assert.equal(text(runBtn(a.host, 'assessment')), 'Run the Assessment survey');
  const steps = [...a.host.querySelectorAll('[data-fs-stage-step]')].map(text);
  assert.deepEqual(steps.map((t) => t.split(' · ')[0]), ['Content hashes', 'Permissions']);
  assert.match(steps[0], /content · reads at most 64 KB · not measured yet/);
  const none = await setUp('');
  assert.equal(none.host.querySelectorAll('[data-fs-stage-survey]').length, 0, 'no stage: no stage survey');
});

test('the press runs each step in turn, each posted with its place in the survey', async () => {
  const { host, calls } = await setUp('assessment', { activity: {
    'act-walk': finished('act-walk', 'Survey with content hashes (Assessment survey, step 1 of 2) · by dan · walked 3 files'),
    'act-perm': finished('act-perm', '3 files · none world-writable (Assessment survey, step 2 of 2)') } });
  runBtn(host, 'assessment').click();
  await tick(1500);
  const walk = calls.find((c) => c.method === 'POST' && /\/folder-survey$/.test(c.url));
  assert.deepEqual(walk.body, { queued: true, chain: { stage: 'assessment', n: 1, m: 2 }, content: 'hashes' });
  const perm = calls.find((c) => c.method === 'POST' && /\/analyses\/fs_permissions\/run/.test(c.url));
  assert.match(perm.url, /chain_stage=assessment&chain_n=2&chain_m=2$/);
  assert.ok(calls.indexOf(walk) < calls.indexOf(perm), 'in turn, not at once');
  assert.equal(text(host.querySelector('[data-fs-stage-line]')), '2 steps run');
  assert.equal(runBtn(host, 'assessment').disabled, false, 'the press is back at the end');
});

test('a failed step is said with its reason and the next step still runs', async () => {
  const { host, calls } = await setUp('assessment', { activity: {
    'act-walk': finished('act-walk', 'Survey with content hashes (Assessment survey, step 1 of 2) · by dan · refused · the mount is gone', 'error') } });
  runBtn(host, 'assessment').click();
  await tick(1500);
  assert.ok(calls.some((c) => c.method === 'POST' && /\/analyses\/fs_permissions\/run/.test(c.url)), 'step 2 still ran');
  assert.match(text(host.querySelector('[data-fs-stage-error]')), /^Content hashes: /);
  assert.equal(text(host.querySelector('[data-fs-stage-line]')), '2 steps run · 1 did not finish');
});

test('Scouting runs Check, then the metadata-only walk', async () => {
  const { host, calls } = await setUp('scouting');
  runBtn(host, 'scouting').click();
  await tick(1300);
  const posts = calls.filter((c) => c.method === 'POST').map((c) => c.url.replace(/^.*\/lab\//, ''));
  assert.deepEqual(posts.slice(0, 2), ['reach', 'folder-survey']);
  const walk = calls.find((c) => c.method === 'POST' && /\/folder-survey$/.test(c.url));
  assert.ok(!('content' in walk.body), 'the Scouting walk asks for no content work');
});

test('above the threshold the survey asks once; Cancel starts nothing', async () => {
  const s = await setUp('assessment', { view: VIEW(true) });
  const { asked, stop } = autoAnswerConfirm(s.document, { answer: false });
  runBtn(s.host, 'assessment').click();
  await tick(200);
  stop();
  assert.equal(asked.length, 1);
  assert.match(asked[0], /about 20 minutes, above the 10-minute mark/);
  assert.equal(s.calls.filter((c) => c.method === 'POST').length, 0, 'nothing started');
  const y = await setUp('assessment', { view: VIEW(true) });
  const yes = autoAnswerConfirm(y.document, { answer: true });
  runBtn(y.host, 'assessment').click();
  await tick(1500);
  yes.stop();
  assert.equal(yes.asked.length, 1, 'asked once, not per step');
  assert.ok(y.calls.some((c) => c.method === 'POST' && /\/folder-survey$/.test(c.url)));
});

test('Assessment says personal or sensitive data needs Match data classes, and offers that press', async () => {
  const { host, calls } = await setUp('assessment');
  const line = host.querySelector('[data-fs-stage-sensitive]');
  assert.equal(line.dataset.fsSensitiveState, 'needs');
  assert.match(text(line), /needs Match data classes \(Analysis\)/);
  assert.doesNotMatch(text(line), /\b0\b/);
  line.querySelector('[data-fs-stage-act="match-classes"]').click();
  await tick(1300);
  const post = calls.find((c) => c.method === 'POST' && /\/class-match$/.test(c.url));
  assert.ok(post && post.body.queued, 'the Match press is pressed from Assessment, never refused there');
});

test('Discovery shows what the catalog already knows, read only', async () => {
  const { host } = await setUp('discovery');
  assert.match(text(host.querySelector('[data-fs-stage-known]')), /already known to the catalog: the file system is not cataloged in Egeria yet/);
});

test('a survey left between steps says where it stopped', async () => {
  const stopped = [{ id: 'a1', status: 'ok', summary: 'Survey with content hashes (Assessment survey, step 1 of 2) · by dan · walked 3 files',
    detail: JSON.stringify({ stage: 'finished', chain: { stage: 'assessment', n: 1, m: 2 } }) }];
  const { host } = await setUp('assessment', { running: stopped });
  await tick(100);
  assert.match(text(host.querySelector('[data-fs-stage-last]')), /^stopped after step 1 of 2/);
  const { stoppedWords } = await import('/static/next/fs-stage-survey.js');
  assert.equal(stoppedWords([{ ...stopped[0], detail: JSON.stringify({ chain: { stage: 'assessment', n: 2, m: 2 } }) }], 'assessment'), '');
  assert.equal(stoppedWords([{ ...stopped[0], status: 'running' }], 'assessment'), '', 'still running is not stopped');
  assert.equal(stoppedWords(stopped, 'analysis'), '', 'another stage\'s survey says nothing here');
});
