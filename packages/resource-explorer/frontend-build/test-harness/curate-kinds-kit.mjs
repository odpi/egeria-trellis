/** Shared fixtures for the T71-6 Curate harness (S0 baseline and the slices after it). Offline, SYNTHETIC: the real
 *  app.js and router behind a stub server per kind (repository, database, file system), in the shapes the
 *  curate-tabs-* tests use, with a few rows on purpose so per-row controls are drawn.
 *  `mount(kind, { fail })` opens Curate on that kind; `fail` is a list of URL fragments answered 500 (a read that
 *  does not arrive). */
import { makeDomEnvironment, ensureLoaderRegistered } from './dom-harness.mjs';
import { makeScopeStore } from './repo-scope-kit.mjs';
import { baseView, schema, table, person } from './scope-test-kit.mjs';

globalThis.CSS = globalThis.CSS || { escape: (v) => String(v).replace(/(["\\\]\[])/g, '\\$1') };
ensureLoaderRegistered();

export const wait = (ms = 250) => new Promise((r) => setTimeout(r, ms));
const ok = (b) => ({ ok: true, status: 200, json: async () => b });
export const TAB_OF = { curate_describe: 'describe', curate_contents: 'contents', curate_structure: 'structure' };

/* ── what every kind shares: Findable (tags, group) and What people say (ratings, notes, the journal) ─────────────── */

const by = (who) => ({ created_at: '2026-09-30T10:00:00', author: who, authored: true, author_label: who });
const CURATE = {
  tags: [{ tag: 'sales', ...by('mchessell') }, { tag: 'finance', ...by('dwolfson') }],
  allTags: [{ tag: 'sales', count: 3 }, { tag: 'finance', count: 2 }],
  feedback: [{ id: 'f1', rating: 4, category: 'usefulness', message: 'Good sample.', ...by('mchessell') }],
  notes: [{ id: 'n1', note: 'Use the sales schema only.', ...by('dwolfson') }],
  egeria: { items: [{ kind: 'tag', name: 'sales', label: 'sales', desired: true, state: 'in_egeria', word: 'in Egeria', reason: '', retry: false }], to_send: 0 },
  groups: [{ slug: 'finance', display_name: 'Finance' }, { slug: 'other', display_name: 'Other' }],
  journal: { entries: [{ id: 'j1', body: 'Owner asked for the sales schema only.', author: 'dwolfson', written_at: '2026-09-29T10:00:00', suggested_to: [] }], suggested_to: [] },
};
/** The shared bands' reads, or null when the URL is not one of them. */
function curateShared(u, method) {
  if (method !== 'GET') return null;
  if (u.includes('/api/curate/egeria-state/')) return ok(CURATE.egeria);
  if (u.endsWith('/api/curate/tags')) return ok(CURATE.allTags);
  const m = u.match(/\/api\/curate\/(tags-detail|tags|feedback|notes)\/[a-z]+\/[^/?]+/);
  if (m) return ok(m[1] === 'feedback' ? CURATE.feedback : m[1] === 'notes' ? CURATE.notes : CURATE.tags);
  if (u.includes('/api/projects/groups')) return ok(CURATE.groups);
  if (u.includes('/api/journal/')) return ok(CURATE.journal);
  return null;
}

/* ── the three kinds' stub servers (the shapes the curate-tabs-* tests use) ─────────────────────────────────────── */

const repoRow = (o) => ({ evidence: '', source: 'manifest_parse', state: 'measured', count: null, members: null, candidate: true, detail: {}, ...o });
const REPO_PLAN = () => ({
  technology_type: 'Git repository', disposition: 'using', in_population: true, last_surveyed_at: '2026-10-07T01:00:00',
  what_it_is: [repoRow({ kind: 'Library', label: 'A library' }), repoRow({ kind: 'Endpoint', label: 'Endpoint × 1' })],
  what_it_holds: [], relates: [], commits: [], writes: {}, keeps_current: 'x',
  made_of: [{ detail: { reviewed: 0, blueprints_reviewed: 0, blueprints_accepted: 0, blueprint_kinds: [], awaiting: { components: 3 } } }],
  awaiting: { components: 3 },
  survey: { exists: true, surveyed_at: '2026-10-07T01:00:00', age_seconds: 7200, annotations: 42, steps: 12, stale_steps: 0, stale: [] },
  project: { status: 'linked', word: 'project', name: 'P' },
});
const BRANCH = { path: 'packages/x', name: 'x', components: 3, accepted: 0, rejected: 0, undecided: 3, low_confidence: 0, types: {}, type: 'Service', ports: 0, own_ports: [], verdict: null };

function repoServer() {
  const scope = makeScopeStore();
  const state = { slug: 'egeria_git', in_egeria: true, asset_guid: 'asset-guid-0001', can_publish_again: true,
    project: { status: 'linked', word: 'project', name: 'P' }, row: { word: 'published', read_at: '2026-10-07T02:00:00', surveyed_at: '2026-10-07T01:00:00' },
    survey: { exists: true, surveyed_at: '2026-10-07T01:00:00', age_seconds: 7200, annotations: 42, steps: 12, stale_steps: 0, stale: [] } };
  return async (url, opts = {}) => {
    const u = String(url); const method = opts.method || 'GET';
    const shared = curateShared(u, method); if (shared) return shared;
    const body = opts.body ? JSON.parse(opts.body) : undefined;
    const err = (status, detail) => ({ ok: false, status, statusText: detail, json: async () => ({ detail }) });
    const scoped = await scope.handle(u, method, body, ok, err);
    if (scoped) return scoped;
    if (u.endsWith('/curate/commits/latest')) return ok({ curation: null });
    if (u.endsWith('/publish-state')) return ok(state);
    if (u.includes('/curate/plan')) return ok(REPO_PLAN());
    if (u.endsWith('/architecture/publish-plan')) return ok({ components: { to_write: [], in_egeria: 0 }, blueprints: { to_write: [], in_egeria: 0 }, label: 'Nothing to publish' });
    if (u.includes('/components/tree')) return ok({ branches: [BRANCH], total_components: 3, accepted: 0, reviewed: 0, topology: '' });
    if (u.includes('/components/blueprints')) return ok({ blueprints: [], perspectives: [] });
    if (u.includes('/api/analyses/facts')) return ok({ subjects: {} });
    if (u.endsWith('/dependencies')) return ok({ heading: 'Dependencies · by kind', kinds: [], counts: {}, runtime_state: '', rows: [] });
    if (u.includes('/catalogue-depth-offer')) return ok({ layer1_done: false });
    if (u.endsWith('/file-type-measurements')) return ok({ inventoried: true, profiles: [], retired: [] });
    if (u.endsWith('/egeria-surveys')) return ok([]);
    if (u.includes('/questions')) return ok({ questions: [] });
    if (u.includes('/api/context/')) return ok({ enrichment: {}, question_answers: {} });
    if (u.includes('/investigations') || u.includes('/subscriptions') || u.includes('/schedules')) return ok([]);
    return ok(u.includes('/api/curate/') ? [] : {});
  };
}

const DB_VIEW = () => baseView({
  declared: { declared: true, by: 'dwolfson', at: '2026-10-04T08:00:00', kind: 'first', baseline_survey_at: '' },
  schemas: [
    schema('sales', [table('sales', 'orders')], { explicit: person('catalogue'), effective: 'catalogue', state: 'chosen' }),
    schema('archive', [table('archive', 'orders')]),
    schema('plain', [table('plain', 'p1')]),
  ],
  counts: { schemas_offered: 3, schemas_catalogue: 1, schemas_leave_out: 0, schemas_undecided: 2 },
});
const DB_PREVIEW = () => ({
  can_commit: true, button: 'Publish · 1 schema', blockers: [], blocked_schemas: [], blocked_notes: [],
  attach: ['sales'], refused: [], leave_out: [], collisions: [],
  survey: { schemas: ['sales'], not_scopable: [], line: "Egeria's survey is limited to your chosen schemas" },
  manifest: { lines: [], schema_targets: 1, new_targets: 1, survey_schemas: ['sales'], zones: [], owner: '', whole_schemas_line: 'whole schemas' },
});

const DB_REVIEW = () => ({ items: [{ key: 'sales.orders.email::Email', path: 'sales.orders.email', data_class: 'Email Address', privacy_relevant: true, verdict: null, egeria: '' }],
  gone: [], confirmed: 0, rejected: 0, to_review: 1, to_send: 0, stays: 'Confirmed data classes go to Egeria only when you press Send.' });

function dbServer() {
  return async (url, opts = {}) => {
    const u = String(url); const method = opts.method || 'GET';
    const shared = curateShared(u, method); if (shared) return shared;
    if (/\/api\/databases\/[^/]+\/review$/.test(u)) return ok(DB_REVIEW());
    if (u.includes('/api/egeria/rules/dataclasses')) return ok([]);
    if (u.includes('/api/catalogue-scope/')) {
      if (method === 'GET' && u.endsWith('/commit-preview')) return ok(DB_PREVIEW());
      if (method === 'GET' && u.endsWith('/commits/latest')) return ok({ commit: null, terminal: null, age_hours: null, stale_unfinished: false, states: {} });
      if (method === 'GET') return ok(DB_VIEW());
      return ok({ state: 'ok' });
    }
    if (u.includes('/api/journal/')) return ok({ entries: [], suggested_to: [] });
    if (u.includes('/api/curate/') || u.includes('/api/projects/groups') || u.includes('/api/projects/?')) return ok([]);
    if (u.includes('/api/databases/')) return ok([{ slug: 'adventureworks', group_slug: '' }]);
    if (u.includes('/api/filesystems/')) return ok([{ slug: 'adventureworks', group_slug: '' }]);
    return ok({});
  };
}

const fsItem = (i) => ({ key: `d${i}/README.md`, file: `d${i}/README.md`, folder: `d${i}`, title: `Folder ${i}`, description: `About folder ${i}.`, listed: true, verdict: null });
const FS_CLASS = { key: 'a.csv::email::DataClass::Email', file: 'a.csv', column: 'email', data_class: 'Email Address', privacy_relevant: false, listed: true, verdict: null };
const FS_REVIEW = () => ({
  folders: { kind: 'fs_folder_description', run: 'r1', items: [0, 1, 2].map(fsItem), gone: [], not_kept: 0, proposed: 3, confirmed: 0, rejected: 0, to_review: 3 },
  classes: { kind: 'fs_data_class', run: 'm1', items: [FS_CLASS], gone: [], not_kept: 0, proposed: 1, confirmed: 0, rejected: 0, to_review: 1 },
  to_review: 4, confirmed: 0, proposed: 4,
  stays: 'Confirmed descriptions stay in Resource Explorer; confirmed data classes go to Egeria only when you press Send.' });

function fsServer() {
  return async (url, opts = {}) => {
    const u = String(url); const method = (opts.method || 'GET').toUpperCase();
    const shared = curateShared(u, method); if (shared) return shared;
    if (method === 'GET' && /\/review$/.test(u)) return ok(FS_REVIEW());
    if (u.includes('/api/journal/')) return ok({ entries: [], suggested_to: [] });
    if (u.includes('/api/analyses/facts')) return ok({ subjects: {} });
    if (u.includes('/api/filesystems/')) return ok([{ slug: 'loading_bay', group_slug: '' }]);
    if (u.includes('/api/curate/') || u.includes('/api/projects/groups') || u.includes('/api/projects/?')) return ok([]);
    if (u.includes('/questions')) return ok({ questions: [] });
    return ok({});
  };
}

export const KINDS = {
  repository: { type: 'repo', slug: 'egeria_git', server: repoServer, rows: { components: 2, branches: 1 },
    state: { projects: [{ slug: 'egeria_git' }] } },
  database: { type: 'db', slug: 'adventureworks', server: dbServer, rows: { schemas: 3, tables: 3, data_class_matches: 1, quality_checks: 0 },
    state: { databasesLoaded: true, filesystemsLoaded: true, databases: [{ slug: 'adventureworks', group_slug: '' }], filesystems: [] } },
  file_system: { type: 'filesystem', slug: 'loading_bay', server: fsServer, rows: { folder_descriptions: 3, data_class_proposals: 1 },
    state: { databasesLoaded: true, filesystemsLoaded: true, databases: [], filesystems: [{ slug: 'loading_bay', group_slug: '' }] } },
};

export async function mount(kind, { fail = [] } = {}) {
  const k = KINDS[kind];
  delete globalThis.localStorage;
  const { document, window } = makeDomEnvironment();
  Object.defineProperty(globalThis, 'localStorage', { value: window.localStorage, configurable: true, writable: true });
  window.HTMLElement.prototype.scrollIntoView = function scrollIntoView() {};
  const serve = k.server();
  globalThis.fetch = async (url, opts = {}) => (fail.some((f) => String(url).includes(f))
    ? { ok: false, status: 500, statusText: 'down', json: async () => ({ detail: 'down' }) }
    : serve(url, opts));
  (await import('/static/next/stages/curate-scope.js')).resetScopeUi();
  globalThis.location = window.location; globalThis.history = window.history;
  window.history.replaceState(null, '', '/next');
  window.matchMedia = window.matchMedia || (() => ({ matches: true, addEventListener() {}, removeEventListener() {} }));
  const app = await import('/static/next/app.js');
  Object.assign(app.state, { resourceType: k.type, selectedSlug: k.slug, stage: 'understanding', subTab: 'questions',
    investigations: [], investigation: '', workListSlug: null, workListIndex: false, me: { user_id: 'me' }, curate: {},
    curateSelection: null, groups: CURATE.groups, projects: [], perspectives: [], allPerspectives: [], ...k.state });
  for (const id of ['content', 'intent-nav', 'rail-evidence', 'perspective-row', 'app-grid']) {
    const d = document.createElement('div'); d.id = id; document.body.appendChild(d);
  }
  app.renderIntentNav();
  document.querySelector('#intent-nav button[data-stage="curate"]').click();
  await wait(600);
  return { document, app };
}

export const curateTabs = (app) => app.visibleSubTabs().map((t) => t.id).filter((id) => TAB_OF[id]);
export const panelOf = (document, id) => document.querySelector(`[data-curate-tab-panel="${TAB_OF[id]}"]`);
