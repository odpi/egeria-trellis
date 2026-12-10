/** Behaviour (header/chat PR 2; the project owner's decision, 2026-12-10: "Yes, split, 8 and 50"): while a work list
 *  is open, chat is about the LIST. The scope line names it and its kinds, a question carries the list's slug (and no
 *  resource), and the answer says whose stored evidence it was read from: the first 8 members, the rest not read, and
 *  datasets with none yet. The server's part is tests/test_work_list_chat.py.
 *
 *  Real app.js, real chat.js, real router, the shipped index.html body; only fetch is stubbed. The list is opened
 *  the way a person opens it (the sidebar's list button), so the repaint on that path is what is tested.
 */
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';
import { makeDomEnvironment, ensureLoaderRegistered } from './dom-harness.mjs';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const NEXT_DIR = path.resolve(HERE, '../../resource_explorer/web/static/next');
const INDEX_HTML = fs.readFileSync(path.join(NEXT_DIR, 'index.html'), 'utf8');

const tick = (ms = 40) => new Promise((r) => setTimeout(r, ms));
const text = (el) => el.textContent.replace(/\s+/g, ' ').trim();
const RESOURCE = 'crm_prod';
const LIST = { slug: 'old-postgres', display_name: 'Old Postgres', description: '', entity_type: 'database',
  investigation: '', member_count: 2, egeria_guid: '', derived_from: '', kinds: { database: 2 } };

let CALLS;
let DONE_WORK_LIST;
function stubBackend() {
  const enc = new TextEncoder();
  globalThis.fetch = async (url, options = {}) => {
    const u = String(url);
    const method = (options.method || 'GET').toUpperCase();
    const body = options.body ? JSON.parse(options.body) : null;
    CALLS.push({ method, url: u, body });
    const ok = (b) => ({ ok: true, status: 200, json: async () => b, text: async () => JSON.stringify(b) });
    if (u === '/api/query/stream') {
      const frames = body.work_list_slug === 'gone'
        ? [{ t: 'chunk', v: 'The work list gone was not found, so nothing was asked. Reopen the list and ask again.' },
          { t: 'done', intent: '', hash: '', cached: false, compiled: null, work_list_error: 'not found' }]
        : [{ t: 'chunk', v: 'An answer.' },
          { t: 'done', intent: 'lookup', hash: 'h', cached: false, compiled: { text: 't', manifest: { packed: [], gaps: [] } },
            work_list: DONE_WORK_LIST }];
      let sent = false;
      return { ok: true, status: 200, body: { getReader: () => ({ async read() {
        if (sent) return { done: true };
        sent = true;
        return { done: false, value: enc.encode(frames.map((f) => `data: ${JSON.stringify(f)}\n\n`).join('')) };
      } }) } };
    }
    if (u.startsWith('/api/work-lists/') && !u.startsWith('/api/work-lists/runs')) {
      const slug = decodeURIComponent(u.replace('/api/work-lists/', '').split('?')[0]);
      if (!slug) return ok([{ ...LIST }]);
      return ok({ ...LIST, members: [0, 1].map((i) => ({ entity_slug: `${slug}-${i}`, entity_type: 'database', rationale: '' })) });
    }
    if (method === 'GET' && u.startsWith('/api/investigations/')) return ok([]);
    if (/\/api\/analyses\/(repo|database|filesystem)(\?|$)/.test(u)) return ok([]);
    if (u.includes('/api/analyses/facts')) return ok({ states: {}, subjects: {} });
    if (u.includes('/api/doc-sources/')) return ok({ sources: [], published: false, publish_note: '' });
    if (u.includes('/api/context/')) return ok({ enrichment: {}, question_answers: {} });
    if (u.includes('/questions')) return ok({ questions: [{ question: 'Who owns it?', kind: 'human', analysis_ids: [] }] });
    if (/\/next-steps$/.test(u)) return ok({ steps: [], complete: true });
    if (u === '/api/db-servers/') return ok([]);
    if (u.includes('/subscriptions') || u.includes('/schedules') || u.includes('/groups')) return ok([]);
    return ok({});
  };
}

async function setUp() {
  CALLS = [];
  DONE_WORK_LIST = { slug: LIST.slug, display_name: LIST.display_name, total: 2, read: ['old-postgres-0', 'old-postgres-1'], no_results: [], not_read: [], datasets: [], named: 2, more: 0, compile_failed: '', evidence_off: false };
  const { document, window } = makeDomEnvironment();
  window.localStorage.clear();
  stubBackend();
  ensureLoaderRegistered();
  globalThis.location = window.location;
  globalThis.history = window.history;
  globalThis.getComputedStyle = window.getComputedStyle.bind(window);
  window.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {} });
  window.history.replaceState(null, '', '/next');
  document.body.innerHTML = INDEX_HTML.match(/<body[^>]*>([\s\S]*)<\/body>/)[1].replace(/<script[\s\S]*?<\/script>/g, '');
  const api = await import('/static/re-api.js');
  api.clearCache();
  const app = await import('/static/next/app.js');
  const chat = await import('/static/next/chat.js');
  const s = app.state;
  s.view = ''; s.resourceType = 'db';
  s.databases = [{ slug: RESOURCE, display_name: RESOURCE, disposition: 'undecided', group_slug: '', working_set_hidden: false }];
  s.databasesLoaded = true; s.projects = []; s.filesystems = []; s.groups = [];
  s.investigations = []; s.investigation = ''; s.workingSet = new Set(); s.scopeCount = null;
  s.selected = new Set(); s.selectMode = false; s.dispositionFacet = 'all'; s.filter = ''; s.showHidden = false; s.scope = '';
  s.workLists = [{ ...LIST }];
  s.workListSlug = null; s.lastWorkListSlug = null; s.workListIndex = false; s.workListIndexNote = '';
  s.selectedSlug = RESOURCE; s.stage = 'scouting'; s.subTab = 'questions'; s.lastRunStage = 'scouting';
  s.answers = new Map(); s.chat = []; s.promoted = null; s.me = { user_id: 'me' };
  s.activePerspectives = new Set(); s.whyOpen = new Set();
  if (!document.getElementById('rail-evidence')) {
    const re = document.createElement('div'); re.id = 'rail-evidence'; document.getElementById('rail').appendChild(re);
  }
  app.renderIntentNav();
  app.renderSidebar();
  app.renderTopBar();
  chat.renderRail();
  return { document, app, s };
}

async function openListFromSidebar(document) {
  document.querySelector(`#sidebar button[data-worklist="${LIST.slug}"]`).click();
  await tick(250);
}
const railScope = (d) => text(d.getElementById('rail-scope'));
const streams = () => CALLS.filter((c) => c.url === '/api/query/stream');
async function ask(document, q) {
  document.getElementById('ask-input').value = q;
  document.getElementById('ask-submit').click();
  await tick(350);
}

test('the scope line names the list and its members by kind', async () => {
  const { document } = await setUp();
  await openListFromSidebar(document);
  assert.equal(railScope(document), 'scoped to work list Old Postgres · 2 databases');
});

test('a question carries the list, and no resource', async () => {
  const { document } = await setUp();
  await openListFromSidebar(document);
  await ask(document, 'which of these is biggest?');
  const [sent] = streams();
  assert.equal(sent.body.work_list_slug, LIST.slug);
  assert.equal(sent.body.project_slug, null);
});

test('the answer says whose stored evidence it was read from', async () => {
  const { document, s } = await setUp();
  await openListFromSidebar(document);
  await ask(document, 'which of these is biggest?');
  const turn = s.chat[s.chat.length - 1];
  assert.match(turn.source, /^Read 2 of 2 members' stored results · /);
  assert.match(text(document.getElementById('chat-log')), /work list old-postgres/);
});

test('a long list: what went in, what had nothing stored, the rest not read, datasets said', async () => {
  const { document, s } = await setUp();
  DONE_WORK_LIST = { slug: LIST.slug, total: 61, read: Array.from({ length: 6 }, (_, i) => `m${i}`), no_results: ['m6', 'm7'],
    not_read: Array.from({ length: 52 }, (_, i) => `n${i}`), datasets: ['d0'], compile_failed: '', evidence_off: false };
  await openListFromSidebar(document);
  await ask(document, 'what is in these?');
  assert.match(s.chat[s.chat.length - 1].source,
    /^Read 6 of 61 members' stored results · 2 with no stored results · 52 not read · 1 dataset with no stored evidence yet · /);
});

test('evidence off: nothing is claimed read', async () => {
  const { document, s } = await setUp();
  DONE_WORK_LIST = { slug: LIST.slug, total: 2, read: [], no_results: [], not_read: ['old-postgres-0', 'old-postgres-1'],
    datasets: [], compile_failed: '', evidence_off: true };
  await openListFromSidebar(document);
  await ask(document, 'what is in these?');
  assert.match(s.chat[s.chat.length - 1].source, /^Members' stored results were not read \(compiled evidence is off\) · 2 not read · /);
});

test('a failed compile is said in place of what was read', async () => {
  const { document, s } = await setUp();
  DONE_WORK_LIST = { slug: LIST.slug, total: 2, read: [], no_results: [], not_read: ['old-postgres-0', 'old-postgres-1'], datasets: [], compile_failed: 'RuntimeError: store down', evidence_off: false };
  await openListFromSidebar(document);
  await ask(document, 'what is in these?');
  assert.match(s.chat[s.chat.length - 1].source, /^Members' stored results could not be read \(RuntimeError: store down\) · /);
});

test('a resource question, with no list open, carries no list', async () => {
  const { document } = await setUp();
  await ask(document, 'what is this?');
  const [sent] = streams();
  assert.equal(sent.body.work_list_slug, null);
  assert.equal(sent.body.project_slug, RESOURCE);
});
