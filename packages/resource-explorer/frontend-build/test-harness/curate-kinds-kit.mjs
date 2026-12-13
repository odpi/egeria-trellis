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
const CURATE_SMALL = {
  tags: [{ tag: 'sales', ...by('mchessell') }, { tag: 'finance', ...by('dwolfson') }],
  allTags: [{ tag: 'sales', count: 3 }, { tag: 'finance', count: 2 }],
  feedback: [{ id: 'f1', rating: 4, category: 'usefulness', message: 'Good sample.', ...by('mchessell') }],
  notes: [{ id: 'n1', note: 'Use the sales schema only.', ...by('dwolfson') }],
  egeria: { items: [{ kind: 'tag', name: 'sales', label: 'sales', desired: true, state: 'in_egeria', word: 'in Egeria', reason: '', retry: false }], to_send: 0 },
  groups: [{ slug: 'finance', display_name: 'Finance' }, { slug: 'other', display_name: 'Other' }],
  journal: { entries: [{ id: 'j1', body: 'Owner asked for the sales schema only.', author: 'dwolfson', written_at: '2026-09-29T10:00:00', suggested_to: [] }], suggested_to: [] },
};
/** The REAL shape's shared bands (see REAL below): what a curated resource carries after some months of use. */
const CURATE_REAL = {
  tags: ['metadata', 'governance', 'egeria', 'python', 'catalog', 'open-source'].map((tag, i) => ({ tag, ...by(i % 2 ? 'mchessell' : 'dwolfson') })),
  allTags: ['metadata', 'governance', 'egeria', 'python', 'catalog', 'open-source', 'sales', 'finance'].map((tag, i) => ({ tag, count: 9 - i })),
  feedback: [4, 5, 3].map((rating, i) => ({ id: `f${i}`, rating, category: 'usefulness', message: `Rating ${i + 1}.`, ...by(i % 2 ? 'mchessell' : 'dwolfson') })),
  notes: [0, 1, 2, 3].map((i) => ({ id: `n${i}`, note: `Curator note ${i + 1}.`, ...by('dwolfson') })),
  egeria: { items: ['metadata', 'governance', 'egeria'].map((name) => ({ kind: 'tag', name, label: name, desired: true, state: 'in_egeria', word: 'in Egeria', reason: '', retry: false })), to_send: 3 },
  groups: ['finance', 'platform', 'governance', 'research', 'other'].map((slug) => ({ slug, display_name: slug[0].toUpperCase() + slug.slice(1) })),
  journal: { entries: [0, 1, 2].map((i) => ({ id: `j${i}`, body: `Journal entry ${i + 1}.`, author: 'dwolfson', written_at: `2026-09-2${i}T10:00:00`, suggested_to: [] })), suggested_to: [] },
};
/** Which shape the mounted kind serves: 'small' (the S0 rows) or 'real'. Set by mount(). */
let SHAPE = 'small';

/** The shared bands' reads, or null when the URL is not one of them. */
function curateShared(u, method) {
  if (method !== 'GET') return null;
  const CURATE = SHAPE === 'real' ? CURATE_REAL : CURATE_SMALL;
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

/* ── the REAL shape (T71-6 S0, owner 2026-12-12: "under 20 controls can fail - but we need to review") ─────────────
 * Sizes like the resources Curate is used on, so the first-view gate can fail. Names are public or synthetic, never a
 * testbed's: the repository takes the shape of this repository (Trellis: its packages, docs, docker and scripts, and
 * the Python packages it depends on); the database and the file system are synthetic, sized like a working sales
 * database (ten schemas, about seventy tables) and a shared drive (forty folders). */
const TRELLIS_BRANCHES = [
  ['packages/resource-explorer', 180, 40], ['packages/egeria-advisor', 60, 12], ['packages/trellis-analytics', 35, 20],
  ['packages/trellis-ui', 20, 0], ['packages/trellis-context', 15, 15], ['packages/trellis-analytics/examples/steps', 10, 0],
  ['packages/resource-explorer/frontend-build', 8, 0], ['packages/egeria-advisor/frontend', 6, 6], ['docker', 5, 2],
  ['scripts', 12, 0], ['docs', 4, 0], ['tests', 3, 0],
].map(([path, components, accepted]) => ({ path, name: path.split('/').pop(), components, accepted, rejected: 0,
  undecided: components - accepted, low_confidence: Math.floor(components / 20), types: { Service: 1, Library: components - 1 },
  type: 'Library', ports: 0, own_ports: [], verdict: null }));
const REAL_REPO_PLAN = () => ({
  ...REPO_PLAN(),
  what_it_is: ['Library', 'Service', 'Command-line tool', 'Web application', 'Container image', 'MCP server']
    .map((kind) => repoRow({ kind, label: kind }))
    .concat(repoRow({ kind: 'Endpoint', label: 'Endpoint × 40', count: 40 })),
  what_it_holds: ['Documentation', 'Configuration', 'Test suite'].map((kind) => repoRow({ kind, label: kind })),
  relates: ['Depends on', 'Deployed with'].map((kind) => repoRow({ kind, label: kind })),
  made_of: [{ detail: { reviewed: 95, blueprints_reviewed: 1, blueprints_accepted: 1, blueprint_kinds: ['logical', 'deployment'], awaiting: { components: 263 } } }],
  awaiting: { components: 263 },
});
const REAL_CANDIDATES = [
  ...['docs', 'packages', 'docker', 'scripts', 'config'].map((locator) => ({ locator, kind: 'folder', label: 'worthy', reason: 'top_level_structural_folder' })),
  ...['README.md', 'QUICKSTART.md', 'CHANGELOG.md', 'RELEASE_NOTES.md', 'CODE_OF_CONDUCT.md', 'LICENSE', 'Makefile', 'pyproject.toml']
    .map((locator) => ({ locator, kind: 'file', label: 'worthy', reason: 'well_known_file' })),
  ...['architecture.md', 'packaging.md', 'trellis-architecture.md', 'runbook.md', 'security.md', 'testing.md']
    .map((f) => ({ locator: `docs/${f}`, kind: 'file', label: 'worthy', reason: 'well_known_file' })),
  ...['resource-explorer', 'egeria-advisor', 'trellis-analytics', 'trellis-ui', 'trellis-context']
    .map((p) => ({ locator: `packages/${p}`, kind: 'folder', label: 'worthy', reason: 'package_root' })),
  ...['compose.yaml', 'Dockerfile', 'entrypoint-resource-explorer.sh'].map((f) => ({ locator: `docker/${f}`, kind: 'file', label: 'not_worthy', reason: 'build file' })),
];
const DEP = (target_name, i) => ({ kind: 'build-time', dependent: 'trellis', dependent_type: 'repository', relation: 'requires', target_type: 'package',
  target_name, target_version: '', evidence: 'pyproject.toml', state: 'measured', state_words: 'measured · from pyproject.toml', key: `python:${target_name}@${i}` });
const REAL_DEPS = () => ({ heading: 'Dependencies · by kind', kinds: ['build-time', 'runtime', 'data'], counts: { 'build-time': 18, runtime: 0, data: 0 }, runtime_state: '',
  rows: ['fastapi', 'uvicorn', 'pyegeria', 'typer', 'rich', 'psycopg2-binary', 'pgvector', 'docling', 'sentence-transformers', 'textual',
    'mlflow', 'httpx', 'pydantic', 'sqlalchemy', 'jinja2', 'prefect', 'beeai-framework', 'pytest'].map(DEP) });
const BP = (perspective, cluster_name, n) => ({ perspective, cluster_name, members: Array.from({ length: n }, (_, i) => `m${i}`),
  member_status: Array.from({ length: n }, (_, i) => ({ slug: `m${i}`, verdict: i ? null : { verdict: 'accepted' } })), child_status: [], verdict: null });
const REAL_BLUEPRINTS = () => ({ perspectives: ['logical', 'deployment'], kinds: [],
  blueprints: [BP('logical', 'catalog services', 6), BP('logical', 'advisor', 4), BP('deployment', 'web and worker', 3), BP('deployment', 'shared postgres', 2)] });
const REAL_ARCH_PLAN = () => ({ components: { to_write: TRELLIS_BRANCHES.slice(0, 6).map((b) => ({ path: b.path, name: b.name, type: 'Library' })), in_egeria: 40 },
  blueprints: { to_write: [{ key: 'logical::catalog services', name: 'catalog services', state: 'new' }, { key: 'deployment::web and worker', name: 'web and worker', state: 'new' }], in_egeria: 1 },
  label: 'Publish 6 components · 2 blueprints' });

function realRepoServer() {
  const scope = makeScopeStore({ candidates: REAL_CANDIDATES });
  const small = repoServer();
  return async (url, opts = {}) => {
    const u = String(url); const method = opts.method || 'GET';
    const body = opts.body ? JSON.parse(opts.body) : undefined;
    const err = (status, detail) => ({ ok: false, status, statusText: detail, json: async () => ({ detail }) });
    if (!curateShared(u, method)) {
      const scoped = await scope.handle(u, method, body, ok, err);
      if (scoped) return scoped;
    }
    if (u.includes('/curate/plan')) return ok(REAL_REPO_PLAN());
    if (u.endsWith('/architecture/publish-plan')) return ok(REAL_ARCH_PLAN());
    if (u.includes('/components/tree')) return ok({ branches: TRELLIS_BRANCHES, total_components: 358, accepted: 95, reviewed: 95, topology: '' });
    if (u.includes('/components/blueprints')) return ok(REAL_BLUEPRINTS());
    if (u.endsWith('/dependencies')) return ok(REAL_DEPS());
    return small(url, opts);
  };
}

const SCHEMAS = [['sales', 14, 'catalogue'], ['person', 13, 'catalogue'], ['production', 25, 'catalogue'], ['purchasing', 5, 'catalogue'],
  ['hr', 6, 'leave_out'], ['reporting', 4, null], ['staging', 3, null], ['audit', 2, null], ['dbo', 1, null], ['archive_2023', 3, null]];
const REAL_DB_VIEW = () => baseView({
  declared: { declared: true, by: 'dwolfson', at: '2026-10-04T08:00:00', kind: 'first', baseline_survey_at: '' },
  schemas: SCHEMAS.map(([name, n, choice], i) => schema(name, Array.from({ length: n }, (_, t) => table(name, `t${t}`)),
    { ...(choice ? { explicit: person(choice), effective: choice, state: choice === 'catalogue' ? 'chosen' : 'left_out' } : {}), new_since: i === 6 })),
  counts: { schemas_offered: 10, schemas_catalogue: 4, schemas_leave_out: 1, schemas_undecided: 5 },
});
const REAL_DB_PREVIEW = () => ({ ...DB_PREVIEW(), button: 'Publish · 4 schemas', attach: ['sales', 'person', 'production', 'purchasing'],
  survey: { schemas: ['sales', 'person', 'production', 'purchasing'], not_scopable: [], line: "Egeria's survey is limited to your chosen schemas" } });
const REAL_DB_REVIEW = () => {
  const items = Array.from({ length: 25 }, (_, i) => ({ key: `sales.t${i}.c${i}::DC${i % 5}`, path: `sales.t${i}.c${i}`, data_class: ['Email Address', 'Phone Number', 'Postal Code', 'Person Name', 'Credit Card'][i % 5],
    privacy_relevant: i % 5 !== 2, verdict: i < 6 ? 'confirmed' : null, egeria: '' }));
  return { items, gone: [], confirmed: 6, rejected: 0, to_review: 19, to_send: 6, stays: DB_REVIEW().stays };
};
function realDbServer() {
  const small = dbServer();
  return async (url, opts = {}) => {
    const u = String(url); const method = opts.method || 'GET';
    if (curateShared(u, method)) return small(url, opts);
    if (/\/api\/databases\/[^/]+\/review$/.test(u)) return ok(REAL_DB_REVIEW());
    if (u.includes('/api/catalogue-scope/') && method === 'GET' && u.endsWith('/commit-preview')) return ok(REAL_DB_PREVIEW());
    if (u.includes('/api/catalogue-scope/') && method === 'GET' && !u.endsWith('/commits/latest')) return ok(REAL_DB_VIEW());
    return small(url, opts);
  };
}

const REAL_FS_REVIEW = () => {
  const folders = Array.from({ length: 40 }, (_, i) => fsItem(i));
  const classes = Array.from({ length: 12 }, (_, i) => ({ ...FS_CLASS, key: `f${i}.csv::c${i}::DataClass::DC`, file: `f${i}.csv`, column: `c${i}` }));
  return {
    folders: { kind: 'fs_folder_description', run: 'r1', items: folders, gone: [], not_kept: 0, proposed: 40, confirmed: 0, rejected: 0, to_review: 40 },
    classes: { kind: 'fs_data_class', run: 'm1', items: classes, gone: [], not_kept: 0, proposed: 12, confirmed: 0, rejected: 0, to_review: 12 },
    to_review: 52, confirmed: 0, proposed: 52, stays: FS_REVIEW().stays };
};
function realFsServer() {
  const small = fsServer();
  return async (url, opts = {}) => {
    const u = String(url); const method = (opts.method || 'GET').toUpperCase();
    if (!curateShared(u, method) && method === 'GET' && /\/review$/.test(u)) return ok(REAL_FS_REVIEW());
    return small(url, opts);
  };
}

/** The REAL shape's server per kind, and the rows it holds (recorded with the counts). */
const REAL = { repository: realRepoServer, database: realDbServer, file_system: realFsServer };
export const REAL_ROWS = {
  repository: { branches: TRELLIS_BRANCHES.length, components: 358, blueprints: 4, dependencies: 18, scope_candidates: REAL_CANDIDATES.length,
    what_it_is: 7, tags: 6, ratings: 3, notes: 4, journal: 3 },
  database: { schemas: SCHEMAS.length, tables: SCHEMAS.reduce((a, [, n]) => a + n, 0), data_class_matches: 25, tags: 6, ratings: 3 },
  file_system: { folder_descriptions: 40, data_class_proposals: 12, tags: 6, ratings: 3 },
};

export const KINDS = {
  repository: { type: 'repo', slug: 'egeria_git', server: repoServer, rows: { components: 2, branches: 1 },
    state: { projects: [{ slug: 'egeria_git' }] } },
  database: { type: 'db', slug: 'adventureworks', server: dbServer, rows: { schemas: 3, tables: 3, data_class_matches: 1, quality_checks: 0 },
    state: { databasesLoaded: true, filesystemsLoaded: true, databases: [{ slug: 'adventureworks', group_slug: '' }], filesystems: [] } },
  file_system: { type: 'filesystem', slug: 'loading_bay', server: fsServer, rows: { folder_descriptions: 3, data_class_proposals: 1 },
    state: { databasesLoaded: true, filesystemsLoaded: true, databases: [], filesystems: [{ slug: 'loading_bay', group_slug: '' }] } },
};

/** `route(url, method, opts)`: answer a request before the stub server does (undefined = not answered), for a test whose
 *  page reads the route while it draws. */
export async function mount(kind, { fail = [], shape = 'small', route = null } = {}) {
  SHAPE = shape;
  const k = KINDS[kind];
  delete globalThis.localStorage;
  const { document, window } = makeDomEnvironment();
  Object.defineProperty(globalThis, 'localStorage', { value: window.localStorage, configurable: true, writable: true });
  window.HTMLElement.prototype.scrollIntoView = function scrollIntoView() {};
  const serve = shape === 'real' ? REAL[kind]() : k.server();
  globalThis.fetch = async (url, opts = {}) => {
    if (fail.some((f) => String(url).includes(f))) return { ok: false, status: 500, statusText: 'down', json: async () => ({ detail: 'down' }) };
    const routed = route ? await route(String(url), (opts.method || 'GET').toUpperCase(), opts) : undefined;
    return routed !== undefined ? routed : serve(url, opts);
  };
  (await import('/static/next/stages/curate-scope.js')).resetScopeUi();
  globalThis.location = window.location; globalThis.history = window.history;
  window.history.replaceState(null, '', '/next');
  window.matchMedia = window.matchMedia || (() => ({ matches: true, addEventListener() {}, removeEventListener() {} }));
  const app = await import('/static/next/app.js');
  Object.assign(app.state, { resourceType: k.type, selectedSlug: k.slug, stage: 'understanding', subTab: 'questions',
    investigations: [], investigation: '', workListSlug: null, workListIndex: false, me: { user_id: 'me' }, curate: {},
    curateSelection: null, groups: (shape === 'real' ? CURATE_REAL : CURATE_SMALL).groups, projects: [], perspectives: [], allPerspectives: [], ...k.state });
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
