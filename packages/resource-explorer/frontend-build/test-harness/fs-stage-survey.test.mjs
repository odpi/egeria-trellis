/** Behavior: a file system's survey for each stage (SYNTHETIC data only).
 *
 *  Real fs-survey.js, fs-stage-survey.js, fs-press-queue.js and re-api.js against a jsdom DOM; only fetch is stubbed.
 *  - each stage shows its own survey: what it costs before it starts, then the one press (Scouting's is "Get a quick overview");
 *  - the press is ONE queued server run (T71-1): one POST, and the page only follows that run's row (the steps run in
 *    the worker, so leaving the page stops nothing; the server's own tests run the chain with no page attached);
 *  - a failed step is said with its reason, as the run recorded it, and the run's end says how many ran;
 *  - above the measured threshold it asks once; Cancel starts nothing;
 *  - Assessment's personal or sensitive data line says it needs Match data classes and offers that press;
 *  - a page coming back follows the survey still running on the server; a run the server lost says so, and a closed page
 *    is never given as the reason.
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
/** The chain run's own row at its end, as filesystem_chain writes it. */
const chainEnd = (id, stage, m, failed = []) => ({ id, status: failed.length ? 'error' : 'ok',
  summary: `${stage[0].toUpperCase()}${stage.slice(1)} survey · by dan · ${m} steps run${failed.length ? ` · ${failed.length} did not finish · ${failed.join(' · ')}` : ''}`,
  detail: JSON.stringify({ press: 'Survey', press_id: 'stage-survey', stage: 'finished', finished_at: '2026-12-07T10:00:00+00:00',
    chain_run: { press_id: 'stage-survey', stage, m }, steps_run: m, failed }) });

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
    // The server filters by status (findRunningPress asks for running rows only); so does this stub.
    if (method === 'GET' && /\/api\/activity\/\?/.test(u)) {
      const want = new URL(u, 'http://x').searchParams.get('status');
      return ok(want ? running.filter((r) => r.status === want) : running);
    }
    const act = u.match(/\/api\/activity\/([\w-]+)$/);
    if (method === 'GET' && act) return ok(activity[act[1]] || finished(act[1], 'Press · by dan · done'));
    if (method === 'POST' && /\/stage-survey$/.test(u)) return ok({ status: 'started', slug: 'lab', press: 'stage-survey', activity_id: 'act-chain', run_id: 'r-c' });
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
  assert.equal(text(runBtn(s.host, 'scouting')), 'Run the Scouting survey');   // T71-8c: one survey press per stage
  assert.match(text(block.querySelector('[data-fs-stage-cost]')), /^before it starts: not measured yet$/);
  assert.equal(s.host.querySelectorAll('[data-fs-stage-survey]').length, 1, 'only this stage\'s survey');
  // W2c D5: a step is pressed on its own row, once: the card draws no second press for it.
  assert.ok(s.host.querySelector('[data-fs-stage-step] [data-fs-step-run]'), 'a step has its own Run');
  const a = await setUp('assessment');
  assert.equal(text(runBtn(a.host, 'assessment')), 'Run the Assessment survey');
  const steps = [...a.host.querySelectorAll('[data-fs-stage-step]')].map(text);
  assert.deepEqual([...a.host.querySelectorAll('[data-fs-step-label]')].map(text), ['Content hashes', 'Permissions']);
  assert.match(steps[0], /content · reads at most 64 KB · not measured yet/);
  const none = await setUp('');
  assert.equal(none.host.querySelectorAll('[data-fs-stage-survey]').length, 0, 'no stage: no stage survey');
});

test('the press is ONE queued server run, and the page only follows its row', async () => {
  const { host, calls } = await setUp('assessment', { activity: { 'act-chain': chainEnd('act-chain', 'assessment', 2) } });
  runBtn(host, 'assessment').click();
  await tick(1500);
  const posts = calls.filter((c) => c.method === 'POST');
  assert.equal(posts.length, 1, 'one press, one run: the page starts no step itself');
  assert.match(posts[0].url, /\/api\/filesystems\/lab\/stage-survey$/);
  assert.deepEqual(posts[0].body, { stage: 'assessment' });
  assert.ok(calls.some((c) => c.method === 'GET' && /\/api\/activity\/act-chain$/.test(c.url)), 'the run\'s own row is followed');
  assert.equal(text(host.querySelector('[data-fs-stage-line]')), '2 steps run');
  assert.equal(runBtn(host, 'assessment').disabled, false, 'the press is back at the end');
});

test('a failed step is said with its reason as the run recorded it, and the end says how many ran', async () => {
  const { host } = await setUp('assessment', { activity: {
    'act-chain': chainEnd('act-chain', 'assessment', 2, ['Content hashes: refused · the mount is gone']) } });
  runBtn(host, 'assessment').click();
  await tick(1500);
  assert.equal(text(host.querySelector('[data-fs-stage-error]')), 'Content hashes: refused · the mount is gone');
  assert.equal(text(host.querySelector('[data-fs-stage-line]')), '2 steps run · Content hashes did not finish');   // T71-8a: names it
});

test('Scouting is the same one run, asked for its stage', async () => {
  const { host, calls } = await setUp('scouting', { activity: { 'act-chain': chainEnd('act-chain', 'scouting', 2) } });
  runBtn(host, 'scouting').click();
  await tick(1300);
  const posts = calls.filter((c) => c.method === 'POST');
  assert.deepEqual(posts.map((c) => [c.url.replace(/^.*\/lab\//, ''), c.body]), [['stage-survey', { stage: 'scouting' }]]);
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
  const y = await setUp('assessment', { view: VIEW(true), activity: { 'act-chain': chainEnd('act-chain', 'assessment', 2) } });
  const yes = autoAnswerConfirm(y.document, { answer: true });
  runBtn(y.host, 'assessment').click();
  await tick(1500);
  yes.stop();
  assert.equal(yes.asked.length, 1, 'asked once, not per step');
  assert.ok(y.calls.some((c) => c.method === 'POST' && /\/stage-survey$/.test(c.url)));
});

test('S8g C1: over a network mount, not measured there, the survey asks once with its caps and why', async () => {
  const view = VIEW();
  const a = view.stage_surveys.stages.find((x) => x.stage === 'assessment');
  Object.assign(a, { ask: true, ask_why: 'reads file contents over SMB; how long that takes here is not measured yet',
    estimate: { seconds: null, words: 'reads at most 2.1 GB or 300 s of hashing · not measured yet' } });
  const s = await setUp('assessment', { view });
  assert.match(text(s.host.querySelector('[data-fs-stage-cost]')), /before it starts: reads at most 2\.1 GB or 300 s of hashing · not measured yet/);
  const { asked, stop } = autoAnswerConfirm(s.document, { answer: false });
  runBtn(s.host, 'assessment').click();
  await tick(200);
  stop();
  assert.equal(asked.length, 1);
  assert.match(asked[0], /This survey reads file contents over SMB; how long that takes here is not measured yet\. Before it starts: reads at most 2\.1 GB or 300 s of hashing · not measured yet\./);
  assert.doesNotMatch(asked[0], /above the .*-minute mark/, 'not a measured cost: never said as one');
  assert.equal(s.calls.filter((c) => c.method === 'POST').length, 0, 'nothing started');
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

test('a page coming back follows the survey still running on the server, and starts nothing', async () => {
  const going = { id: 'act-go', status: 'running', summary: 'Assessment survey · by dan · step 1 of 2: Content hashes',
    detail: JSON.stringify({ press: 'Assessment survey', press_id: 'stage-survey', stage: 'started', chain_run: { press_id: 'stage-survey', stage: 'assessment', m: 2, n: 1, step: 'Content hashes' } }) };
  const { host, calls } = await setUp('assessment', { running: [going], activity: { 'act-go': chainEnd('act-go', 'assessment', 2) } });
  await tick(1500);
  assert.equal(calls.filter((c) => c.method === 'POST').length, 0, 'nothing is started again');
  assert.ok(calls.some((c) => c.method === 'GET' && /\/api\/activity\/act-go$/.test(c.url)), 'its row is followed');
  assert.equal(text(host.querySelector('[data-fs-stage-line]')), '2 steps run');
});

test('a survey the server lost says so; a closed page is never the reason', async () => {
  const lost = [{ id: 'a1', status: 'interrupted',
    summary: 'Interrupted — its process is no longer running. Findings written before it stopped are kept; whether it completed is not known.',
    detail: JSON.stringify({ press: 'Assessment survey', press_id: 'stage-survey', stage: 'started', chain_run: { press_id: 'stage-survey', stage: 'assessment', m: 2, n: 1 } }) }];
  const { host } = await setUp('assessment', { running: lost });
  await tick(100);
  const last = text(host.querySelector('[data-fs-stage-last]'));
  assert.match(last, /^Assessment survey · did not finish · Interrupted — its process is no longer running/);
  assert.doesNotMatch(last, /page was closed/);
  const { lastRunWords } = await import('/static/next/fs-stage-survey.js');
  assert.equal(lastRunWords([{ ...lost[0], status: 'ok' }], 'assessment'), '', 'a finished survey says nothing here');
  assert.equal(lastRunWords([{ ...lost[0], status: 'running' }], 'assessment'), '', 'still running is not stopped');
  assert.equal(lastRunWords(lost, 'analysis'), '', 'another stage\'s survey says nothing here');
  const step = [{ id: 's1', status: 'ok', summary: 'Survey with content hashes (Assessment survey, step 1 of 2) · by dan · walked 3 files',
    detail: JSON.stringify({ stage: 'finished', chain: { stage: 'assessment', n: 1, m: 2 } }) }];
  assert.equal(lastRunWords(step, 'assessment'), '', 'a step row short of the last is not a stopped survey any more');
});
