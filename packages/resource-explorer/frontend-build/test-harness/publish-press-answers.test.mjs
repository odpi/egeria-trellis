/** Behaviour: a press of a database's Publish always shows something, wherever the person is when the answer comes.
 *
 *  The server reads Egeria again before it answers a press, so the answer can take a while. A panel redrawn meanwhile
 *  says "sending…" and takes the answer; a press that is not accepted is a pop-up and a line beside the button.
 *  Real app.js, real router, a stub behind fetch whose answer to the press the test holds. */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { makeDomEnvironment, ensureLoaderRegistered } from './dom-harness.mjs';

const wait = (ms = 60) => new Promise((r) => setTimeout(r, ms));
const until = async (what, fn) => { for (let i = 0; i < 100; i += 1) { const v = fn(); if (v) return v; await wait(20); } throw new Error(`never happened: ${what}`); };
const flat = (el) => (el ? el.textContent.replace(/\s+/g, ' ').trim() : '');
const SLUG = 'adventureworks';

const VIEW = {
  database: SLUG, egeria_element: { guid: '', short: '', text: '' },
  survey: { state: 'measured', schema_count: 1, table_count: 0, surveyed_at: '2026-10-04T06:00:00', report_guid: 'g' },
  sources: {
    chosen: { kind: 'egeria', as_of: '2026-10-04T06:00:00', schemas: 1, tables: 0, merged: false },
    egeria: { state: 'measured', schema_count: 1, table_count: 0, surveyed_at: '2026-10-04T06:00:00', report_guid: 'g' },
    local: { state: 'not_measured', schema_count: 0, table_count: 0, surveyed_at: '', surveyed_as: '', sees: '' }, disagree: false, unreadable: 0,
  },
  declared: { declared: false, by: '', at: '', kind: '', baseline_survey_at: '' },
  depth: { value: 'tables_and_columns', declared: false, by: '', at: '', help: 'h', commit_note: '', options: [{ id: 'tables_and_columns', label: 'tables and columns', how: 'everything' }] },
  system: null, counts: { schemas_offered: 0, schemas_catalogue: 0, schemas_leave_out: 0, schemas_undecided: 0 },
  new_since: { declared: false, schemas: 0, tables: 0, tables_in_known_schemas: 0, schema_names: [], text: '' }, schemas: [],
  commit: { header: { state: 'not_committed', text: 'not yet published' }, database: null, collisions: [], schemas: {}, tables: {} },
};
VIEW.declared = { declared: true, by: 'me', at: '2026-10-04T08:00:00', kind: 'first', baseline_survey_at: '' };
const PREVIEW = {
  can_commit: true, button: 'Publish · 1 schema', blockers: [], blocked_schemas: [], blocked_notes: [], attach: ['sales'], refused: [], leave_out: [], collisions: [],
  survey: { schemas: ['sales'], not_scopable: [], line: '' },
  manifest: { lines: [], schema_targets: 1, new_targets: 1, survey_schemas: ['sales'], zones: [], owner: '', whole_schemas_line: '' },
};

async function setUp(over = {}) {
  const { document, window } = makeDomEnvironment();
  const s = { posts: 0, polls: 0, answer: null, record: null };
  globalThis.fetch = async (url, opts = {}) => {
    const u = String(url); const method = opts.method || 'GET';
    const ok = (b) => ({ ok: true, status: 200, json: async () => b });
    if (u.includes('/api/catalogue-scope/')) {
      if (method === 'POST' && u.endsWith('/commit')) { s.posts += 1; return new Promise((resolve, reject) => { s.answer = { resolve, reject }; }); }
      if (u.endsWith('/commit-preview')) return ok({ ...PREVIEW, ...over });
      if (u.endsWith('/saved-items')) return ok({ goes_out: null });
      if (u.endsWith('/commits/latest')) return ok({ commit: null, terminal: null, age_hours: null, stale_unfinished: false, states: {} });
      if (u.includes('/commits/')) {
        s.polls += 1;
        const end = s.polls > 1 && !s.hold;
        return ok({ ...s.record, state: end ? 'done' : 'running', steps: [{ name: 'publish_elements', state: end ? 'done' : 'running', detail: 'server and database' }] });
      }
      return ok(VIEW);
    }
    if (u.includes('/api/journal/')) return ok({ entries: [], suggested_to: [] });
    if (u.includes('/api/curate/') || u.includes('/api/projects/')) return ok([]);
    if (u.includes('/api/databases/')) return ok([{ slug: SLUG, group_slug: '' }]);
    return ok({});
  };
  s.accept = () => { s.record = { id: 'cafe0123456789', author: 'me', state: 'queued', steps: [{ name: 'publish_elements', state: 'pending', detail: '' }] };
    s.answer.resolve({ ok: true, status: 200, json: async () => ({ curation: s.record, run_id: 'run00000-1' }) }); };
  s.refuse = (status, detail) => s.answer.resolve({ ok: false, status, statusText: detail, json: async () => ({ detail }) });
  ensureLoaderRegistered();
  const scope = await import('/static/next/stages/curate-scope.js');
  scope.resetScopeUi(); scope.setCommitPollMs(10); scope.setPreviewDebounceMs(0);
  globalThis.location = window.location; globalThis.history = window.history;
  window.matchMedia = window.matchMedia || (() => ({ matches: true, addEventListener() {}, removeEventListener() {} }));
  const app = await import('/static/next/app.js');
  Object.assign(app.state, { resourceType: 'db', selectedSlug: SLUG, stage: 'understanding', subTab: 'questions', investigations: [], investigation: '',
    workListSlug: null, workListIndex: false, me: { user_id: 'me' }, groups: [], databasesLoaded: true, filesystemsLoaded: true,
    databases: [{ slug: SLUG, group_slug: '' }], filesystems: [], perspectives: [], allPerspectives: [] });
  for (const id of ['content', 'intent-nav', 'rail-evidence', 'perspective-row', 'app-grid']) { const d = document.createElement('div'); d.id = id; document.body.appendChild(d); }
  app.renderIntentNav();
  const page = {
    document, s, scope, app,
    btn: () => document.querySelector('[data-scope-commit-panel] [data-scope-commit-btn]'),
    contents: async () => {
      (await until('the Contents tab', () => document.querySelector('[data-subtab="curate_contents"]'))).click();
      const fold = await until('the scope', () => document.querySelector('[data-scope-collapse]'));
      if (fold.getAttribute('aria-expanded') === 'false') fold.click();
      return until('the panel', page.btn);
    },
    curate: async () => { document.querySelector('#intent-nav button[data-stage="curate"]').click(); await wait(); return page.contents(); },
    away: async () => { document.querySelector('#intent-nav button[data-stage="understanding"]').click(); await until('the panel is gone', () => !page.btn()); },
    notice: () => document.querySelector('[data-notice-dialog]'),
  };
  await page.curate();
  return page;
}

test('left and returned to while a press is being sent: the new panel says so, cannot press twice, and follows it to its end', async () => {
  const p = await setUp();
  const first = p.btn();
  first.click(); await wait(20);
  assert.equal(first.textContent, 'sending…');
  await p.away();
  const again = await p.curate();
  assert.notEqual(again, first, 'the panel was redrawn');
  assert.equal(again.textContent, 'sending…');
  assert.equal(again.disabled, true);
  again.click(); await wait(20);
  assert.equal(p.s.posts, 1);
  p.s.accept();
  await until('the step ends on the panel that is on screen', () => p.document.querySelector('[data-scope-commit-step="publish_elements"][data-state="done"]'));
  assert.ok(p.s.polls >= 2);
});

test('the answer comes while the panel is not on screen: it is followed once the panel is drawn', async () => {
  const p = await setUp();
  p.btn().click(); await wait(20);
  await p.away();
  p.s.accept(); await wait(40);
  assert.equal(p.s.polls, 0);
  await p.curate();
  await until('the step ends', () => p.document.querySelector('[data-scope-commit-step="publish_elements"][data-state="done"]'));
});

test('a refusal is a pop-up and a line beside the button, and the button can be pressed again', async () => {
  const p = await setUp();
  p.btn().click(); await wait(20);
  p.s.refuse(409, 'the commit is disabled: nothing chosen');
  const box = await until('the pop-up', p.notice);
  assert.match(flat(box), /Not published.*nothing chosen/);
  const row = p.document.querySelector('[data-scope-commit-row]');
  assert.match(flat(row.querySelector('[data-scope-commit-refused]')), /not published · the commit is disabled: nothing chosen/);
  assert.equal(p.btn().disabled, false);
  assert.equal(p.btn().textContent, 'Publish · 1 schema');
  box.querySelector('[data-notice-close]').click();
  p.btn().click(); await wait(20);
  assert.equal(p.s.posts, 2);
  assert.equal(p.document.querySelector('[data-scope-commit-refused]'), null, 'the next press clears it');
  p.s.accept(); await wait(40);
});

test('a server error or no answer says that the press may still have been queued', async () => {
  const p = await setUp();
  p.btn().click(); await wait(20);
  p.s.refuse(500, 'Internal Server Error');
  assert.match(flat(await until('the pop-up', p.notice)), /Publish did not finish.*may still have been queued/);
  p.notice().querySelector('[data-notice-close]').click();
  p.btn().click(); await wait(20);
  p.s.answer.reject(new TypeError('Failed to fetch'));
  assert.match(flat(await until('the pop-up', p.notice)), /not responding.*may still have been queued/);
});

test('a refusal that comes while the person is elsewhere is a pop-up there, and is beside the button on return', async () => {
  const p = await setUp();
  p.btn().click(); await wait(20);
  await p.away();
  p.s.refuse(409, 'nothing chosen');
  assert.match(flat(await until('the pop-up', p.notice)), /nothing chosen/);
  const again = await p.curate();
  assert.equal(again.disabled, false);
  assert.match(flat(p.document.querySelector('[data-scope-commit-refused]')), /not published · nothing chosen/);
});

test('not permitted keeps its cue beside the button and is a pop-up too', async () => {
  const p = await setUp();
  p.btn().click(); await wait(20);
  p.s.refuse(403, 'you may not publish this');
  assert.match(flat(await until('the pop-up', p.notice)), /Not permitted.*you may not publish this/);
  assert.match(flat(p.document.querySelector('[data-scope-commit-refused]')), /not permitted/);
});

const ARCHIVED = { needs_confirmation: [{ node: 'schema:sales', name: 'sales', archived_guid: 'a1', words: 'archived', text: 'archived in Egeria' }] };
const reinclude = (p) => p.document.querySelector('[data-scope-reinclude-btn]');

test('an accepted Re-include is not offered again while it runs, on the same panel or a redrawn one', async () => {
  const p = await setUp(ARCHIVED);
  p.s.hold = true;                                 // the commit keeps running
  reinclude(p).click(); await wait(20);
  p.s.accept(); await wait(60);
  assert.equal(reinclude(p).textContent, 'Re-include');
  assert.equal(reinclude(p).disabled, true);
  reinclude(p).click(); await wait(20);
  assert.equal(p.s.posts, 1);
  await p.away(); await p.curate();
  assert.equal(reinclude(p).disabled, true);
  reinclude(p).click(); await wait(20);
  assert.equal(p.s.posts, 1);
  p.s.hold = false; await wait(60);
});

test('a refused Re-include can be pressed again', async () => {
  const p = await setUp(ARCHIVED);
  reinclude(p).click(); await wait(20);
  p.s.refuse(409, 'nothing chosen');
  await until('the pop-up', p.notice);
  assert.equal(reinclude(p).disabled, false);
  reinclude(p).click(); await wait(20);
  assert.equal(p.s.posts, 2);
  p.s.accept(); await wait(60);
});

test('hovering draws over a button and never replaces its fill; a disabled button does not answer', () => {
  const css = readFileSync(new URL('../../resource_explorer/web/static/next/index.html', import.meta.url), 'utf8');
  const rule = /(#app-grid button:hover[^{]*)\{([^}]*)\}/.exec(css);
  assert.ok(rule, 'the hover rule');
  assert.match(rule[2], /background-image:/);
  assert.doesNotMatch(rule[2], /background(-color)?:/, 'the fill under the words is left alone');
  const sel = rule[1].replace(/:hover/g, '').trim();
  const { document } = makeDomEnvironment();
  document.body.innerHTML = '<div id="app-grid"><button id="plain">a</button><button id="fill" class="bg-accent">b</button><button id="ink" class="bg-ink">d</button><button id="off" disabled>c</button></div>';
  const hit = (id) => document.getElementById(id).matches(sel);
  assert.deepEqual([hit('plain'), hit('fill'), hit('ink'), hit('off')], [true, true, true, false]);
});
