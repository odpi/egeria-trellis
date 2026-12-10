/** Behaviour (header/chat PR 1; the project owner's decision, 2026-12-10: "Yes, split, 8 and 50"): while a work list
 *  is open, the header names the list ("work list: <name>", no resource menu) and chat is about no single resource:
 *  the rail's scope line says so, a question is sent with no resource, and the compile preview says why it needs one.
 *  Before, the header kept the last resource selected and chat answered about it under the list's pane.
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
  investigation: '', member_count: 2, egeria_guid: '', derived_from: '' };

let CALLS;
function stubBackend() {
  const enc = new TextEncoder();
  globalThis.fetch = async (url, options = {}) => {
    const u = String(url);
    const method = (options.method || 'GET').toUpperCase();
    const body = options.body ? JSON.parse(options.body) : null;
    CALLS.push({ method, url: u, body });
    const ok = (b) => ({ ok: true, status: 200, json: async () => b, text: async () => JSON.stringify(b) });
    if (u === '/api/query/stream') {
      const frames = [{ t: 'chunk', v: 'An answer.' },
        { t: 'done', intent: 'lookup', hash: 'h', cached: false, compiled: { text: 't', manifest: { packed: [], gaps: [] } } }];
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
const header = (d) => d.getElementById('scope-slug');
const railScope = (d) => text(d.getElementById('rail-scope'));
const streams = () => CALLS.filter((c) => c.url === '/api/query/stream');

test('before a list is open, the header and chat are about the selected resource, as before', async () => {
  const { document } = await setUp();
  assert.equal(text(header(document)), `${RESOURCE} ▾`);
  assert.equal(header(document).disabled, false);
  assert.equal(railScope(document), `scoped to ${RESOURCE}`);
});

test('opening a list from the sidebar: the header names the list, with no resource menu', async () => {
  const { document, s } = await setUp();
  await openListFromSidebar(document);
  assert.equal(s.workListSlug, LIST.slug);
  const h = header(document);
  assert.equal(text(h), 'work list: Old Postgres');
  assert.equal(h.disabled, true, 'the resource menu acts on one resource: it is off');
  assert.equal(h.dataset.slug, '', 'feedback.js reads no resource from the header');
  assert.equal(h.dataset.workList, LIST.slug);
  assert.equal(railScope(document), 'scoped to work list Old Postgres', 'PR 2: chat is about the list (its row here carries no kinds)');
});

test('a question asked while a list is open is sent with no resource, not the last one selected', async () => {
  const { document } = await setUp();
  await openListFromSidebar(document);
  document.getElementById('ask-input').value = 'what is in these?';
  document.getElementById('ask-submit').click();
  await tick(350);
  const [sent] = streams();
  assert.ok(sent, 'asked');
  assert.equal(sent.body.project_slug, null);
  assert.equal(sent.body.query, 'what is in these?');
});

test('the compile preview while a list is open says it needs one resource, and asks nothing', async () => {
  const { document } = await setUp();
  await openListFromSidebar(document);
  document.getElementById('ask-input').value = 'what is in these?';
  const before = CALLS.length;
  document.getElementById('ask-compile').click();
  await tick(150);
  const note = document.querySelector('[data-compile-note]');
  assert.ok(note, 'the preview answered');
  assert.match(text(note), /A work list is open: a compile reads one resource's stored results/);
  assert.equal(CALLS.slice(before).filter((c) => /compile|query/.test(c.url)).length, 0);
});

test('leaving the list for Start puts the header and chat back on the resource', async () => {
  const { document, app, s } = await setUp();
  await openListFromSidebar(document);
  s.view = 'start';
  app.renderTopBar();
  (await import('/static/next/chat.js')).renderRailScope();
  assert.equal(text(header(document)), `${RESOURCE} ▾`);
  assert.equal(railScope(document), `scoped to ${RESOURCE}`);
});
