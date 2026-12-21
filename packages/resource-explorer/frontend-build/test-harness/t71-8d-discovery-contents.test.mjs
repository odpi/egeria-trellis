/** Behavior: T71-8d, Discovery answers "what is in here?" (SYNTHETIC data only). The real fs-survey.js card and stage block
 *  against a jsdom DOM; only fetch is stubbed. Pinned: Discovery shows the kinds of content, heaviest folders and layouts
 *  per sub-folder above what the catalog knows; the step is pressable on its own and queues ONE request. */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { makeDomEnvironment, ensureLoaderRegistered } from './dom-harness.mjs';

const tick = (ms = 40) => new Promise((r) => setTimeout(r, ms));
const text = (el) => (el ? el.textContent.replace(/\s+/g, ' ').trim() : '');
const RE = { state: 're_only', sentence: 'only Resource Explorer can read this path', checked_date: '2026-12-02', surveyor: 'Resource Explorer', why: '', decided: true, path: '/x/tree' };
const LINES = ['kinds of content: 24 data files, 75 code, 1 document', 'heaviest folders: pipe (24.0 kB)',
  'layouts: the top folder looks like none of the profiles; 3 sub-folders look like python-package; 1 like kedro'];
const VIEW = { state: 'none', reach: RE, leads: RE.surveyor, surveyor: '', results: null, price: { priced: false, words: 'not priced' },
  extensions: { rows: { kept: 101 } }, discovery_contents: { ready: true }, file_profiles: { price: null, run: null }, narrative_docs: null, class_match: null, derived: { steps: [] },
  stage_surveys: { lead: 're', threshold_minutes: 10, rule: 'The stage is a suggested order, not a gate.',
    stages: [{ stage: 'discovery', label: 'Discovery', default: false, ask: false, estimate: { seconds: null, words: 'not measured yet' },
      known: ['the file system is not cataloged in Egeria yet'], contents: LINES,
      steps: [{ id: 'contents', n: 2, label: 'Kinds of content and layouts, per sub-folder', kind: 'press', press: 'discovery-contents',
        cost_words: 'stored', estimate: { words: "reads the names and sizes in the newest file detail; opens no file · not measured yet" } }] }] } };

async function mount(over = {}) {
  const { document, window } = makeDomEnvironment();
  const posts = [];
  globalThis.fetch = async (url, options = {}) => {
    const u = String(url);
    const method = (options.method || 'GET').toUpperCase();
    const ok = (b) => ({ ok: true, status: 200, json: async () => b });
    if (method === 'POST') { posts.push({ url: u.replace(/^.*\/api\//, ''), body: options.body ? JSON.parse(options.body) : undefined });
      return ok({ status: 'started', activity_id: 'act-dc', run_id: 'r-1', press: 'discovery-contents' }); }
    if (/\/folder-survey$/.test(u)) return ok(over.view || VIEW);
    if (/\/layout-profiles$/.test(u)) return ok({ slug: 'lab', chosen: [], available: [], changed_at: '' });
    if (/\/api\/activity\/\?/.test(u)) return ok([]);
    if (/\/api\/activity\/act-dc$/.test(u)) return ok({ id: 'act-dc', status: 'ok', summary: 'Kinds of content and layouts · by me · done',
      detail: JSON.stringify({ stage: 'finished', finished_at: '2026-12-13T10:00:00+00:00' }) });
    return ok({});
  };
  ensureLoaderRegistered();
  globalThis.location = window.location; globalThis.getComputedStyle = window.getComputedStyle.bind(window); globalThis.history = window.history;
  const api = await import('/static/re-api.js');
  api.clearCache();
  const app = await import('/static/next/app.js');
  app.state.me = { user_id: 'viewer1' };
  const fs = await import('/static/next/fs-survey.js');
  const host = document.createElement('div');
  document.body.appendChild(host);
  await fs.mountFolderSurvey(host, 'lab', { stage: 'discovery' });
  await tick();
  return { host, posts };
}

test('Discovery says what is in here: kinds of content, heaviest folders, layouts per sub-folder', async () => {
  const { host } = await mount();
  const items = [...host.querySelectorAll('[data-fs-stage-contents] li')].map(text);
  assert.deepEqual(items, LINES);
  const block = host.querySelector('[data-fs-stage-survey="discovery"]');
  assert.ok(block.innerHTML.indexOf('data-fs-stage-contents') < block.innerHTML.indexOf('data-fs-stage-known'), 'what is in here comes first');
});

test('the step is pressable on its own and queues ONE request', async () => {
  const { host, posts } = await mount();
  const b = host.querySelector('[data-fs-act="discovery-contents"]');
  assert.equal(text(b), 'Kinds of content and layouts');
  assert.match(b.title, /Opens no file\.$/);
  b.click();
  await tick(300);
  assert.deepEqual(posts.map((p) => p.url), ['filesystems/lab/discovery-contents']);
  assert.equal(posts[0].body.queued, true);
});

// #1245 review: the press follows the server's own read (view.discovery_contents.ready), not the extension rows.
test('the card offers the press only when the server says it can run', async () => {
  const notReady = { ...VIEW, discovery_contents: { ready: false } };
  let { host } = await mount({ view: notReady });
  assert.equal(host.querySelector('[data-fs-act="discovery-contents"]'), null, 'rows kept for the shown walk is not enough');
  const readyNoExt = { ...VIEW, extensions: null, discovery_contents: { ready: true } };
  ({ host } = await mount({ view: readyNoExt }));
  assert.ok(host.querySelector('[data-fs-act="discovery-contents"]'), 'the server can run it: offered');
});

test('the "not looked at yet" line carries its own press, and it queues ONE request', async () => {
  const stages = VIEW.stage_surveys.stages.map((s) => ({ ...s, contents: ['kinds of content and layouts: not looked at yet'],
    contents_press: 'discovery-contents' }));
  const { host, posts } = await mount({ view: { ...VIEW, stage_surveys: { ...VIEW.stage_surveys, stages } } });
  const b = host.querySelector('[data-fs-stage-contents] li [data-fs-stage-act="discovery-contents"]');
  assert.ok(b, 'the line has its press');
  assert.equal(text(b), 'Kinds of content and layouts');
  b.click();
  await tick(300);
  assert.deepEqual(posts.map((p) => p.url), ['filesystems/lab/discovery-contents']);
});

test('no press on the line while nothing can be read', async () => {
  const stages = VIEW.stage_surveys.stages.map((s) => ({ ...s, contents: ['kinds of content and layouts: not looked at yet: detail every file first'],
    contents_press: '' }));
  const { host } = await mount({ view: { ...VIEW, discovery_contents: { ready: false }, stage_surveys: { ...VIEW.stage_surveys, stages } } });
  assert.equal(host.querySelector('[data-fs-stage-act="discovery-contents"]'), null);
});
