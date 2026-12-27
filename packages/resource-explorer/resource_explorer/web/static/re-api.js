/* re-api.js — the client half of Resource Explorer's API, as an ES module.
 *
 * Placed at /static/re-api.js rather than under /static/next/ deliberately:
 * it is meant to be imported by BOTH shells, and a module that lives inside
 * one UI's directory is a module the other will never adopt. Today only
 * /next imports it; rewiring index.html's inlined equivalents to import it
 * is a separate change with its own verification, because index.html's
 * copies carry behaviour (toasts, view routing) this module deliberately
 * does not.
 *
 * Every function here returns data or throws. Nothing in this file touches
 * the DOM, shows a toast, or knows what a tab is — that is what makes it
 * shareable.
 *
 * AUTH: /static/auth.js monkey-patches window.fetch to attach the bearer
 * token to same-origin requests, and it must be loaded before this module
 * issues its first call. This module does not re-implement that.
 */

const JSON_HEADERS = { 'Content-Type': 'application/json' };

/** A failed API call, carrying the status so a caller can tell 401 from 500. */
export class ApiError extends Error {
  constructor(status, message, path) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.path = path;
  }
}

/** The short word an Egeria security refusal is shown with (Brief I). */
export const REFUSED_BY_EGERIA_WORD = 'refused by Egeria';

/** The resource kind is never defaulted. A helper that needs `entityType`
 *  (or `resourceType`) throws, naming itself, when a caller omits it -- a
 *  silent 'repo' once resolved database/filesystem slugs as repo Projects
 *  ("Project 'X' not found") three separate times in one day. Returns the
 *  value so it can be used inline. */
export function requireKind(fnName, value, paramName = 'entityType') {
  if (typeof value !== 'string' || !value) {
    throw new Error(`${fnName}: ${paramName} is required`);
  }
  return value;
}

/** One failed response as an ApiError. A 401 `login_required` is a dead session, not this caller's
 *  failure: `re:session-dead` is raised (once per burst: repeats within a second are ignored, so the header
 *  is not redrawn N times) and the error carries the short message 'sign-in needed' with `loginRequired`.
 *  Callers that print `err.message` without branching on status now show only that short word. */
let lastSessionDead = 0;
async function apiErrorFrom(res, path) {
  let detail = res.statusText;
  let code = '';
  let refusedBy = '';
  let by = '';
  let unsent = false;
  try {
    const body = await res.json();
    detail = body.detail || body.message || detail;
    code = body.error || '';
    refusedBy = body.refused_by || '';
    by = body.by || '';          // 'egeria' only where Egeria itself answered (a cancel refusal)
    unsent = body.unsent === true;
  } catch (_) { /* a non-JSON error body is still an error */ }
  // Brief I: Egeria refused THIS person (its security connector, per person now). A refusal, shown
  // as one: the short word first, Egeria's own sentence after it. Never retried as anyone else.
  if (refusedBy === 'egeria') {
    const refused = new ApiError(res.status, `${REFUSED_BY_EGERIA_WORD}: ${detail}`, path);
    refused.refusedBy = 'egeria';
    refused.sentence = String(detail || '');
    return refused;
  }
  // Brief I: no caller, or the caller's Egeria sign-in expired. A dead session like login_required,
  // but the sentence is the server's ("your Egeria sign-in expired; sign in again"). F58: the
  // `egeria_token_refused` marker (Egeria restarted since the person signed in; auth.js has already
  // shown the sign-in form with the sentence) is the same kind of answer.
  if (res.status === 401 && (refusedBy === 'sign-in' || code === 'egeria_token_refused')) {
    const now = Date.now();
    if (now - lastSessionDead > 1000) {
      lastSessionDead = now;
      try { globalThis.document?.dispatchEvent(new globalThis.CustomEvent('re:session-dead')); } catch { /* no document */ }
    }
    const dead = new ApiError(401, String(detail || 'sign-in needed'), path);
    dead.loginRequired = true;
    dead.refusedBy = refusedBy || code;
    return dead;
  }
  if (res.status === 401 && code === 'login_required') {
    const now = Date.now();
    if (now - lastSessionDead > 1000) {
      lastSessionDead = now;
      try { globalThis.document?.dispatchEvent(new globalThis.CustomEvent('re:session-dead')); } catch { /* no document */ }
    }
    const dead = new ApiError(401, 'sign-in needed', path);
    dead.loginRequired = true;
    return dead;
  }
  const err = new ApiError(res.status, detail, path);
  if (by) err.by = by;
  if (unsent) err.unsent = true;
  return err;
}

/** D0 decision trace: where the person is working when they choose (the open work list, else the open
 *  investigation), sent on every write as `X-RE-Root` so the server records the choice under that root and never has
 *  to guess it from membership. app.js registers the source; with none, or nothing open, no header is sent
 *  ("unfiled"). */
let decisionRootSource = () => '';
export function setDecisionRootSource(fn) { decisionRootSource = typeof fn === 'function' ? fn : () => ''; }

function withDecisionRoot(options) {
  const method = String(options.method || 'GET').toUpperCase();
  if (method === 'GET' || method === 'HEAD') return options;
  let root = '';
  try { root = String(decisionRootSource() || ''); } catch { root = ''; }
  if (!root) return options;
  const headers = options.headers instanceof Headers ? Object.fromEntries(options.headers.entries()) : { ...(options.headers || {}) };
  return { ...options, headers: { ...headers, 'X-RE-Root': root } };
}

async function request(path, options = {}, read = (res) => res.json()) {
  let res;
  options = withDecisionRoot(options);
  try {
    res = await fetch(path, options);
  } catch (err) {
    // A network-level failure (the fetch() call itself threw — a plain
    // TypeError, "Failed to fetch"/"NetworkError", never an ApiError) means
    // window.location.origin never answered at all: the RE server is
    // stopped, or this tab points at a port nothing serves any more.
    // Left as the raw TypeError, every caller's own catch block reads
    // `err.message` and shows the literal string "Failed to fetch" —
    // found live, 2026-09-27: the "Register Database Server" dialog showed
    // it three times over ("Could not load registered servers: Failed to
    // fetch", "Failed to fetch", "✗ Request failed: Failed to fetch"),
    // which reads as three different failures, and as a DATABASE or Egeria
    // problem rather than what it actually is — this tab's own server is
    // unreachable. One clear message here fixes every caller at once.
    throw new ApiError(
      0,
      `Resource Explorer at ${window.location.origin} is not responding — `
        + 'the server may be stopped, or this tab may point at a port that '
        + 'is no longer served.',
      path,
    );
  }
  if (!res.ok) throw await apiErrorFrom(res, path);
  if (res.status === 204) return null;
  return read(res);
}

const get = (path) => request(path);
const post = (path, body) =>
  request(path, {
    method: 'POST',
    headers: JSON_HEADERS,
    body: body === undefined ? undefined : JSON.stringify(body),
  });
const patch = (path, body) =>
  request(path, {
    method: 'PATCH',
    headers: JSON_HEADERS,
    body: body === undefined ? undefined : JSON.stringify(body),
  });
const put = (path, body) =>
  request(path, {
    method: 'PUT',
    headers: JSON_HEADERS,
    body: body === undefined ? undefined : JSON.stringify(body),
  });
const del = (path) => request(path, { method: 'DELETE' });

/* ────────────────────────────────────────────────────────────────────────
 * A small TTL cache.
 *
 * The catalog and perspective vocabularies change when someone edits a YAML
 * file, not between two clicks, so re-fetching them per render is waste.
 * Answers are NOT cached: an answer's whole job is to say what is true now,
 * and a stale one is the failure this app spends most of its design effort
 * avoiding.
 * ──────────────────────────────────────────────────────────────────────── */
const CACHE_TTL_MS = 60_000;
const _cache = new Map();

async function cached(key, loader, ttl = CACHE_TTL_MS) {
  const hit = _cache.get(key);
  if (hit && Date.now() - hit.at < ttl) return hit.value;
  const value = await loader();
  _cache.set(key, { at: Date.now(), value });
  return value;
}

/** Drop every cached vocabulary. Call after anything that edits a catalog. */
export function clearCache() {
  _cache.clear();
}

/* ── Session ─────────────────────────────────────────────────────────── */

export const getPolicy = () => cached('policy', () => get('/api/auth/policy'));
export const getMe = () => get('/api/auth/me');

/* ── Resources ───────────────────────────────────────────────────────── */

/**
 * Every registered repo.
 *
 * NOTE the default filters, which are stronger than their names suggest:
 * `include_ignored=false` drops BOTH `ignored` and `abandoned` repos, and
 * `include_working_set_hidden=false` drops anything hidden from the personal
 * view. A sidebar that offers disposition facets has to ask for the full
 * list and filter client-side, or the facets for those two dispositions can
 * never have anything in them.
 */
export const listProjects = ({ includeIgnored = false, includeHidden = false } = {}) =>
  get(`/api/projects/?include_ignored=${includeIgnored}`
      + `&include_working_set_hidden=${includeHidden}`);

/** The Scouting-tier facts for one repo — this is where `homepage`,
 *  `last_published_at` and `egeria_link_stale` live; they are NOT on the
 *  summary row that the list endpoint returns. */
export const getScoutingOverview = (slug) =>
  get(`/api/projects/${encodeURIComponent(slug)}/scouting-overview`);
export const getProject = (slug) => get(`/api/projects/${encodeURIComponent(slug)}`);
export const listDatabases = () => get('/api/databases/');

/** Slice 22 — the whole Schemas → Tables → Columns tree for one database's
 *  Schema Inventory view, one call. See `schema_inventory_tree()`'s own
 *  docstring (survey_definition_adapter.py) for the shape. */
export const getSchemaInventoryTree = (slug) =>
  get(`/api/databases/${encodeURIComponent(slug)}/schema-inventory-tree`);
/** The Value profile tab: the header and one line per table; then one table's column rows when its card opens. */
export const getValueProfile = (slug) =>
  get(`/api/databases/${encodeURIComponent(slug)}/value-profile`);
export const getValueProfileTable = (slug, schema, table) =>
  get(`/api/databases/${encodeURIComponent(slug)}/value-profile/${encodeURIComponent(schema)}/${encodeURIComponent(table)}`);
export const listFilesystems = () => get('/api/filesystems/');

// ── Open data (OD1): portals, directories, search, import, the dataset page ──
const od = (path) => `/api/open-data${path}`;
export const listOpenDataPortals = () => get(od('/portals'));
export const registerOpenDataPortal = (body) => post(od('/portals'), body);
export const checkOpenDataPortal = (body) => post(od('/portals/check'), body);
export const listPortalSeeds = () => get(od('/portal-seeds'));
export const addPortalSeed = (feed_url) => post(od('/portal-seeds/add'), { feed_url });
export const openDataPrice = (slug, pages) => get(od(`/portals/${encodeURIComponent(slug)}/price?pages=${pages}`));
export const searchOpenData = (slug, body) => post(od(`/portals/${encodeURIComponent(slug)}/search`), body);
export const importOpenData = (slug, body) => post(od(`/portals/${encodeURIComponent(slug)}/import`), body);
export const openDataLensTerms = (lens, investigation = '') =>
  post(od(`/lens-terms${investigation ? `?investigation=${encodeURIComponent(investigation)}` : ''}`), lens);
export const listPortalDirectories = () => get(od('/directories'));
export const registerPortalDirectory = (body) => post(od('/directories'), body);
export const openDataDirectoryPrice = (slug, pages) => get(od(`/directories/${encodeURIComponent(slug)}/price?pages=${pages}`));
export const openDataScoutPrice = (wl) => get(od(`/work-lists/${encodeURIComponent(wl)}/scout-price`));
export const scoutOpenData = (wl) => post(od(`/work-lists/${encodeURIComponent(wl)}/scout`), {});
/** Re-import ONE dataset: read it again from its portal and refresh what is stored (the queued `external_data_scout`
 *  run, the same read the work list's scout makes per dataset). Returns {status, activity_id, run_id, price}. */
export const reimportOpenData = (slug, pressedOn = 'Resource Explorer Home') =>
  post(od(`/datasets/${encodeURIComponent(slug)}/analyses/external_data_scout/run?pressed_on=${encodeURIComponent(pressedOn)}`), {});
export const openDataProfileView = (wl) => get(od(`/work-lists/${encodeURIComponent(wl)}/profile`));
export const profileOpenData = (wl) => post(od(`/work-lists/${encodeURIComponent(wl)}/profile`), {});
export const openDataRefreshPrice = (wl) => get(od(`/work-lists/${encodeURIComponent(wl)}/refresh-price`));
export const refreshOpenData = (wl) => post(od(`/work-lists/${encodeURIComponent(wl)}/refresh`), {});
export const openDataPublishState = (slug) => get(od(`/datasets/${encodeURIComponent(slug)}/publish`));
export const publishOpenData = (slug) => post(od(`/datasets/${encodeURIComponent(slug)}/publish`), {});
export const addOpenDataLicenseType = (slug, body) => post(od(`/datasets/${encodeURIComponent(slug)}/license-type`), body);
export const fitOpenData = (wl, request, investigation = '') => post(od(`/work-lists/${encodeURIComponent(wl)}/fit`), { request, investigation });
export const putDataRequest = (inv, body) => put(od(`/investigations/${encodeURIComponent(inv)}/data-request`), body);
export const getDataRequest = (inv) => get(od(`/investigations/${encodeURIComponent(inv)}/data-request`));
export const repositoryDatasetState = (repoSlug) => get(od(`/repositories/${encodeURIComponent(repoSlug)}/dataset`));
export const importFromRepository = (body) => post(od('/import-from-repository'), body);
export const runPortalDirectory = (slug, body) => post(od(`/directories/${encodeURIComponent(slug)}/run`), body);
export const importDirectoryPortals = (slug, body) => post(od(`/directories/${encodeURIComponent(slug)}/import`), body);
export const listOpenData = () => get(od('/datasets'));
export const getOpenDataQuestions = (slug) => get(od(`/datasets/${encodeURIComponent(slug)}/questions`));
export const getOpenData = (slug) => get(od(`/datasets/${encodeURIComponent(slug)}`));
/** One open data analysis on one dataset: its price, read BEFORE the press, and the press itself (queued, never run in the request). */
export const openDataAnalysisPrice = (slug, analysisId) =>
  get(od(`/datasets/${encodeURIComponent(slug)}/analyses/${encodeURIComponent(analysisId)}/price`));
export const runOpenDataAnalysis = (slug, analysisId, pressedOn = 'Questions') =>
  post(od(`/datasets/${encodeURIComponent(slug)}/analyses/${encodeURIComponent(analysisId)}/run?pressed_on=${encodeURIComponent(pressedOn)}`), {});

/** Register a file system (Files step 1). The body is the route's own model: slug, display_name,
 *  local_mount_point, canonical_mount_point, group_slug. The Egeria server and platform come from the platform
 *  configuration the server already reads, never from this call. The answer is the STORED row. */
export const registerFilesystem = (payload) => post('/api/filesystems/', payload);
/** Edit a file system's description, reach record and lab flag (BRIEF-RE-REACH-PROVENANCE (d)): only the keys sent
 *  change; the registry only, nothing is sent to Egeria. */
export const editFilesystemDetails = (slug, fields) =>
  patch(`/api/filesystems/${encodeURIComponent(slug)}`, fields);
/** Edit a database's description (the registry only). Empty clears it. */
export const editDatabaseDescription = (slug, description) =>
  patch(`/api/databases/${encodeURIComponent(slug)}/description`, { description });
/** Can the server read this mount path? `{ state: readable | not_a_folder | not_readable | empty }`. A warning only. */
export const checkFilesystemMount = (path) => post('/api/filesystems/check-mount', { path });
/** Outcome 3 "Check reach" before Register: one list call under the root. `{ reachable, sentence, error, … }`. Stores
 *  nothing; a typed key is used for this one call. */
export const checkS3Reach = (payload) => post('/api/filesystems/check-reach', payload);
/** The installed reach mechanisms, the skipped ones by name, and whether a secrets store can hold a key. */
export const listReachMechanisms = () => get('/api/filesystems/reach-mechanisms');
/** Whether the root folder is attached in Egeria, from the newest read-back proof row. */
export const getFilesystemRootFolder = (slug) =>
  get(`/api/filesystems/${encodeURIComponent(slug)}/root-folder`);
/** Attach the root folder as an Egeria asset, as the signed-in person; the answer is the re-derived state. Curate's
 *  Publish also asks for what is saved on the page (`sendSavedItems`); every other press attaches the folder only. */
export const attachFilesystemRoot = (slug, { sendSavedItems = false } = {}) =>
  post(`/api/filesystems/${encodeURIComponent(slug)}/attach-root`, ...(sendSavedItems ? [{ send_saved_items: true, queued: true }] : []));

/** Whether this person may type an S3 file system's key in again: {can_press, refusal, owner}. Never the key. */
export const getFilesystemStoredKey = (slug) => get(`/api/filesystems/${encodeURIComponent(slug)}/stored-key`);
/** Type the key in again: tried first, stored only if it works. The key goes in the body and nowhere else. */
export const putFilesystemStoredKey = (slug, key) => put(`/api/filesystems/${encodeURIComponent(slug)}/stored-key`, key);
/** Check again. `chain` ({stage, n, m}) when it runs as a step of a stage survey: its activity entry then names the step. */
export const checkFilesystemReach = (slug, chain = null) =>
  post(`/api/filesystems/${encodeURIComponent(slug)}/reach`, chain ? { chain } : undefined);
/** The newest folder survey, whoever led it, in one shape. */
export const getFolderSurvey = (slug) => get(`/api/filesystems/${encodeURIComponent(slug)}/folder-survey`);
/** Run the folder survey: the probe runs first and decides who leads. `{ publish }` publishes Resource Explorer's walk. */
export const runFolderSurvey = (slug, body = {}) =>
  post(`/api/filesystems/${encodeURIComponent(slug)}/folder-survey`, { publish: false, ...body });

/** Files build step 1: Resource Explorer's measures BESIDE an Egeria-led folder survey (per-folder bulk and depth, owner and
 *  mode, hashes, narratives; per-file rows kept per run). 409 where Resource Explorer leads: its walk already measures them. */
export const runWalkExtensions = (slug, body = {}) =>
  post(`/api/filesystems/${encodeURIComponent(slug)}/walk-extensions`, { publish: false, ...body });
/** Curate's review of a file system's proposals (folder descriptions, data-class matches) with each signed verdict. */
export const getFilesystemReview = (slug) => get(`/api/filesystems/${encodeURIComponent(slug)}/review`);
/** One signed verdict (`confirm` | `reject`) on one proposal; answers the section it is in. */
export const putFilesystemReviewVerdict = (slug, kind, key, verdict) =>
  put(`/api/filesystems/${encodeURIComponent(slug)}/review/verdict`, { kind, key, verdict });
/** DVA: a database's data-class matches with each signed verdict and what Egeria holds for it. RE's own rows. */
export const getDatabaseReview = (slug) => get(`/api/databases/${encodeURIComponent(slug)}/review`);
/** One signed verdict (`confirm` | `reject`) on one database data-class match. Nothing goes to Egeria. */
export const putDatabaseReviewVerdict = (slug, key, verdict) =>
  put(`/api/databases/${encodeURIComponent(slug)}/review/verdict`, { kind: 'db_data_class', key, verdict });
/** The glossary terms suggested for a database's or a file system's columns, and one signed verdict on one of them. */
const glossaryAt = (kind, slug) => `/api/${kind === 'database' ? 'databases' : 'filesystems'}/${encodeURIComponent(slug)}/glossary-review`;
export const getGlossaryReview = (kind, slug) => get(glossaryAt(kind, slug));
export const putGlossaryVerdict = (kind, slug, key, verdict) =>
  put(`${glossaryAt(kind, slug)}/verdict`, { kind: kind === 'database' ? 'db_glossary_term' : 'fs_glossary_term', key, verdict });
/** TR-87: a person's "Request action" on one file-system finding of one step run; its own endpoint, never the publish
 *  choice's. Answers `{ nothing_new, annotation_guid, report_guid, words }`. */
export const requestFilesystemFindingAction = (slug, step, finding, run_id) =>
  post(`/api/filesystems/${encodeURIComponent(slug)}/findings/request-action`, { step, finding, run_id });
/** Files build step 5: the data-file profiles (column rows per run), priced before the run. */
export const runFileProfiles = (slug) => post(`/api/filesystems/${encodeURIComponent(slug)}/file-profiles`);
export const readFileProfilesFromEgeria = (slug) =>
  post(`/api/filesystems/${encodeURIComponent(slug)}/file-profiles/read-egeria`);
export const publishFileProfiles = (slug) =>
  post(`/api/filesystems/${encodeURIComponent(slug)}/file-profiles/publish`);
/** Files build step 6: run ONE Analytic Library step over the walk's kept rows (fs_change_rates, fs_duplicates,
 *  fs_activity, fs_permissions, fs_layout_signals). Queued: answers `{ status: 'started', activity_id, run_id }`; poll the activity. */
export const runFilesystemAnalysis = (slug, analysisId, { chain = null } = {}) => {
  // A step of a stage survey: its activity entry says "(<Stage> survey, step n of m)".
  const qs = chain ? `?${new URLSearchParams({ chain_stage: chain.stage, chain_n: String(chain.n), chain_m: String(chain.m) })}` : '';
  return post(`/api/filesystems/${encodeURIComponent(slug)}/analyses/${encodeURIComponent(analysisId)}/run${qs}`);
};
/** F1 step 2 stage B: the layout profiles a file system can use and the ones its owner chose:
 *  `{ slug, chosen: [id], available: [{ id, version, status, applies_to, declares_conformance, words }], changed_at }`. */
export const getFilesystemLayoutProfiles = (slug) => get(`/api/filesystems/${encodeURIComponent(slug)}/layout-profiles`);
export const getFilesystemLayoutUnits = (slug, limit) => get(`/api/filesystems/${encodeURIComponent(slug)}/layout-units?limit=${limit}`);
export const getFilesystemLayoutDrift = (slug) => get(`/api/filesystems/${encodeURIComponent(slug)}/layout-drift`);
/** RE layout L4: per chosen profile, its state in Egeria and what a publish would write. Reads only. */
export const getFilesystemLayoutPublish = (slug) => get(`/api/filesystems/${encodeURIComponent(slug)}/layout-publish`);
/** RE layout L4: WRITES TO EGERIA. Publish one chosen profile's layout and bind the root folder to it, in `mode`.
 *  Queued: answers `{ status: 'started', activity_id }` (follow the row), or, where it cannot be queued, the outcome. */
export const publishFilesystemLayout = (slug, profileId, mode) =>
  post(`/api/filesystems/${encodeURIComponent(slug)}/layout-publish`, { profile_id: profileId, mode, queued: true });
/** How this folder stands in Egeria to the registered folder it is inside and to the ones inside it. Reads only. */
export const getFilesystemFolderLinks = (slug) => get(`/api/filesystems/${encodeURIComponent(slug)}/folder-links`);
/** Exactly what linking this folder to the one it is inside would add to Egeria. Writes nothing. */
export const getFilesystemFolderLinksPlan = (slug) => get(`/api/filesystems/${encodeURIComponent(slug)}/folder-links/plan`);
/** WRITES TO EGERIA: adds the entries and links in `steps`, the list the person was shown and agreed to. */
export const linkFilesystemFolders = (slug, steps) => post(`/api/filesystems/${encodeURIComponent(slug)}/folder-links`, { steps });
/** RE layout L5: the stored comparison of each chosen profile with Egeria's findings (as of when it ran). Reads only. */
export const getFilesystemLayoutCompare = (slug) => get(`/api/filesystems/${encodeURIComponent(slug)}/layout-compare`);
/** RE layout L5: compare one chosen profile with Egeria's newest folder survey and keep the result. Writes nothing to
 *  Egeria. Queued: answers `{ status: 'started', activity_id }` (follow the row), or, where it cannot be queued, the row. */
export const compareFilesystemLayout = (slug, profileId) =>
  post(`/api/filesystems/${encodeURIComponent(slug)}/layout-compare`, { profile_id: profileId, queued: true });
/** RE layout L4: WRITES TO EGERIA. Detach the root folder from the profile's rule; never deletes. */
export const withdrawFilesystemLayout = (slug, profileId) =>
  post(`/api/filesystems/${encodeURIComponent(slug)}/layout-withdraw`, { profile_id: profileId });
/** Replace the chosen set (an empty list clears it): `{ slug, chosen, added, removed }`. */
export const putFilesystemLayoutProfiles = (slug, profileIds) =>
  put(`/api/filesystems/${encodeURIComponent(slug)}/layout-profiles`, { profile_ids: profileIds });
/** Files build step 7: read the narrative files the newest walk found, in full, into RE's search index (F11's long form). */
export const runNarrativeDocs = (slug) => post(`/api/filesystems/${encodeURIComponent(slug)}/narrative-docs`);
/** TR-71: queue one of a file system's slow presses (`survey`, `measure`, `profile`, `match-classes`, `read-narratives`). Answers
 *  `{ status: 'started', activity_id, run_id, press }` when it was queued; where it cannot be queued here (an Egeria-led survey,
 *  or a press that needs the person's Egeria session this process cannot hold) the press's ordinary synchronous answer. */
export const queueFilesystemPress = (slug, press, body = {}) => post(
  `/api/filesystems/${encodeURIComponent(slug)}/${{ survey: 'folder-survey', measure: 'walk-extensions', profile: 'file-profiles',
    'match-classes': 'class-match', 'read-narratives': 'narrative-docs', fingerprints: 'walk-extensions/publish-fingerprints',
    'discovery-contents': 'discovery-contents', 'suggest-terms': 'glossary-terms' }[press]}`,
  { ...body, queued: true });
/** T71-1: one stage's survey as ONE queued server run (its steps in turn in the worker; leaving the page stops nothing).
 *  Answers `{ status: 'started' | 'running', activity_id, run_id }`: 'running' is the same survey already going. */
export const runFilesystemStageSurvey = (slug, stage, step = '', { attachFirst = false } = {}) =>
  post(`/api/filesystems/${encodeURIComponent(slug)}/stage-survey`,
    { stage, ...(step ? { step } : {}), ...(attachFirst ? { attach_first: true } : {}) });
/** T71-1: Derive as ONE queued server run (every installed derived step in turn). Answers as the stage survey. */
export const runFilesystemDerive = (slug) => post(`/api/filesystems/${encodeURIComponent(slug)}/derive`);
/** T71-8a: a press with its missing prerequisites first, as ONE queued run that stops at the first step that does not
 *  finish ("Profile data files, then Match data classes"). Answers as the stage survey does, plus `words`. */
export const runFilesystemWithPrerequisites = (slug, press, profileId = '') =>
  post(`/api/filesystems/${encodeURIComponent(slug)}/with-prerequisites`, profileId ? { press, profile_id: profileId } : { press });
/** S8g C2: "Go beyond the limits…": what one hash pass past the caps would read, cost and be allowed (`offer`), starting
 *  it (one queued run), and cancelling it (hashing stops; what is done is kept). */
export const getHashBeyondLimits = (slug) => get(`/api/filesystems/${encodeURIComponent(slug)}/hash-beyond-limits`);
export const startHashBeyondLimits = (slug) => post(`/api/filesystems/${encodeURIComponent(slug)}/hash-beyond-limits`);
export const cancelHashBeyondLimits = (slug) =>
  post(`/api/filesystems/${encodeURIComponent(slug)}/hash-beyond-limits/cancel`);
/** T71-1: a database's multi-step press on Start as ONE queued server run: `name` 'scouting' (the quick overview) or
 *  'match' (Match data classes). Answers as the stage survey. */
export const runDatabaseChain = (slug, name) =>
  post(`/api/databases/${encodeURIComponent(slug)}/chain`, { name });
/** The Resource Locator's passage search: file systems whose pressed narrative files say something about `q`. */
export const findFilesystemsByPassages = (q) => get(`/api/filesystems/by-passages?q=${encodeURIComponent(q)}`);
/** Files build step 8: data_class_match over the file profiles (F7). Every match a proposal; nothing published. */
export const runClassMatch = (slug) => post(`/api/filesystems/${encodeURIComponent(slug)}/class-match`);

/* ── Start (web/routes/start.py) ─────────────────────────────────────────
 * The landing page's two reads: the cards in scope, then one card's detail. */
/** `{ investigation, cards, unread, unread_words, scope_words }`; `investigation` '' means everything the viewer may see. */
export const getStartCards = (investigation = '') =>
  get(`/api/start${investigation ? `?investigation=${encodeURIComponent(investigation)}` : ''}`);
/** One card: numbers, status line, needs-you lines, the button, and whether a run is in flight. */
export const getStartCard = (kind, slug) => get(`/api/start/${encodeURIComponent(kind)}/${encodeURIComponent(slug)}`);
/** What one card's Survey again or Match would run, what it takes and whether this person may start it (start_press).
 *  Starts nothing. `{ state, run, prerequisites, may, why, words, seconds, ask }`. */
export const getStartPress = (kind, slug) => get(`/api/start/${encodeURIComponent(kind)}/${encodeURIComponent(slug)}/press`);
/** Withdraw a publish that waits for a private investigation's owner (routes/start.py). Writes a close row; nothing is
 *  deleted. `{ withdrawn, activity_id }`. */
export const withdrawPublishWait = (kind, slug, waitId) =>
  post(`/api/start/${encodeURIComponent(kind)}/${encodeURIComponent(slug)}/waits/${encodeURIComponent(waitId)}/withdraw`);
/** Accept a local file system's current mount source as its source from now on (routes/filesystems.py, mount_source).
 *  One activity row says from what to what. `{ source, was, activity_id }`. */
export const acceptMountSource = (slug) => post(`/api/filesystems/${encodeURIComponent(slug)}/mount-source/accept`);
/** Check for changes (routes/change_checks.py): ask one resource's source now, or queue one check per member of a work
 *  list or an investigation. Reads the source only. The answer `{ result, compared, level, details, … }`, or the batch
 *  `{ batch_id, queued, not_checked }`; `getChangeCheck` reads either back by its id. */
export const startChangeCheck = (kind, slug, options = {}) => post('/api/v1/change-checks', { kind, slug, options });
export const startChangeCheckBatch = ({ workList = '', investigation = '' }) =>
  post('/api/v1/change-checks', workList ? { work_list: workList } : { investigation });
export const getChangeCheck = (id) => get(`/api/v1/change-checks/${encodeURIComponent(id)}`);
/** A repository's quick overview: the queued Scouting Scan (routes/projects.py). `{ slug, activity_id, run_id }`. */
export const queueRepoScoutingScan = (slug) => post(`/api/projects/${encodeURIComponent(slug)}/scouting-scan`);

/** Survey again for a repository whose code a check found changed: the survey steps that read its code, over the code as
 *  it is now (repo_read_again.py). The Scouting Scan reads no code. Answers as the Scouting Scan does. */
export const queueRepoReadCodeAgain = (slug) => post(`/api/projects/${encodeURIComponent(slug)}/read-code-again`);

/* ── Catalogue scope (Curate, database: what gets catalogued) ────────────
 * web/routes/catalogue_scope.py. A declared, signed, dated choice stored in
 * RE; the scope routes reach nothing of Egeria's (the commit routes below do).
 * Every write is answered 401 when nobody is signed in. */
const scopeUrl = (slug, tail = '') =>
  `/api/catalogue-scope/${encodeURIComponent(slug)}${tail}`;
export const getCatalogueScope = (slug) => get(scopeUrl(slug));
export const setCatalogueDepth = (slug, depth) => put(scopeUrl(slug, '/depth'), { depth });
export const setCatalogueNode = (slug, schema, table, choice) =>
  put(scopeUrl(slug, '/node'), { schema_name: schema, table_name: table || '', choice });
export const confirmCatalogueNode = (slug, schema, table) =>
  post(scopeUrl(slug, '/node/confirm'), { schema_name: schema, table_name: table || '' });
export const overrideCatalogueNode = (slug, schema, table) =>
  post(scopeUrl(slug, '/node/override'), { schema_name: schema, table_name: table || '' });
export const clearCatalogueNode = (slug, schema, table) =>
  post(scopeUrl(slug, '/node/clear'), { schema_name: schema, table_name: table || '' });
/** Bulk choice on schemas: `nodes` is [{schema, table?}], `choice` is
 *  'catalogue' | 'leave_out' | '' (clear); `allSchemas` means every offered one. */
export const setCatalogueNodes = (slug, nodes, choice, allSchemas = false) =>
  post(scopeUrl(slug, '/nodes'), {
    nodes: (nodes || []).map((n) => ({ schema_name: n.schema, table_name: n.table || '' })),
    choice, all_schemas: !!allSchemas });
export const redeclareCatalogueScope = (slug) => post(scopeUrl(slug, '/redeclare'));
/* The commit (Curate slice B). The preview READS Egeria (what hangs off each schema
 * being left out) and writes nothing; the commit and the read-back are 401 when
 * nobody is signed in, and the commit's body carries no scope: the record is the scope. */
export const getCatalogueCommitPreview = (slug) => get(scopeUrl(slug, '/commit-preview'));
/** What this person's Publish sends besides the catalog. RE's own rows: no Egeria read. */
export const getCatalogueSavedItems = (slug) => get(scopeUrl(slug, '/saved-items'));
export const postCatalogueCommit = (slug, refreshNow = false, confirmReinclude = [], surveyAgain = false) =>
  post(scopeUrl(slug, '/commit'), { refresh_now: !!refreshNow,
    ...(surveyAgain ? { survey_again: true } : {}),
    ...(confirmReinclude.length ? { confirm_reinclude: confirmReinclude } : {}) });   // S19: names each archived GUID confirmed
export const getCatalogueCommitRecord = (slug, id) =>
  get(scopeUrl(slug, `/commits/${encodeURIComponent(id)}`));
/** The newest commit for the database, read from the registry (a reload and a second tab see the same). Read-only. */
export const getCatalogueLatestCommit = (slug) => get(scopeUrl(slug, '/commits/latest'));
export const postCatalogueReadBack = (slug) => post(scopeUrl(slug, '/read-back'));
/** D1-b: the database-level press (writes DataSetContent links to Egeria; signed in). */
export const postCatalogueReanchor = (slug) => post(scopeUrl(slug, '/reanchor'));

/* ── Curate's publish table (web/routes/publish_table.py) ───────────────
 * A row per declared measure; a signed Publish | Keep in RE choice per row. Reads and writes RE only: the press is
 * the database's commit above, which sends the chosen measures inside RE's survey report. */
const publishTableUrl = (entityType, slug, tail = '') =>
  `/api/publish-table/${encodeURIComponent(entityType)}/${encodeURIComponent(slug)}${tail}`;
export const getPublishTable = (entityType, slug) => get(publishTableUrl(entityType, slug));
export const setPublishChoice = (entityType, slug, analysisId, measure, choice) =>
  put(publishTableUrl(entityType, slug, '/choice'), { analysis_id: analysisId, measure, choice });

/* ── Database servers (web/routes/db_servers.py) ────────────────────────
 *
 * Classic's (index.html) real mechanism for finding databases: a server is
 * registered once with stored credentials, then `discoverDatabases` connects
 * and lists what is actually on it (`DiscoveredDatabase` rows, each flagging
 * `is_registered` so an already-added database can be shown but disabled),
 * and `addDiscoveredDatabase` turns a chosen candidate into a real
 * `DatabaseEntity` row (what `listDatabases` above returns). Ported for
 * /next by db-server-discovery.js, reached from the sidebar's `find-repos`
 * action for `state.resourceType === 'db'`.
 */
export const listDbServers = () => get('/api/db-servers/');

export const registerDbServer = (payload) => post('/api/db-servers/register', payload);

export const deleteDbServer = (slug) =>
  request(`/api/db-servers/${encodeURIComponent(slug)}`, { method: 'DELETE' });

/** Test a REGISTERED server's stored credentials -- `overrides` lets a
 *  caller test host/port/credentials that haven't been saved yet, same as
 *  classic's `TestConnectionRequest` (all fields optional, falling back to
 *  the stored values server-side). */
export const testDbServer = (slug, overrides = {}) =>
  post(`/api/db-servers/${encodeURIComponent(slug)}/test`, overrides);

/** Test connection details BEFORE a server is registered at all -- classic's
 *  `_test-inline` route, used by the registration form's own "Test" button. */
export const testDbServerInline = (payload) => post('/api/db-servers/_test-inline', payload);

/** Connects to the server right now and returns what's actually there --
 *  read-only, like `searchDiscoveryRepos`: nothing is added to `databases`
 *  until `addDiscoveredDatabase` is called for a chosen row. */
export const discoverDatabases = (slug) =>
  post(`/api/db-servers/${encodeURIComponent(slug)}/discover`);

/** Run a SAVED source: discover on it, and the response says what is new since
 *  its last run (`previous_run_at`, `new_count`, `first_run`) and remembers this
 *  run's candidate set for the next one. */
export const runDatabaseSource = (slug) =>
  post(`/api/db-servers/${encodeURIComponent(slug)}/run`);

/** One-off discover on connection details typed into the dialog, nothing
 *  registered. The password is sent for this one connection only. */
export const discoverDatabasesInline = (payload) => post('/api/db-servers/_discover-inline', payload);

/** Registers one discovered database as a real `DatabaseEntity`. The route
 *  takes `database_name`/`display_name` as query params, not a JSON body
 *  (see db_servers.py's `add_database_from_server` signature) -- hence the
 *  query string here rather than `post()`'s JSON body. */
export const addDiscoveredDatabase = (slug, databaseName, displayName = '') =>
  post(`/api/db-servers/${encodeURIComponent(slug)}/add-database`
    + `?database_name=${encodeURIComponent(databaseName)}`
    + (displayName ? `&display_name=${encodeURIComponent(displayName)}` : ''));

/* ── CSV in and out (web/routes/discovery.py `/from-file/*`, `/candidates.csv`) ──
 *
 * The CSV contract is batch_io.py's. The browser sends the file's TEXT; the
 * server re-plans it on every call (the text is the truth, no rows travel).
 * No credential is ever in the file, the request or the response: a database row
 * names a registered server (`server`) or a reference name (`connection_ref`). */

/** The five-count preview. Writes nothing. `serverChoices` is {line: serverSlug}
 *  for rows that named no server. A refused file comes back 200 with `refused`. */
export const previewDiscoveryFile = (text, serverChoices = {}, investigation = '') =>
  post('/api/discovery/from-file/preview', { text, server_choices: serverChoices, investigation });

/** Apply a confirmed preview: {text, lines, server_choices, group, investigation,
 *  accept_changes: [{line, field}]}. */
export const importDiscoveryFile = (payload) => post('/api/discovery/from-file/import', payload);

/** Fetch any CSV export as {text, filename}; the filename is the server's own
 *  `re-<what>-<name>-<date>.csv`. Bearer auth rides on the patched fetch, which a
 *  plain download link would not carry. */
export async function fetchCsvFile(path, options = {}) {
  let res;
  try {
    res = await fetch(path, options);
  } catch (err) {
    throw new ApiError(0, `Resource Explorer at ${window.location.origin} is not responding.`, path);
  }
  if (!res.ok) throw await apiErrorFrom(res, path);
  const text = await res.text();
  const cd = (res.headers && res.headers.get && res.headers.get('content-disposition')) || '';
  const m = cd.match(/filename="?([^";]+)"?/);
  return { text, filename: m ? m[1] : 're-export.csv' };
}

/** A source's candidates, as the dialog shows them. */
export const fetchCandidatesCsv = (payload) =>
  fetchCsvFile('/api/discovery/candidates.csv',
    { method: 'POST', headers: JSON_HEADERS, body: JSON.stringify(payload) });

/** An investigation's in-scope members. */
export const fetchScopeCsv = (slug) =>
  fetchCsvFile(`/api/investigations/${encodeURIComponent(slug)}/scope.csv`);

/** A work list's members. */
export const fetchWorkListCsv = (slug) =>
  fetchCsvFile(`/api/work-lists/${encodeURIComponent(slug)}/export.csv`);

/* ── Catalog vocabularies ────────────────────────────────────────────── */

/** The perspectives that can actually narrow something — never a hardcoded
 *  list. The vocabulary is a union of the analysis and question catalogs and
 *  has changed size more than once. */
export const listPerspectives = () =>
  cached('perspectives', () => get('/api/analyses/perspectives'));

/** The whole vocabulary -- an audience, not a filter. */
export const listAllPerspectives = () =>
  cached('perspectives-all', () => get('/api/analyses/perspectives?scope=all'));

export const listAnalyses = (resourceType, { intent, perspective } = {}) => {
  const qs = new URLSearchParams();
  if (intent) qs.set('intent', intent);
  if (perspective) qs.set('perspective', perspective);
  const suffix = qs.toString() ? `?${qs}` : '';
  return cached(`analyses:${resourceType}${suffix}`, () =>
    get(`/api/analyses/${encodeURIComponent(resourceType)}${suffix}`));
};

/* ── Questions and answers ───────────────────────────────────────────── */

/** repo -> /api/projects/{slug}/scouting-questions (the original, and the
 *  only route that keeps that name — database/filesystem's equivalent
 *  routes are just called `.../questions`, added later). Not a general-
 *  purpose entity-type-to-path-prefix mapper: kept private and narrow to
 *  these two routes' actual shapes rather than invented as a shared utility
 *  nothing else needs yet. */
function _questionsPath(entityType, slug) {
  const enc = encodeURIComponent(slug);
  if (entityType === 'database') return `/api/databases/${enc}/questions`;
  if (entityType === 'filesystem') return `/api/filesystems/${enc}/questions`;
  if (entityType === 'open_data') return `/api/open-data/datasets/${enc}/questions`;
  return `/api/projects/${enc}/scouting-questions`;
}

/**
 * The question checklist for one resource and one funnel stage.
 *
 * `perspectives` is a Set or array; empty means all, which is the API's own
 * default — do not send an empty `perspectives=` param, it is not the same
 * thing as omitting it.
 *
 * `entityType` is REQUIRED (no default; omitting it throws) — pass the
 * `apiEntityType(state.resourceType)`-translated value at every /next
 * boundary crossing, same as `getSurveyCandidates`/`runSurveyDefinition`
 * already do, so a database's 'db' never reaches here untranslated.
 */
export function getQuestions(slug, { phase = 'scouting', perspectives = [], purposes = [], entityType } = {}) {
  requireKind('getQuestions', entityType);
  const qs = new URLSearchParams({ phase });
  const persp = [...perspectives];
  const purp = [...purposes];
  if (persp.length) qs.set('perspectives', persp.join(','));
  if (purp.length) qs.set('purposes', purp.join(','));
  return get(`${_questionsPath(entityType, slug)}?${qs}`);
}

/**
 * The answer envelope for one catalogued question, from the FactLayer.
 *
 * This is the source of the answer, the caveat and the state in a question
 * row. Facts arrive ALREADY JUDGED — each carries a state from
 * `surveyors/result_status.py`'s vocabulary (`measured`, `nothing_found`,
 * `partial`, `never_run`, `not_established`) rather than a bare value.
 *
 * An envelope whose `answerable` is false carries `blocked_reason` and MUST
 * NOT be rendered as a negative answer about the resource. For most of the
 * 41 catalogued questions that is the correct outcome, and inventing an
 * answer for them is exactly what this layer exists to prevent.
 *
 * `entityType` is REQUIRED (no default; omitting it throws), same as
 * `getQuestions()` above — pass `apiEntityType(state.resourceType)` at
 * every /next boundary crossing. Omitting it used to mean every lookup
 * silently searched the repo catalog regardless of the resource's real
 * type: a database/filesystem question worded identically to a repo one
 * matched the repo's entry (wrong analysis/mechanism, same slug); one
 * worded differently 404'd outright ("not in the catalog the answer layer
 * reads").
 */
export const getAnswer = (slug, question, entityType) =>
  get(`/api/analyses/facts/${encodeURIComponent(slug)}/answer`
      + `?question=${encodeURIComponent(question)}&entity_type=${encodeURIComponent(requireKind('getAnswer', entityType))}`);

/* ── Write paths ─────────────────────────────────────────────────────── */

/**
 * A repo's disposition.
 *
 * Keyed on `github_url`, NOT the slug — the endpoint is reachable for a repo
 * that has not been imported yet, and it resolves the slug server-side.
 * Passing a slug here silently fails to match anything.
 */
export const VALID_DISPOSITIONS = [
  'undecided', 'tracking', 'investigating', 'recommended',
  'using', 'abandoned', 'ignored',
];

export const setDisposition = (githubUrl, disposition, reason = '') =>
  post('/api/discovery/disposition', { github_url: githubUrl, disposition, reason });

/**
 * A database/filesystem's disposition — the entity-generic sibling of
 * `setDisposition`/`getDispositionHistory` above, added when
 * `repo_dispositions`' PK generalized from github_url alone to
 * (entity_type, entity_slug) (Backlog.md, "Disposition is NOT fixed here",
 * 2026-09-22). Keyed on `entitySlug` directly — no pre-import ambiguity to
 * resolve server-side the way a repo's github_url has, since a database/
 * filesystem's slug IS its stable identity from registration. Pass the
 * `apiEntityType()`-translated value ('database'/'filesystem'), never the
 * UI's own 'db' shorthand.
 */
export const getEntityDisposition = (entityType, entitySlug) =>
  get(`/api/discovery/disposition/${encodeURIComponent(entityType)}/${encodeURIComponent(entitySlug)}`);
export const setEntityDisposition = (entityType, entitySlug, disposition, reason = '') =>
  post(`/api/discovery/disposition/${encodeURIComponent(entityType)}/${encodeURIComponent(entitySlug)}`,
       { disposition, reason });
export const getEntityDispositionHistory = (entityType, entitySlug) =>
  get(`/api/discovery/disposition-history/${encodeURIComponent(entityType)}/${encodeURIComponent(entitySlug)}`);

/* ── Enrichment context ───────────────────────────────────────────────────
 *
 * Human-provided metadata for one resource. `question_answers` holds answers
 * to the catalog's Human-Supplied questions, keyed by a slug of the question
 * text — the catalog has no stable question id, so each stored answer also
 * carries the wording it was given for.
 *
 * POST replaces the whole document, so a caller changing one answer must
 * send back everything it read. That is why saveQuestionAnswer below does a
 * read-modify-write rather than posting a single field: posting one answer
 * alone would silently blank environment, sensitivity and the rest.
 */
/** Save ONE enrichment field. The server stamps author and date from the
 *  signed-in identity and does the read-modify-write, so two people setting
 *  two fields do not clobber each other. 401 when anonymous: a judgement
 *  needs an author.
 *
 *  `entityType` is REQUIRED (no default; omitting it throws) — pass the
 *  `apiEntityType(state.resourceType)`-translated value for a database/
 *  filesystem, same as `getContext`/`saveContext` above. The backend route
 *  (`context.py`) is already generic (`PATCH /{entity_type}/{slug}/field`);
 *  this wrapper used to hardcode 'repo' regardless of the resource actually
 *  being enriched, so a database/filesystem Enrichment save silently landed
 *  in the repo context bucket under that slug instead of its own bucket —
 *  a real write to the wrong place, not just a wrong read. */
// `picked`/`free_text`: Intended use only -- the list value and the typed text, sent apart (owner ruling
// 2026-10-13). Left out for every other field, so the server reads `value` as before.
export const saveEnrichmentField = (slug, key, { value = '', note = '', kind = 'judgement', source = '', evidence = {}, interim = false, picked, free_text } = {}, entityType) =>
  patch(`/api/context/${encodeURIComponent(requireKind('saveEnrichmentField', entityType))}/${encodeURIComponent(slug)}/field`, {
    key, value, note, kind, source, evidence, interim,
    ...(picked !== undefined || free_text !== undefined ? { picked: picked ?? '', free_text: free_text ?? '' } : {}),
  });

/* ── Documentation sources (Enrichment) ──────────────────────────────────
 * BRIEF-DATABASE-DOCUMENTATION-SOURCES.md slice 1, "Declare and probe".
 * `entityType` is 'database' or 'filesystem' — pass
 * `apiEntityType(state.resourceType)`, same as every other entity-generic
 * call in this file. */
export const getDocSources = (entityType, slug) =>
  get(`/api/doc-sources/${encodeURIComponent(entityType)}/${encodeURIComponent(slug)}`);
export const addDocSource = (entityType, slug, { url, label = '', sourceType = 'other' }) =>
  post(`/api/doc-sources/${encodeURIComponent(entityType)}/${encodeURIComponent(slug)}`,
    { url, label, source_type: sourceType });
export const recheckDocSource = (entityType, slug, sourceId) =>
  post(`/api/doc-sources/${encodeURIComponent(entityType)}/${encodeURIComponent(slug)}/${encodeURIComponent(sourceId)}/recheck`);
export const removeDocSource = (entityType, slug, sourceId) =>
  del(`/api/doc-sources/${encodeURIComponent(entityType)}/${encodeURIComponent(slug)}/${encodeURIComponent(sourceId)}`);

/* ── The journal ──────────────────────────────────────────────────────────
 * Append-only prose on a resource, with a server-stamped author. A
 * suggestion is routed by perspective or person and arrives as a work-list
 * entry for them — never a notification. */
// `entityType` is REQUIRED (no default; omitting it throws) — pass the
// `apiEntityType(state.resourceType)`-translated value for a database/
// filesystem, same as `getQuestions` above. The backend route was already
// entity-generic (`/api/journal/{entity_type}/{slug}`); only this wrapper
// was hardcoded to 'repo' (Backlog.md, "Disposition is NOT fixed here",
// 2026-09-22).
export const getJournal = (slug, entityType) =>
  get(`/api/journal/${encodeURIComponent(requireKind('getJournal', entityType))}/${encodeURIComponent(slug)}`);
export const writeJournal = (slug, body, suggestTo = [], entityType, compileId = null) =>
  post(`/api/journal/${encodeURIComponent(requireKind('writeJournal', entityType))}/${encodeURIComponent(slug)}`,
    { body, suggest_to: suggestTo, ...(compileId ? { compile_id: compileId } : {}) });

/** A stored chat turn as a journal entry. `confirm: false` writes nothing and returns the derived entry ({body, turn,
 *  already}); `confirm: true` writes it (or says `already`). Only the session and the exchange id travel: the server
 *  derives the entry from the stored exchange. `note` is the person's one optional addition, stored apart from it. */
export const writeJournalTurn = (investigation, { sessionId, exchangeId, note = '' }, { confirm = false } = {}) =>
  post(`/api/journal/investigation/${encodeURIComponent(investigation)}/turn`,
    { session_id: sessionId, exchange_id: exchangeId, note, confirm });

/** The person's answer to what chat proposed: 'add' or 'close' (not now). No text travels: the server writes what it stored
 *  when the proposal was shown. {state, written, result_id, words}. */
export const answerProposal = (id, answer) => post(`/api/chat-proposals/${encodeURIComponent(id)}/${answer}`, {});

/* ── Curate: tags, ratings (resource feedback) and Classic's curator notes ─
 * CURATE-UI-DATABASES-IMPLEMENTED.md. Every row from tags-detail, feedback
 * and notes carries `author`, `authored` and `author_label` (never blank).
 * Writes return 401 when nobody is signed in; deleting a signed note is a
 * 409 (append-only). Ratings and notes are local; tags and the group reach Egeria (Brief T, below). */
const curatePath = (kind, fn, entityType, slug) =>
  `/api/curate/${kind}/${encodeURIComponent(requireKind(fn, entityType))}/${encodeURIComponent(slug)}`;
export const getCurateAllTags = () => get('/api/curate/tags');
export const getCurateTagsDetail = (entityType, slug) =>
  get(curatePath('tags-detail', 'getCurateTagsDetail', entityType, slug));
export const addCurateTag = (entityType, slug, tag) =>
  post(curatePath('tags', 'addCurateTag', entityType, slug), { tag });
export const removeCurateTag = (entityType, slug, tag) =>
  del(`${curatePath('tags', 'removeCurateTag', entityType, slug)}/${encodeURIComponent(tag)}`);
export const getCurateFeedback = (entityType, slug) =>
  get(curatePath('feedback', 'getCurateFeedback', entityType, slug));
export const addCurateFeedback = (entityType, slug, { rating = null, category = '', message }) =>
  post(curatePath('feedback', 'addCurateFeedback', entityType, slug), { rating, category, message });
export const getCurateNotes = (entityType, slug) =>
  get(curatePath('notes', 'getCurateNotes', entityType, slug));
export const deleteCurateNote = (noteId) =>
  del(`/api/curate/notes/${encodeURIComponent(noteId)}`);
/* Brief T: tags are public InformalTags and the RE group is a Folio in Egeria. The state per tag and for the
 * group comes from the server's plan (curation_egeria.curation_plan), read from the outbox rows; a sync sends what
 * it names, and `retry` re-sends ONE failed link or unlink as a new write. */
export const getCurateEgeriaState = (entityType, slug) =>
  get(curatePath('egeria-state', 'getCurateEgeriaState', entityType, slug));
/** Brief F: a person's retry of ONE failed (dead) tag or group link/unlink. A bare send is gone: the page's ONE
 *  Publish sends tags and the group (the server answers 409 without `retry`). */
export const syncCurateEgeria = (entityType, slug, retry = null) =>
  post(curatePath('egeria-sync', 'syncCurateEgeria', entityType, slug), retry ? { retry } : {});
/** Brief F: each rating's and journal entry's state in Egeria for the signed-in viewer (feedback_egeria.feedback_plan). */
export const getCurateFeedbackState = (entityType, slug) =>
  get(curatePath('feedback-state', 'getCurateFeedbackState', entityType, slug));

export const getContext = (entityType, slug) =>
  get(`/api/context/${entityType}/${encodeURIComponent(slug)}`);

export const saveContext = (entityType, slug, data) =>
  post(`/api/context/${entityType}/${encodeURIComponent(slug)}`, data);

/** Slug for one catalog question. Lowercased words, non-alphanumerics
 *  collapsed to '-'. Must match nothing else in the system: it is only ever
 *  compared against itself. */
export function questionKey(text) {
  return String(text || '').toLowerCase().replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '').slice(0, 80);
}

/** Save ONE human-question answer, author-stamped by the server.
 *
 * ENRICHMENT-E0-ROW-ANATOMY (docs/design-notes/exchange/REPLY-DESIGNER-ENRICHMENT-
 * STAGE-IA.md §0.3): this used to be a client-side read-modify-write
 * against the whole context document (`getContext` then `saveContext`),
 * and the answer it built carried only `answered_at` — no author, because
 * nothing on the client can be trusted as one, and nothing asked the
 * server for it either. It now calls the same PATCH-one-field shape as
 * `saveEnrichmentField` above (`context.py`'s `save_answer`, mirroring
 * `save_field`): the server does its own read-modify-write on
 * `question_answers` and stamps `answered_by`/`answered_at` from the
 * signed-in identity, the same way `save_field` stamps `author`/`set_at`
 * on an enrichment field. 401 when anonymous, same reasoning as an
 * enrichment judgement: an answer with no author is not an answer.
 *
 * Returns `{ key, answer }` — `answer` is the server's stored
 * `QuestionAnswer`, for the caller to put straight into
 * `state.contextAnswers` rather than reconstructing it client-side. */
export const saveQuestionAnswer = (entityType, slug, question, answer) =>
  patch(`/api/context/${encodeURIComponent(entityType)}/${encodeURIComponent(slug)}/answer`, { question, answer });

/** ENRICHMENT-E1-CONTEXT-TAB (2026-09-29 amendment): the Enrichment stage's
 *  "Survey & analyses" map — every `intent: enrichment` catalog entry for
 *  this resource type, each with its current unlock state, computed
 *  server-side through the prerequisite resolver's new human-input
 *  precondition kind (`step_preconditions.human_input_state`). Returns
 *  `{ analyses: [{id, name, requires_input, unlocked, reason, state}] }` —
 *  an empty list for a resource type with no enrichment-tier entries
 *  (repo, filesystem, today), which is the map having nothing to say, not a
 *  failed read. */
export const getEnrichmentAnalysesMap = (entityType, slug) =>
  get(`/api/context/${encodeURIComponent(entityType)}/${encodeURIComponent(slug)}/enrichment-analyses`);

export const getDispositionHistory = (githubUrl) =>
  get(`/api/discovery/disposition-history?github_url=${encodeURIComponent(githubUrl)}`);

/**
 * Hide or unhide a resource in the personal working set.
 *
 * A view preference, not a judgement about the resource, and a different
 * axis from disposition — the endpoint's own docstring is explicit about
 * that. Nothing is deleted.
 */
export const setWorkingSetHidden = (entityType, entitySlug, hidden) =>
  post('/api/discovery/working-set', {
    entity_type: entityType, entity_slug: entitySlug, hidden,
  });

/**
 * Unregister a repo and delete its local survey data.
 *
 * DESTRUCTIVE and irreversible: it drops the repo's pgvector collections and
 * removes the registry row. The endpoint takes no confirmation flag of any
 * kind, so the only confirmation that will ever exist is the caller's.
 */
export const removeProject = (slug) =>
  request(`/api/projects/${encodeURIComponent(slug)}`, { method: 'DELETE' });

/**
 * Unregister a database / filesystem and delete its local survey data —
 * the database.py `DELETE /{slug}` and filesystems.py `DELETE /{slug}/`
 * siblings of `removeProject` above. Same caution applies: no confirmation
 * flag, irreversible, caller must confirm before calling.
 *
 * The trailing slash on the filesystem route is real (filesystems.py's
 * `delete_filesystem` is registered at `/{slug}/`, not `/{slug}`) — dropped,
 * this 404s.
 */
export const removeDatabase = (slug) =>
  request(`/api/databases/${encodeURIComponent(slug)}`, { method: 'DELETE' });
/** P1: `children` is 'keep' (the default: they stay as top-level resources) or 'remove' (they go too). */
export const removeFilesystem = (slug) =>
  request(`/api/filesystems/${encodeURIComponent(slug)}/`, { method: 'DELETE' });

/** P1: remove a file system and the parts made resources of their own from it. `removeFilesystem` keeps them,
 *  as resources of their own with the link cleared (the route's default, `children=keep`). */
export const removeFilesystemAndParts = (slug) =>
  request(`/api/filesystems/${encodeURIComponent(slug)}/?children=remove`, { method: 'DELETE' });

/** P1 "Make it a resource": what the confirm offers for one folder, and the press itself. */
export const getSubResourceOptions = (slug, locator, current = '') =>
  get(`/api/filesystems/${encodeURIComponent(slug)}/sub-resources/options?locator=${encodeURIComponent(locator)}`
    + `&current=${encodeURIComponent(current || '')}`);
export const listFilesystemParts = (slug) => get(`/api/filesystems/${encodeURIComponent(slug)}/sub-resources`);
export const makeSubResource = (slug, body) =>
  post(`/api/filesystems/${encodeURIComponent(slug)}/sub-resources`, body);

/** Dispatch to whichever of the three deletes above matches an
 *  `apiEntityType()`-translated entity type — the frontend's equivalent of
 *  `POST /{slug}/group`'s server-side dispatch by resource type
 *  (projects.py), since repo/database/filesystem deletion are three
 *  genuinely different registry operations with no single shared route. */
/** Why this caller may not remove the resource, or '' when they may: the server's own rule (`resource_rights`,
 *  `GET /api/resource-rights/{kind}/{slug}/removal`). The screens hide or disable Remove with these words; the
 *  removal route asks again and stays the gate. `entityType` is the server's kind: repo, database, filesystem,
 *  server, discovery_source, portal. */
export const getRemovalRefusal = (entityType, slug) =>
  get(`/api/resource-rights/${encodeURIComponent(entityType)}/${encodeURIComponent(slug)}/removal`)
    .then((r) => (r && r.refusal) || '');

export const removeEntity = (entityType, slug) =>
  entityType === 'database' ? removeDatabase(slug)
    : entityType === 'filesystem' ? removeFilesystem(slug)
    : removeProject(slug);

/* ── Groups ──────────────────────────────────────────────────────────── */

export const listGroups = () => cached('groups', () => get('/api/projects/groups'));

/** Ungrouped repos sharing a GitHub org, suggested (never auto-applied) as
 * candidate groupings — see projects.py's `suggest_groups()` docstring. */
export const groupSuggestions = () => get('/api/projects/groups/suggestions');

export const createGroup = (slug, displayName, description = '') =>
  post('/api/projects/groups', { slug, display_name: displayName, description });

/**
 * Delete a group. Does NOT delete its member resources — they return to
 * Ungrouped (`resources_unassigned` in the response is the count that did).
 * The route takes no confirmation flag of any kind, so the only
 * confirmation that will ever exist is the caller's — same rule as
 * `removeProject` above.
 */
export const deleteGroup = (slug) =>
  request(`/api/projects/groups/${encodeURIComponent(slug)}`, { method: 'DELETE' });

export const assignGroup = (slug, groupSlug, resourceType) =>
  post(`/api/projects/${encodeURIComponent(slug)}/group`,
       { resource_type: requireKind('assignGroup', resourceType, 'resourceType'), group_slug: groupSlug });

/* ── Discovery sources ───────────────────────────────────────────────────
 *
 * Named, reusable "where do we scout" configs (routes/discovery.py). Two
 * shapes share one create/list/delete surface: `source_type: 'search'`
 * (saved GitHub search filters) and `'list'` (a curated URL list, optionally
 * bound to a `fetch_kind` auto-fetcher like a foundation's landscape.yml).
 *
 * `run` is READ-ONLY — it returns candidate repos for review, exactly like
 * a live search, and imports NOTHING on its own (checked against the route:
 * web/routes/discovery.py's run_discovery_source calls the same search/
 * list-enrichment helpers as /search and returns DiscoveredRepo rows).
 * Turning those candidates into registered projects is the separate
 * `importDiscoveredRepos` call below — the admin UI must show the run's
 * results and let a person choose what (and where) to import rather than
 * treating "run" as if it already wrote anything.
 *
 * `previewSourceRefresh`/`applySourceRefresh` split the same way, but the
 * server enforces it: refresh (GET-shaped POST) never persists, and apply
 * re-fetches rather than trusting a client-held diff, so the applied state
 * always matches a fetch that just happened.
 */
export const listDiscoverySources = () => get('/api/discovery/sources');

export const createDiscoverySource = (slug, displayName, sourceType, config) =>
  post('/api/discovery/sources', { slug, display_name: displayName, source_type: sourceType, config });

export const deleteDiscoverySource = (slug) =>
  request(`/api/discovery/sources/${encodeURIComponent(slug)}`, { method: 'DELETE' });

export const runDiscoverySource = (slug) =>
  post(`/api/discovery/sources/${encodeURIComponent(slug)}/run`);

export const previewSourceRefresh = (slug) =>
  post(`/api/discovery/sources/${encodeURIComponent(slug)}/refresh`);

export const applySourceRefresh = (slug) =>
  post(`/api/discovery/sources/${encodeURIComponent(slug)}/refresh-apply`);

/** A live, unsaved GitHub search — used both by a plain preview and by the
 *  "save this search as a source" flow, so what you saved is provably what
 *  you saw. */
export const searchDiscoveryRepos = (filters) => post('/api/discovery/search', filters);

export const listQuickListSources = () => cached('discovery-quick-list-sources', () => get('/api/discovery/quick-list-sources'));

/** Queues a background import of the given DiscoveredRepo-shaped candidates.
 *  Returns immediately (`{queued, skipped, in_flight, batch_id}`): the batch's
 *  activity rows already exist as 'running'; poll `getImportStatus(batch_id)`. */
export const importDiscoveredRepos = (repos, { groupSlug = '', sourceLabel = 'search' } = {}) =>
  post('/api/discovery/import', {
    repos: repos.map((r) => ({
      github_url: r.html_url, display_name: r.full_name, description: r.description || '',
    })),
    group_slug: groupSlug,
    source_label: sourceLabel,
  });

/** Progress of an import batch, read from its persisted activity rows:
 *  `{status, done, summary, repos: {github_url: {state, detail}}}` where state is
 *  importing | imported | already_registered | failed. */
export const getImportStatus = (batchId) => get(`/api/discovery/import/${encodeURIComponent(batchId)}`);

/** A pasted/uploaded CSV or newline list of GitHub URLs, turned into the
 *  same DiscoveredRepo rows a search would — read-only, same as search:
 *  nothing is registered until the caller selects rows and calls
 *  `importDiscoveredRepos`. An account URL in the list (e.g.
 *  `github.com/apache`) is expanded into its member repos server-side and
 *  reported back in `expanded_orgs`, since a bare account isn't itself a
 *  repo — see `discovery.py`'s `discover_from_list` docstring. */
export const discoverFromList = (text) => post('/api/discovery/from-list', { text });

/** The inventory CSV export — raw text + filename, not `get()`'s JSON path,
 *  since the response is `text/csv` with a `Content-Disposition` header.
 *  Deliberately does not touch the DOM (no Blob, no anchor click): classic's
 *  `_downloadInventory` (index.html) found that a plain `<a download>`
 *  quietly saved a 404's `{"detail":"Not Found"}` body as a `.csv`-shaped
 *  file that looked like a real export — checking `res.ok` here, before any
 *  caller touches the response as a file, is what a blob-download helper in
 *  the DOM layer cannot do on its own. */
export async function fetchInventoryCsv() {
  const res = await fetch('/api/discovery/inventory.csv');
  if (!res.ok) throw await apiErrorFrom(res, '/api/discovery/inventory.csv');
  const text = await res.text();
  const cd = res.headers.get('content-disposition') || '';
  const m = cd.match(/filename="?([^";]+)"?/);
  const filename = m ? m[1] : `re-inventory-${new Date().toISOString().slice(0, 10)}.csv`;
  return { text, filename };
}

/* ── Investigations ──────────────────────────────────────────────────── */
/* The full route surface lives here, in one place (a second, partial
 * `Investigations` section used to sit further down in this file with just
 * `listInvestigations` -- merged in here). `web/routes/investigations.py`
 * is the source of truth for every path and body shape below. */

export const listInvestigations = ({ includeClosed = false } = {}) =>
  get(`/api/investigations/?include_closed=${includeClosed}`);

export const getInvestigationPurposes = () => get('/api/investigations/purposes');

export const getInvestigationClassifications = () => get('/api/investigations/classifications');

export const getInvestigation = (slug) => get(`/api/investigations/${encodeURIComponent(slug)}`);

export const createInvestigation = ({
  displayName, description = '', purposes = [], purposeText = '',
  projectClassification = 'StudyProject', egeriaBinding = 'egeria', hypothesis = '',
  egeriaProjectGuid = '', egeriaProjectQualifiedName = '', visibility = null,
} = {}) =>
  post('/api/investigations/', {
    display_name: displayName, description, purposes, purpose_text: purposeText,
    project_classification: projectClassification, egeria_binding: egeriaBinding, hypothesis,
    egeria_project_guid: egeriaProjectGuid, egeria_project_qualified_name: egeriaProjectQualifiedName,
    // F56: creator-only | shared; null takes the kind's default on the server.
    ...(visibility ? { visibility } : {}),
  });

export const updateInvestigation = (slug, fields) =>
  patch(`/api/investigations/${encodeURIComponent(slug)}`, fields);

export const listInvestigationMembers = (slug) =>
  get(`/api/investigations/${encodeURIComponent(slug)}/members`);

export const addInvestigationMember = (slug, entityType, entitySlug, rationale = '') =>
  post(`/api/investigations/${encodeURIComponent(slug)}/members`, {
    entity_type: entityType, entity_slug: entitySlug,
    membership_rationale: rationale, state: 'in-scope',
  });

export const removeInvestigationMember = (slug, entityType, entitySlug) =>
  request(`/api/investigations/${encodeURIComponent(slug)}/members/`
          + `${encodeURIComponent(entityType)}/${encodeURIComponent(entitySlug)}`,
          { method: 'DELETE' });

export const closeInvestigation = (slug) => post(`/api/investigations/${encodeURIComponent(slug)}/close`);

export const suspendInvestigation = (slug) => post(`/api/investigations/${encodeURIComponent(slug)}/suspend`);

export const reopenInvestigation = (slug) => post(`/api/investigations/${encodeURIComponent(slug)}/reopen`);

/** Give an investigation an owner (a Portal admin's or curator's act; 403 with words for anyone else). */
export const setInvestigationOwner = (slug, owner) =>
  put(`/api/investigations/${encodeURIComponent(slug)}/owner`, { owner });

export const bindInvestigationEgeriaProject = (slug, {
  status = 'unset', egeriaProjectGuid = '', egeriaProjectQualifiedName = '', freeTextName = '',
} = {}) =>
  put(`/api/investigations/${encodeURIComponent(slug)}/egeria-project`, {
    status, egeria_project_guid: egeriaProjectGuid,
    egeria_project_qualified_name: egeriaProjectQualifiedName, free_text_name: freeTextName,
  });

/** Send the signed-in user's own journal entries to the investigation's Egeria Project (409 until promoted). */
export const publishInvestigationJournal = (slug) =>
  post(`/api/investigations/${encodeURIComponent(slug)}/journal/publish`);
/** F56: `choice` is the promote dialog's answers — { projectClassification, hypothesis, visibility }; omitted fields
 *  keep what is stored. A local (or private) investigation promotes only with a choice. */
export const promoteInvestigation = (slug, choice = null) =>
  post(`/api/investigations/${encodeURIComponent(slug)}/promote`, choice ? {
    project_classification: choice.projectClassification || '', hypothesis: choice.hypothesis || '',
    visibility: choice.visibility || '',
  } : undefined);
/** Delete an investigation, permanently in Resource Explorer. `egeria: false` deletes in Resource Explorer only (the
 *  Egeria Project, Collection and Notes stay); `egeria: true` ARCHIVES the Project in Egeria first (restorable). Owner
 *  or Portal admin only. */
export const deleteInvestigation = (slug, { egeria = false, confirmed = '' } = {}) =>
  del(`/api/investigations/${encodeURIComponent(slug)}?egeria=${egeria ? 'true' : 'false'}${
    confirmed ? `&confirmed=${encodeURIComponent(confirmed)}` : ''}`);
/** What the Delete confirm shows for a promoted investigation, from reads only: whether archiving is blocked, and
 *  every item anchored to the Project that Resource Explorer did not create. `token` goes back with the delete. */
export const previewInvestigationDelete = (slug) =>
  get(`/api/investigations/${encodeURIComponent(slug)}/delete-preview`);

export const reclassifyInvestigation = (slug, projectClassification, hypothesis = '', visibility = null) =>
  post(`/api/investigations/${encodeURIComponent(slug)}/reclassify`, {
    project_classification: projectClassification, hypothesis,
    // F56: null keeps the visibility; reclassifying never changes it by itself.
    ...(visibility ? { visibility } : {}),
  });

export const relinkInvestigationMembers = (slug) =>
  post(`/api/investigations/${encodeURIComponent(slug)}/relink-members`);

export const getInvestigationLinkStatus = (slug) =>
  get(`/api/investigations/${encodeURIComponent(slug)}/link-status`);

export const syncInvestigationEgeria = (slug) =>
  post(`/api/investigations/${encodeURIComponent(slug)}/sync-egeria`);

export const getInvestigationDispositions = (slug) =>
  get(`/api/investigations/${encodeURIComponent(slug)}/dispositions`);

export const setInvestigationDisposition = (slug, entityType, entitySlug, disposition = '', reason = '') =>
  // The reason goes in the body: an address is kept by proxies and logs. Answers {decision_id}: the decision just
  // recorded, which a reason can be added to (addDecisionReason).
  request(`/api/investigations/${encodeURIComponent(slug)}/dispositions/`
       + `${encodeURIComponent(entityType)}/${encodeURIComponent(entitySlug)}`
       + `?disposition=${encodeURIComponent(disposition)}`,
  { method: 'POST', headers: JSON_HEADERS, body: JSON.stringify({ reason }) },
  async (res) => ({ decision_id: res.headers?.get?.('X-RE-Decision') || '' }));

/** Add the reason to a choice already saved: on that decision, whatever is open or has been chosen since. Once, and
 *  only by the person who made it. */
export const addDecisionReason = (decisionId, reason) =>
  post(`/api/v1/decisions/${encodeURIComponent(decisionId)}/reason`, { reason });

export const getInvestigationNextSteps = (slug) =>
  get(`/api/investigations/${encodeURIComponent(slug)}/next-steps`);

/* ── Query ───────────────────────────────────────────────────────────── */

/**
 * `entityType` is REQUIRED (no default; omitting it throws), same convention as
 * `getQuestions`/`getAnswer` above — pass the `apiEntityType(state.resourceType)`-
 * translated value at every /next boundary crossing. Omitting it used to mean
 * every chat/Ask turn silently compiled evidence from the repo catalog
 * regardless of what resource was actually selected: a database or
 * filesystem question always got repo-shaped sections (`foss_scorecard`,
 * `chaoss_metrics`, ...) and reported its real answer as a gap.
 */
export const ask = (query, { resourceSlug, entityType, perspectives = [], sessionId, investigation, workListSlug } = {}) =>
  post('/api/query/', {
    query,
    project_slug: resourceSlug || null,   // the wire key is still the old name
    entity_type: requireKind('ask', entityType),
    perspectives: [...perspectives],
    session_id: sessionId || null,
    investigation: investigation || null,
    // The work list open on the page: the question is answered about the list (header/chat PR 2).
    work_list_slug: workListSlug || null,
  });

/**
 * Rate an answer.
 *
 * `vote` is THREE states, not a thumb: +1 helpful, 0 partially correct,
 * -1 not helpful. Recording a "partly" as either of the others is the kind
 * of quiet flattening that makes the feedback corpus useless.
 *
 * `queryHash` always comes from a prior server response — the client never
 * computes it — so that a vote on the same question text lands under one key
 * whether the answer came from retrieval or from measurements.
 */
/** Rate one chat answer. `turn` carries what makes the vote readable in Admin → Feedback: `session_id` +
 *  `exchange_id` (the server reads the question and answer from the stored exchange), else `question`/`answer`,
 *  plus `intent`, `resource_slug`, `entity_type` and a per-turn `idempotency_key`. The reply's `stored` says
 *  whether it was kept as a feedback item (`feedback_id`); a caller must not report a vote as recorded without it. */
export const sendFeedback = (queryHash, vote, compileId = null, turn = {}) =>
  post('/api/query/feedback', {
    query_hash: queryHash, vote, ...(compileId ? { compile_id: compileId } : {}), ...turn,
  });

/**
 * Join a chat vote to the gaps loop (item 8 — ITEM-8-FEEDBACK-IMPLEMENTED.md).
 *
 * `sendFeedback` above records the vote for MetricsCollector's own tracing —
 * a different consumer than the gaps collection, and not the mechanism
 * `record_disagreement` (gaps.py) reads. This is the SAME endpoint the
 * Questions-checklist "Was this right?" bar already posts to
 * (`/api/feedback/answer`, feedback.js:313) — a chat vote is the same kind of
 * claim about the same kind of answer, so it goes through the same door
 * rather than a parallel one. Only `disagree` raises a gap; `agree`/`partly`
 * still land in the feedback store (feedback.py's module note).
 *
 * Requires a resource in scope: the endpoint 404s on an unknown slug and a
 * chat turn asked with nothing selected has no slug to attribute a gap to —
 * that turn's vote still reaches `sendFeedback` above, it just cannot join
 * the per-resource gaps collection. Callers should skip this call rather
 * than let it throw when `slug` is empty.
 */
export const submitAnswerFeedback = ({ slug, question, verdict, comment = '', sessionId = '', page = '', entityType, feedbackId = '' }) =>
  post('/api/feedback/answer', { slug, question, verdict, comment, session_id: sessionId, page, entity_type: requireKind('submitAnswerFeedback', entityType), feedback_id: feedbackId });

/** What would answer this question, WITHOUT asking it: the sections that have a stored result and the
 *  analyses that would answer it and have none (`manifest.gaps`). The same compile the Ask path runs
 *  (`POST /api/context/compile`), so the preview and the answer cannot name different evidence --
 *  provided `budget` is left out: the server then uses the tier's budget, the one Ask compiles with. */
export const compileContext = ({ resourceSlug, question, entityType, perspectives = [], budget }) =>
  post('/api/context/compile', {
    resource_slug: resourceSlug, question, entity_type: requireKind('compileContext', entityType),
    perspectives: [...perspectives], ...(budget != null ? { budget } : {}),
  });

/** Remember "this name means that resource" (the answer to an alias suggestion). The server stores the
 *  alias normalised (lower case, spaces and hyphens to underscores), so read it back with `listAliases`. */
export const addAlias = (alias, slug, { move = false } = {}) => post('/api/aliases/', { alias, project_slug: slug, move });
export const listAliases = (slug) => get(`/api/aliases/${encodeURIComponent(slug)}`);

/** Foundation pre-filters for the repo search: {key: {label, org?, topic?}}. */
export const listFoundations = () => cached('discovery-foundations', () => get('/api/discovery/foundations'));

/**
 * SSE variant of `ask()` — POST /api/query/stream, yielding one event per
 * server line rather than one Promise for the whole answer.
 *
 * Async generator, not a callback pair: the caller drives it with `for await`
 * and can stop consuming (e.g. the resource selection changed underneath it)
 * without this module needing to know why. Events come back exactly as the
 * server names them — `{t:'chunk', v}` while text is arriving, one
 * `{t:'done', ...}` carrying intent/hash/chart/compiled/compile_id and
 * whichever structured payload (symbol_table, compare_symbols,
 * alias_suggestion) the done event carried.
 *
 * Falls back to nothing: a caller that cannot get a readable stream (an
 * old browser, a proxy that buffers SSE) should catch and retry with the
 * plain `ask()` above rather than this function pretending to stream.
 */
export async function* askStream(query, { resourceSlug, entityType, perspectives = [], sessionId, skipResourceCheck = false, investigation, workListSlug } = {}) {
  requireKind('askStream', entityType);
  const res = await fetch('/api/query/stream', {
    method: 'POST',
    headers: JSON_HEADERS,
    body: JSON.stringify({
      query,
      project_slug: resourceSlug || null,
      entity_type: entityType,
      perspectives: [...perspectives],
      session_id: sessionId || null,
      // The person already chose "keep this resource" for a question that named another one.
      skip_resource_check: Boolean(skipResourceCheck),
      // Which investigation the chat's journal tool writes to; it never changes how the question is answered.
      investigation: investigation || null,
      // The work list open on the page: the question is answered about the list (header/chat PR 2).
      work_list_slug: workListSlug || null,
    }),
  });
  if (!res.ok || !res.body) throw await apiErrorFrom(res, '/api/query/stream');
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buf = '';
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buf += decoder.decode(value, { stream: true });
    // SSE frames are separated by a blank line; a frame may arrive split
    // across chunks, so only a complete "...\n\n" is safe to parse.
    let sep;
    while ((sep = buf.indexOf('\n\n')) !== -1) {
      const frame = buf.slice(0, sep);
      buf = buf.slice(sep + 2);
      const line = frame.split('\n').find((l) => l.startsWith('data: '));
      if (!line) continue;
      yield JSON.parse(line.slice(6));
    }
  }
}

/* ── Charts ──────────────────────────────────────────────────────────── */

/** The chart kinds `/api/stats/{slug}/charts/{kind}` serves for a repo. */
/** What each chart measures, and on what scale.
 *
 * The range belongs in the TITLE. It is what stops the radar-chart problem
 * recurring: two charts of the same word on different scales become obviously
 * different rather than quietly so.
 */
export const CHART_MEASURE = {
  stars: ['stars', ''],
  commits: ['commits', ''],
  weekly_commits: ['commits per week', ''],
  languages: ['share of code', '0–100%'],
  file_types: ['files', ''],
  top_committers: ['commits', ''],
  health: ['health signals', '0–10, five axes'],
  survey_history: ['total files', ''],
};

export const REPO_CHARTS = [
  ['stars', 'Stars over time'],
  ['commits', 'Commits over time'],
  ['weekly_commits', 'Commits by week'],
  ['languages', 'Languages'],
  ['file_types', 'File types'],
  ['top_committers', 'Top committers'],
  ['health', 'Health'],
  ['survey_history', 'Survey history'],
];

/**
 * One Plotly figure.
 *
 * A 200 with an empty `data` array is a real and different answer from a
 * failure: it means the series exists and has nothing in it yet. Callers
 * must not render the two the same way.
 */
export const getChart = (slug, kind) =>
  get(`/api/stats/${encodeURIComponent(slug)}/charts/${encodeURIComponent(kind)}`);

/** A database's Understanding chart: schema_distribution | table_sizes |
 *  column_types | survey_history | table_growth. Each answers a figure plus
 *  `run`, `state` (measured | partial | not_measured), `reasons` and `scope`
 *  (UNDERSTANDING-DB-CHARTS-IMPLEMENTED.md). `params` is a plain object
 *  (e.g. {measure: 'size'}). */
export const getDbChart = (slug, kind, params = {}) => {
  const qs = new URLSearchParams(params).toString();
  return get(`/api/stats/databases/${encodeURIComponent(slug)}/${encodeURIComponent(kind)}${qs ? `?${qs}` : ''}`);
};

/** The two latest survey runs compared; `{}` with fewer than two runs. */
export const getDatabaseDiff = (slug) =>
  get(`/api/databases/${encodeURIComponent(slug)}/diff`);

/** The survey history, invalid rows included (each with `invalid_at` and
 *  `invalid_reason`), without the survey blobs. One fetch: the "show invalid"
 *  toggle filters this list, it does not ask again. */
export const getDatabaseSurveys = (slug) =>
  get(`/api/databases/${encodeURIComponent(slug)}/surveys?include_invalid=true&slim=true`);

/** The views of the latest valid survey: `{state, run, views, reason}`. */
export const getDatabaseViews = (slug) =>
  get(`/api/databases/${encodeURIComponent(slug)}/views`);

/** A repository's two latest local survey runs compared; `{}` with fewer than two. */
export const getRepoDiff = (slug) =>
  get(`/api/egeria/${encodeURIComponent(slug)}/diff`);

/** The data-class rules the server reads (Egeria's valid values, or its local
 *  fallback, each rule carrying its own `source`). Read-only. */
export const getDataClassRules = () => get('/api/egeria/rules/dataclasses');

/* Diagram renderer trial (2026-12-07). Pele (MIT, vendor/pele.min.js, pinned in
 * frontend-build/package.json) draws Mermaid source to SVG in the browser. A
 * browser opts in with `?diagrams=pele` on a /next URL and back out with
 * `?diagrams=kroki`; the choice is kept in its local storage. Without it nothing
 * changes and Pele is never loaded. A source Pele cannot draw goes to the Kroki
 * route as before, so opting in never loses a diagram. */
const DIAGRAM_RENDERER_KEY = 're-diagram-renderer';

/** `'pele'` when this browser has opted into the trial, otherwise `'kroki'`. */
export function diagramRenderer() {
  try {
    const asked = new URLSearchParams(globalThis.location?.search || '').get('diagrams');
    if (asked === 'pele' || asked === 'kroki') globalThis.localStorage?.setItem(DIAGRAM_RENDERER_KEY, asked);
    return globalThis.localStorage?.getItem(DIAGRAM_RENDERER_KEY) === 'pele' ? 'pele' : 'kroki';
  } catch {
    return 'kroki';
  }
}

let pelePromise = null;
function loadPele() {
  if (globalThis.pele?.render) return Promise.resolve(globalThis.pele);
  if (!pelePromise) {
    pelePromise = new Promise((resolve, reject) => {
      const script = document.createElement('script');
      script.src = '/static/vendor/pele.min.js';
      script.onload = () => (globalThis.pele?.render
        ? resolve(globalThis.pele) : reject(new Error('the Pele script loaded without a renderer')));
      script.onerror = () => reject(new Error('the Pele script did not load'));
      document.head.appendChild(script);
    }).catch((err) => { pelePromise = null; throw err; });
  }
  return pelePromise;
}

/** Mermaid source to SVG: through Pele in the browser when this browser has
 *  opted into the trial and Pele can draw it, otherwise through the shared
 *  diagram route. Resolves to the SVG text; rejects with the server's own
 *  sentence. */
export async function renderMermaidSvg(source) {
  if (diagramRenderer() === 'pele') {
    try {
      const svg = (await loadPele()).render(source)?.svg;
      if (svg) return svg;
    } catch (err) {
      console.info(`Pele could not draw this diagram; using the diagram service (${err.message})`);
    }
  }
  let res;
  try {
    res = await fetch('/api/diagrams/mermaid', {
      method: 'POST', headers: JSON_HEADERS, body: JSON.stringify({ source }),
    });
  } catch (err) {
    throw new Error(`the diagram service did not answer (${err.message})`);
  }
  if (!res.ok) {
    const detail = (await res.json().catch(() => null))?.detail || `HTTP ${res.status}`;
    throw new Error(detail);
  }
  return res.text();
}

/* ── Surveys and dashboards ──────────────────────────────────────────── */

/**
 * The Survey Definitions that can be run against one resource.
 *
 * `entity_type` is the ADAPTER's vocabulary, not the sidebar's: repositories
 * are `repo` here, and passing `project` returns a 404 naming the known types.
 *
 * PASS THE STAGE. The route's own contract says each intent's UI should send
 * its stage as the primary filter, and omitting it falls back to every
 * cataloged Question regardless of stage — which is a list of every survey,
 * rendered under a stage heading.
 *
 * The response carries `scoping`: `questions` when the stage really narrowed
 * it, `full-scan` when nothing resolved and this is everything. Callers must
 * render those differently — a full scan under a stage heading is the same
 * lie, one layer deeper.
 */
export const getSurveyCandidates = (slug, { entityType, phase = '' } = {}) =>
  get(`/api/survey-definitions/${encodeURIComponent(requireKind('getSurveyCandidates', entityType))}/${encodeURIComponent(slug)}/candidates${
    phase ? `?phase=${encodeURIComponent(phase)}` : ''}`);

/* ── Egeria-native surveys (BRIEF-NATIVE-EGERIA-SURVEY-LAUNCH.md) ─────────
 *
 * Rows come back with `run`: the state the SERVER derived from persisted proof.
 * `refreshNativeSurveys` is the poll target -- read-only against Egeria, and a
 * registry read only when nothing is in flight. */
/** The login of ONE run in its request's body: a saved login's id, or a user and password typed for it. */
const runLogin = (c) => {
  if (c && c.login_id) return { login_id: c.login_id };
  return c && c.user && c.password ? { db_user: c.user, db_pwd: c.password } : {};
};
const loginsPath = (slug) => `/api/databases/${encodeURIComponent(slug)}/logins`;
/** The saved logins this person may use on a database: {signed_in, cannot_save, logins: [...]}, `cannot_save` being why nobody can save one here, or ''. No password is in any answer. */
export const listLogins = (slug) => get(loginsPath(slug));
/** Test a login, then keep it for this person alone. The password goes in this body only. */
export const saveLogin = (slug, { name, user, password, purpose = '' }) => post(loginsPath(slug), { name, user, password, purpose });
export const shareLogin = (slug, id, shared) => put(`${loginsPath(slug)}/${encodeURIComponent(id)}/shared`, { shared });
export const removeLogin = (slug, id) => del(`${loginsPath(slug)}/${encodeURIComponent(id)}`);

const nativePath = (slug, entityType) =>
  `/api/native-surveys/${encodeURIComponent(entityType)}/${encodeURIComponent(slug)}`;
export const getNativeSurveys = (slug, { entityType } = {}) =>
  get(nativePath(slug, requireKind('getNativeSurveys', entityType)));
/** `credential` ({user, password}): a credential for THIS coordinated run only (DESIGN-COORDINATED-RUN-CREDENTIAL.md
 *  §2.1). It rides in the POST body of this one call (never the URL); the server holds it in memory for the run's
 *  process instance and never stores it. */
export const runNativeSurvey = (slug, processQualifiedName, { entityType, credential = null } = {}) => {
  const body = { process_qualified_name: processQualifiedName, ...runLogin(credential) };
  return post(`${nativePath(slug, requireKind('runNativeSurvey', entityType))}/run`, body);
};
export const refreshNativeSurveys = (slug, { entityType } = {}) =>
  post(`${nativePath(slug, requireKind('refreshNativeSurveys', entityType))}/refresh`);
/** Register this database's SERVER with Egeria (optional; a press, never automatic) and read the stored
 *  pointers back from Egeria (`check` -- read-only; a pointer is 'gone' only when Egeria says no such element). */
export const registerWithEgeria = (slug, { entityType, startAgain = false } = {}) =>
  post(`${nativePath(slug, requireKind('registerWithEgeria', entityType))}/register`, { start_again: !!startAgain });
export const checkNativeSurveyPointers = (slug, { entityType } = {}) =>
  post(`${nativePath(slug, requireKind('checkNativeSurveyPointers', entityType))}/check`);
/** Cancel one of this resource's waiting or running Egeria survey actions (an Egeria write, as the signed-in
 *  person). The answer's `cancelled` is true only when the read-back after the cancel says CANCELLED. */
export const cancelNativeAction = (slug, engineActionGuid, { entityType } = {}) =>
  post(`${nativePath(slug, requireKind('cancelNativeAction', entityType))}/egeria-actions/${encodeURIComponent(engineActionGuid)}/cancel`);
/** Cancel an Egeria-coordinated run of an RE Survey Definition that RE started (DESIGN-ENGINE-HOST-GOVERNANCE-ENGINE-API
 *  §2.4), as the signed-in person. `instanceGuid` is the process instance GUID the run row holds. */
export const cancelProcessRun = (slug, instanceGuid, { entityType } = {}) =>
  post(`${nativePath(slug, requireKind('cancelProcessRun', entityType))}/process-runs/${encodeURIComponent(instanceGuid)}/cancel`);
export const getNativeSurveyReport = (slug, reportGuid, { entityType } = {}) =>
  get(`${nativePath(slug, requireKind('getNativeSurveyReport', entityType))}/reports/${encodeURIComponent(reportGuid)}`);

/** The databases on this server that a completed server survey has no result for (it signs in to the server to read
 *  its list): {applies, compared_with: 'server'|'registered', not_read, missing: [registered names],
 *  reasons: {name: why, for those Egeria reported}, unregistered_missing: a number, never names,
 *  unexplained: how many Egeria did not report at all, read_at}. */
export const getDatabasesWithoutResult = (slug, reportGuid) =>
  get(`${nativePath(slug, 'database')}/reports/${encodeURIComponent(reportGuid)}/databases-without-result`);

/** Every authored Survey Definition, catalog-wide -- step_count/fetch_steps
 *  live here, not on a candidates row: the candidates route asks "which
 *  suit THIS resource" (Egeria-backed, per repo); this asks "what surveys
 *  exist" (local, cacheable). Joined onto candidate rows by qualified_name
 *  (stage-page round, point 2). */
export const listSurveyDefinitions = () => cached('survey-definitions', () => get('/api/survey-definitions/definitions'));

/** Launch one Survey Definition. `ref` is its qualified_name or guid.
 *
 *  `credential` ({user, password}) is a credential for THIS run only (parity
 *  G2, PI-016): it rides in the POST body (never the URL), is not stored by
 *  the caller beyond browser memory, and the server does not queue or write
 *  it down. `forceCustom` true means "do not try Egeria first" (PI-018). */
export const runSurveyDefinition = (slug, ref, { entityType, credential = null, forceCustom = false } = {}) => {
  const body = { survey_definition_ref: ref, ...runLogin(credential) };
  if (forceCustom) body.force_custom = true;
  // TR-1: one key per press. A network retry of THIS press gets the same run back; a second press while it is in
  // flight gets the server's 409 sentence ("… is already running on …. Wait for it, or cancel it first.").
  const key = (globalThis.crypto && typeof globalThis.crypto.randomUUID === 'function')
    ? globalThis.crypto.randomUUID() : `${Date.now()}-${Math.random().toString(16).slice(2)}`;
  return request(`/api/survey-definitions/${encodeURIComponent(requireKind('runSurveyDefinition', entityType))}/${encodeURIComponent(slug)}/run`, {
    method: 'POST',
    headers: { ...JSON_HEADERS, 'Idempotency-Key': key },
    body: JSON.stringify(body),
  });
};

/* ── Register one database, change a stored credential (parity G2) ─────────
 * The password goes in the body of these calls and nowhere else: no response
 * carries it, so nothing here can hand one back. */

/** "Test connection" of test-then-register: {status: 'ok'|'error', sentence}. Stores nothing. */
export const testDatabaseConnection = (payload) => post('/api/databases/_test-connection', payload);

/** The existing register route. */
export const registerDatabase = (payload) => post('/api/databases/register', payload);

/** Who registered a database and when, read back from its registration row. */
export const getDatabaseRegistration = (slug) =>
  get(`/api/databases/${encodeURIComponent(slug)}/registration`);

/** Change the stored credential. The server connect-tests BEFORE saving, so a
 *  refusal is an ApiError(400) whose message is the sentence to show. */
export const changeDatabaseCredentials = (slug, { user, password }) =>
  patch(`/api/databases/${encodeURIComponent(slug)}/credentials`, { db_user: user, db_password: password });

/** Table preview (REPLY-DESIGNER-TABLE-PREVIEW-2026-10-19). The person's OWN credential, held by the server for the
 *  session only; the password travels in a request body and nowhere else. */
export const getPreviewCredential = (slug) =>
  get(`/api/databases/${encodeURIComponent(slug)}/preview/credential`);
export const holdPreviewCredential = (slug, { user, password }) =>
  put(`/api/databases/${encodeURIComponent(slug)}/preview/credential`, { user, password });
export const forgetPreviewCredential = (slug) =>
  del(`/api/databases/${encodeURIComponent(slug)}/preview/credential`);
/** One preview (or, with `reveal`, a reveal of those columns). The rows are shown and never stored. */
export const previewTable = (slug, { schema, table, limit = 20, reveal = [] }) =>
  post(`/api/databases/${encodeURIComponent(slug)}/preview`, { schema, table, limit, reveal });

/** Change ONLY the Egeria-visible host of a database / a server. A server's reply lists the databases
 *  that still carry the old value (`carriable`); pass `carryFrom` (that old value) to carry the new one to
 *  them. A database with any other value is never touched. */
export const changeDatabaseEgeriaHost = (slug, egeriaHost) =>
  patch(`/api/databases/${encodeURIComponent(slug)}/egeria-host`, { egeria_host: egeriaHost });
export const changeServerEgeriaHost = (slug, egeriaHost, carryFrom) =>
  patch(`/api/db-servers/${encodeURIComponent(slug)}/egeria-host`,
    carryFrom === undefined ? { egeria_host: egeriaHost }
      : { egeria_host: egeriaHost, carry_databases_from: carryFrom });

/** The registry / .omsecrets drift check (collection presence, never a value). */
export const getCredentialDrift = (slug) =>
  get(`/api/databases/${encodeURIComponent(slug)}/credential-drift`);

/**
 * The dashboards registered for a resource, optionally scoped to a stage.
 *
 * `includeEmpty` keeps dashboards that have no stored results. The route
 * drops them by default, which renders "registered, never run" as "no such
 * dashboard" — an absence reported as a non-existence, which is the one thing
 * this UI is most careful not to do.
 */
/** repo -> /api/projects/, database -> /api/databases/, filesystem ->
 *  /api/filesystems/ — all three now expose the identically-shaped
 *  `/{slug}/survey-results` route (see `workflows.analysis.
 *  build_survey_results`'s docstring for what a database/filesystem
 *  dashboard actually contains, vs. repo's curated groupings). */
function _surveyResultsPath(entityType, slug) {
  const enc = encodeURIComponent(slug);
  if (entityType === 'database') return `/api/databases/${enc}/survey-results`;
  if (entityType === 'filesystem') return `/api/filesystems/${enc}/survey-results`;
  return `/api/projects/${enc}/survey-results`;
}

/** `entityType` is REQUIRED (no default; omitting it throws) — pass
 *  `apiEntityType(state.resourceType)`-translated value at every /next
 *  boundary crossing, same as `getQuestions` above.
 *
 *  `boardId` (BRIEF-BY-ANALYSIS-PANEL-USABILITY.md's "Progressive render"):
 *  scope the read to exactly one board, so the By-analysis pane can fetch
 *  boards one at a time and fill cards as each lands instead of waiting on
 *  the full sweep — the same call this always was, one board at a time. */
export const getSurveyDashboards = (slug, stage = '', { includeEmpty = false, entityType, boardId = '' } = {}) => {
  requireKind('getSurveyDashboards', entityType);
  const qs = new URLSearchParams();
  if (stage) qs.set('stage', stage);
  if (includeEmpty) qs.set('include_empty', 'true');
  if (boardId) qs.set('board_id', boardId);
  const q = qs.toString();
  return get(`${_surveyResultsPath(entityType, slug)}${q ? `?${q}` : ''}`);
};

/** The By-analysis contents board's cheap half: [{id, title, description,
 *  analysis_ids, stages}], catalog metadata only — no results/headline
 *  reader is called. Fetched first, before any board's own
 *  `getSurveyDashboards(..., { boardId })` read, so the contents board can
 *  paint immediately. See `workflows.analysis.list_survey_result_boards`'s
 *  docstring. */
export const listSurveyResultBoards = (slug, stage = '', { entityType } = {}) => {
  requireKind('listSurveyResultBoards', entityType);
  const qs = new URLSearchParams();
  if (stage) qs.set('stage', stage);
  const q = qs.toString();
  return get(`${_surveyResultsPath(entityType, slug)}/boards${q ? `?${q}` : ''}`);
};

/** The Analytic Library's curation_coverage for one resource (read-only; never an error for "not installed"). */
export const getCurationCoverage = (entityType, slug) =>
  get(`/api/analytics/curation-coverage/${encodeURIComponent(entityType)}/${encodeURIComponent(slug)}`);

/** One-line headline per analysis that has results — the summary tiles. */
export const getSurveySummary = (slug, stage = '') =>
  get(`/api/projects/${encodeURIComponent(slug)}/survey-results/summary${
    stage ? `?phase=${encodeURIComponent(stage)}` : ''}`);

/**
 * One analysis's recorded series for a resource.
 *
 * THE HISTORY WAS ALWAYS THERE. Results are keyed by `surveyed_at` and the
 * reader returns the rows at MAX(surveyed_at) — earlier rows are retained,
 * which the `'probe'` incident proved by hiding real runs underneath one.
 * Every measurement therefore already has a series; nothing displayed it.
 */
/** FOUND, NOT FIXED (Tier 1 audit, 2026-09-23): `/api/projects/{slug}/analyses/
 *  {analysis_id}/trend` has no database/filesystem equivalent today —
 *  confirmed by grepping `databases.py`/`filesystems.py` for `/trend`, no
 *  match. `entityType` is accepted here so callers are ready the moment a
 *  generic route exists, but it is NOT sent — there is nowhere to send it —
 *  and this still always hits the repo-only path. Needs its own scoping
 *  pass: a per-type results-history reader, not just a routing fix. */
export const getAnalysisTrend = (slug, analysisId, metric = '', entityType) => {
  const qs = new URLSearchParams({ entity_type: requireKind('getAnalysisTrend', entityType) });
  if (metric) qs.set('metric', metric);
  return get(`/api/projects/${encodeURIComponent(slug)}/analyses/${encodeURIComponent(analysisId)}/trend?${qs}`);
};

/**
 * The fact behind a number (stage-page round, point 10): not the members a
 * count counted, but the measurements an analysis recorded — `965 source
 * files` alongside `175,716 lines_of_code`, each with a name, a value, and
 * where a value opens (a members list, or nothing to open). One call fills
 * both the in-pane table and the "the numbers behind this N" link's count.
 */
// `entityType` is REQUIRED (no default; omitting it throws) — pass
// `apiEntityType(state.resourceType)`-translated value at every /next
// boundary crossing, same as `getAnswer`/`ask`/`askStream` above. Omitting
// it used to mean this always 404'd for a database/filesystem slug (the
// backend always did a repo-only lookup regardless of what was asked for);
// see `build_measurements()`'s own docstring in stage_page.py.
// `level` (Slice 21a): the ASKING question's own primary level (see
// app.js's `primaryQuestionLevel` — mirrors `FactLayer._primary_level`'s
// "resource wins when declared" rule). Defaults to 'resource', the
// pre-existing behaviour for every caller that doesn't pass one. A
// container-level question whose analysis has a container-level reader
// gets a per-container breakdown instead of the flat resource scalars —
// found live, owner's question 2026-09-26: "Which schemas carry the
// data...?"'s "numbers behind this" showed the same flat table/column/row
// counts "How big is this database" does, un-broken-down by schema.
export const getMeasurements = (slug, analysisId, entityType, level = 'resource') =>
  get(`/api/projects/${encodeURIComponent(slug)}/analyses/${
    encodeURIComponent(analysisId)}/measurements?entity_type=${encodeURIComponent(requireKind('getMeasurements', entityType))}&level=${encodeURIComponent(level)}`);

/** Every analysis this repo could run — the row plus what feeds its popover
 *  (stage, declared run time, availability, perspectives, ruleset link, the
 *  full description) in one call, so a description popover needs no second
 *  fetch (stage-page round, points 1-3).
 *
 *  `entityType` is REQUIRED (no default), same reasoning and same fix date as
 *  `getMeasurements` above. Was this Tier 1 pass's own "found, not fixed"
 *  item — superseded here by `re/measurements-feedback-fix` (PR #237, merged
 *  ahead of this branch), which built the real `entity_type` dispatch into
 *  `build_analyses_index()` itself rather than routing per entity type. */
export const getAnalysesIndex = (slug, stage = '', entityType) =>
  get(`/api/projects/${encodeURIComponent(slug)}/analyses-index?entity_type=${encodeURIComponent(requireKind('getAnalysesIndex', entityType))}${
    stage ? `&stage=${encodeURIComponent(stage)}` : ''}`);

/** Latest structured results for one analysis -- a raw dict whose shape
 *  differs per analysis_id (REPO_ANALYSIS_RESULTS_MAP's own reader
 *  functions). Used directly by the sub-resource survey panel to read its
 *  own findings list on demand, rather than waiting on the by-analysis
 *  dashboard grouping this same data also feeds. */
export const getAnalysisResults = (slug, analysisId) =>
  get(`/api/projects/${encodeURIComponent(slug)}/analyses/${encodeURIComponent(analysisId)}/results`);

/* ── Sub-resources -- the repo scope-narrowing funnel's Select/Catalog/Narrow
 * stages (docs/repo-scope-narrowing-funnel.md D2-D6). Repo-only: the
 * underlying table is generic across resource types, but SubResourceSurveyor
 * only exists for repos (RULING-SUBRESOURCES-PLACEMENT.md §1.2) -- these
 * routes 404 the repo slug they're given, never a resource-type check, so
 * nothing here needs an entityType param the way survey-definitions does. */

/** What's currently tracked locally for this repo -- backs the "already
 *  catalogued" state so re-opening the panel later shows prior selections
 *  (repeatable, not a one-time gate). */
export const listSubResources = (slug) =>
  get(`/api/projects/${encodeURIComponent(slug)}/sub-resources`);

/** The selection record for what this repository publishes (brief 2a): one row per candidate (and per
 *  container folder) with its current choice, who and when, what is published, and the manifest (counts
 *  from the record). Both panes draw from this one answer. */
export const getScopeEvents = (slug) => get(`/api/projects/${encodeURIComponent(slug)}/scope-events`);

/** Append choices to the record, one event per row ({locator, kind, choice, action, source, proposal_rule}),
 *  and get back the re-read view. A choice is not a publish: nothing here reaches Egeria. */
export const postScopeEvents = (slug, events) =>
  post(`/api/projects/${encodeURIComponent(slug)}/scope-events`, { events });

/** Publish exactly the items the record says are chosen (plus the container folders a file needs), once each.
 *  The request names nothing: the server reads the record. (The old publish_to_egeria=false sandbox flag is
 *  retired; a choice without a publish is the record itself.) */
export const catalogSubResources = (slug) =>
  post(`/api/projects/${encodeURIComponent(slug)}/sub-resources/catalog`, {});

/** Reversible -- removes only RE's local tracking record, never anything
 *  already published to Egeria. `locator` is a query param so the repo's
 *  own root locator ("") is representable. */
export const uncatalogSubResource = (slug, locator) =>
  del(`/api/projects/${encodeURIComponent(slug)}/sub-resources?locator=${encodeURIComponent(locator)}`);

/** Run one analysis's step(s) scoped to a single cataloged sub-resource
 *  (the Narrow stage, D5/D6) rather than the whole repo. Only reachable for
 *  analyses whose target_shape is compatible with the sub-resource's kind
 *  -- the server re-checks this; `isShapeCompatible` below is the client's
 *  own mirror of the same rule, used to decide what to offer in the first
 *  place. */
export const runScopedAnalysis = (slug, analysisId, locator) =>
  post(`/api/projects/${encodeURIComponent(slug)}/sub-resources/analyses/${
    encodeURIComponent(analysisId)}/run`, { locator });

/** Latest structured results for one analysis, scoped to a single cataloged
 *  sub-resource. Empty dict for any analysis_id that never persists scoped
 *  metrics -- that is an absence, not an error. */
export const getScopedAnalysisResults = (slug, analysisId, locator) =>
  get(`/api/projects/${encodeURIComponent(slug)}/sub-resources/analyses/${
    encodeURIComponent(analysisId)}/results?locator=${encodeURIComponent(locator)}`);

/** Mirrors analysis_catalog_reader.is_shape_compatible() -- kept in sync by
 *  hand since this is a small, stable 4-value enum, not worth a round-trip
 *  (same approach classic's index.html took for the same check). */
export function isShapeCompatible(targetShape, kind) {
  if (targetShape === 'corpus') return true;
  if (targetShape === 'single_container') return kind === 'folder' || kind === 'schema';
  if (targetShape === 'single_leaf') return kind === 'file' || kind === 'table' || kind === 'column';
  return false; // whole_resource_only, or unrecognized
}

/** Recent activity for one resource — the runs, with their per-step detail. */
/* ── Members: the things a count counted ─────────────────────────────────
 *
 * The measurement popup opens a number's history; this opens its members.
 * `scope` is "public" or "all" — purpose decides the default (Maintain wants
 * all) — and the response says whether the scope was honoured, since only
 * symbols carry a public/internal marker today.
 */
/** FOUND, NOT FIXED (Tier 1 audit, 2026-09-23): `/api/projects/{slug}/members/
 *  {analysis_id}` (and its `/children`/`/promote` siblings below) have no
 *  database/filesystem equivalent — confirmed by grepping `databases.py`/
 *  `filesystems.py`, no match. `entityType` is accepted on all three so
 *  callers are ready once one exists, but none of the three send it — there
 *  is nowhere to send it — and all three still always hit the repo-only
 *  path. `members.py`'s member model may or may not generalize cleanly to a
 *  database's rows/tables or a filesystem's files; that question is exactly
 *  why this needs its own scoping pass rather than being built here. */
export const getMembers = (slug, analysisId, { metric = '', scope = 'public', limit = 200 } = {}, entityType) => {
  const qs = new URLSearchParams({ scope, limit: String(limit), entity_type: requireKind('getMembers', entityType) });
  if (metric) qs.set('metric', metric);
  return get(`/api/projects/${encodeURIComponent(slug)}/members/${encodeURIComponent(analysisId)}?${qs}`);
};

/** Promote a member-list selection. Three acts, one provenance line
 *  composed on the server: scope (put the repo in `investigation`'s scope),
 *  rfa (someone must), journal (worth knowing). `members` is a snapshot of names, never
 *  a query. 401 when anonymous. See `getMembers`'s found-not-fixed note
 *  above — same gap, same reason. */
export const promoteMembers = (slug, analysisId, { action, metric = '', members = [], total = 0, facet = '', runAt = '', name = '', suggestTo = [], investigation = '' }, entityType) =>
  post(`/api/projects/${encodeURIComponent(slug)}/members/${encodeURIComponent(analysisId)}/promote?entity_type=${encodeURIComponent(requireKind('promoteMembers', entityType))}`,
    { action, metric, members, total, facet, run_at: runAt, name, suggest_to: suggestTo, investigation });

export const getMemberChildren = (slug, analysisId, key, { scope = 'public', limit = 200 } = {}, entityType) =>
  get(`/api/projects/${encodeURIComponent(slug)}/members/${encodeURIComponent(analysisId)}/children?${
    new URLSearchParams({ key, scope, limit: String(limit), entity_type: requireKind('getMemberChildren', entityType) })}`);

export const getResourceRuns = (slug, limit = 40, entityType) =>
  get(`/api/activity/?entity_slug=${encodeURIComponent(slug)}${
    entityType ? `&entity_type=${encodeURIComponent(entityType)}` : ''}&limit=${limit}`);

/** One run's declared-vs-received reconciliation: what each step promised vs what the report actually got. */
export const getDeclaredVsReceived = (entryId) =>
  get(`/api/activity/${encodeURIComponent(entryId)}/declared-vs-received`);

/* ── Work lists and batch runs ───────────────────────────────────────── */

export const listWorkLists = (investigation = '') =>
  get(`/api/work-lists/${investigation ? `?investigation=${encodeURIComponent(investigation)}` : ''}`);

/** Hide or unhide a work list for the signed-in person only (W38): a view preference, nothing else changes. */
export const setWorkListHidden = (slug, hidden) =>
  put(`/api/work-lists/${encodeURIComponent(slug)}/hidden`, { hidden: !!hidden });

/** Delete a work list (its creator or an admin; the server's 403 says who may). An Egeria Collection it published stays. */
export const deleteWorkList = (slug) => del(`/api/work-lists/${encodeURIComponent(slug)}`);

export const getWorkList = (slug) => get(`/api/work-lists/${encodeURIComponent(slug)}`);

export const createWorkList = (displayName, entitySlugs, { investigation = '', rationale = '', description = '', entityType } = {}) =>
  post('/api/work-lists/', {
    display_name: displayName, entity_slugs: [...entitySlugs],
    investigation, rationale, description, entity_type: requireKind('createWorkList', entityType),
  });

/** Tag a saved list with its investigation ('' unlinks). 404 for an unknown investigation. */
export const linkWorkListInvestigation = (slug, investigation) =>
  put(`/api/work-lists/${encodeURIComponent(slug)}/investigation`, { investigation });

/** Put a list's members (or the ticked subset) in an investigation's scope. The server
 *  skips members already in scope and reports them: {added, already_in_scope, ...}. */
export const addWorkListToInvestigation = (slug, investigation, entitySlugs = null) =>
  post(`/api/work-lists/${encodeURIComponent(slug)}/add-to-investigation`,
       { investigation, ...(entitySlugs ? { entity_slugs: [...entitySlugs] } : {}) });

/** `filter` (optional): the filter the survivors were cut on, with its three buckets (winnow.js
 *  `storedFilter`). Given, the survivors must be exactly its kept bucket; the server says 422 otherwise. */
export const promoteWorkList = (slug, survivors, displayName = '', rationale = '', filter = null) =>
  post(`/api/work-lists/${encodeURIComponent(slug)}/promote`,
       { survivors: [...survivors], display_name: displayName, rationale, ...(filter ? { filter } : {}) });

/** Re-cut a filtered shortlist on fresher answers: same criteria, new buckets. `automatic` when the bench did it
 *  because an answer refreshed, false for the "re-apply now" press; recorded either way. Returns {joined,
 *  dropped, held, reapply, work_list}. */
export const reapplyShortlist = (slug, filter, { automatic = false } = {}) =>
  post(`/api/work-lists/${encodeURIComponent(slug)}/reapply`, { filter, automatic });

/** A list of more than one kind runs one batch per kind: `analyses` maps a kind to the analysis for its members;
 *  `members` ({entity_slug, entity_type}) narrows to the rows ticked, null for all. Returns {runs: [one per kind,
 *  with its set_id, or `refused` with its words], not_run: [a kind with no analysis chosen]}. */
export const enqueuePerKind = (slug, analyses, members = null) =>
  post(`/api/work-lists/${encodeURIComponent(slug)}/runs/per-kind`,
       { analyses, ...(members ? { members: [...members] } : {}) });

/** What the analyses behind the bench's columns can be filtered by, for one kind: declared measures and
 *  absence sentences. `{analyses: {id: {declared, measures, absence}}, unknown: [id]}`. */
export const getColumnTypes = (entityType, analysisIds = []) => {
  const qs = new URLSearchParams({ entity_type: requireKind('getColumnTypes', entityType) });
  if (analysisIds.length) qs.set('analysis_ids', [...analysisIds].join(','));
  return get(`/api/work-lists/column-types?${qs}`);
};

/**
 * Publish a work list to Egeria as a `WorkingSet` collection.
 *
 * NOT `WorkList` — that type does not exist in Egeria. `WorkingSet` is the
 * one whose definition is this feature ("a list of elements that are being
 * worked on"); `WorkItemList` is the neighbouring type and is for activities.
 *
 * Explicit: creating or editing a list publishes nothing.
 */
export const publishWorkList = (slug) =>
  post(`/api/work-lists/${encodeURIComponent(slug)}/publish`);

/**
 * Run one analysis across a SET of resources, concurrently.
 *
 * Returns a `set_id` to poll. One queue row per resource, so one failure is
 * one row — the rest still run.
 */
/** `entityType` only matters when `entitySlugs` is given with no
 *  `workListSlug` — the server derives entity_type from the work list's own
 *  column when one is named, since a work list is homogeneous by
 *  construction (`WorkListCreate.entity_type`); the caller must still pass it (no default). */
export const enqueueBatch = (analysisId, entitySlugs, workListSlug = '', entityType) =>
  post('/api/work-lists/runs/batch', {
    analysis_id: analysisId, entity_slugs: [...entitySlugs], work_list_slug: workListSlug,
    entity_type: requireKind('enqueueBatch', entityType),
  });

/** Quality slice Q3: the DatabaseQualitySurvey across a work list of databases. `body` = { work_list_slug } or
 *  { entity_slugs }. The price reads only what RE stored and queues nothing; the run queues one run per database
 *  that can run and returns every member's outcome with its words, plus a `set_id` for `getBatchProgress`. */
export const priceQualityBatch = (body) => post('/api/quality-batch/price', body);
export const runQualityBatch = (body) => post('/api/quality-batch/run', body);

/** Progress for one batch, derived from the run rows on every read. */
export const getBatchProgress = (setId) =>
  get(`/api/work-lists/runs/sets/${encodeURIComponent(setId)}`);

/**
 * Facts for SEVERAL resources, in one call.
 *
 * ALWAYS pass `analysisIds` when you know them. The cost is dominated by two
 * analyses with expensive results readers — measured on `egeria_git`,
 * `architecture_recovery` 47s and `architecture_diagram` 22s, against under a
 * second for the other 32 combined. Reading all 34 is 70s per resource;
 * reading the 5 that Scouting's questions use is 0.5s. Omitting the scope is
 * what made a four-member work list look hung.
 *
 * Returns `{subjects: {slug: [fact]}, unreadable: {slug: reason}}` — a
 * resource that could not be read is named there rather than coming back as
 * an empty fact list, which would be indistinguishable from one that has no
 * results.
 */
/**
 * The CHEAP projection: for each (resource, analysis), is there stored output
 * and when was it measured — without running the results readers.
 *
 * 0.83s for the four-resource Discovery matrix that costs 65s to read fully,
 * because it never builds the values a grid cell does not display.
 *
 * It cannot tell `measured` from `partial`; the response says so. Render the
 * difference as not-yet-read, never as a state nobody established.
 */
/** `entityType` is REQUIRED — a work-list comparison grid mixing
 *  resource types must call this once per entity type (the route builds one
 *  `FactLayer` for the whole batch), the same constraint `getMeasurements`'s
 *  fix already documented for the per-resource measurements route. */
export const getBulkStates = (slugs, analysisIds = [], entityType) => {
  const qs = new URLSearchParams({ slugs: [...slugs].join(','), states_only: 'true', entity_type: requireKind('getBulkStates', entityType) });
  if (analysisIds.length) qs.set('analysis_ids', [...analysisIds].join(','));
  return get(`/api/analyses/facts?${qs}`);
};

export const getBulkFacts = (slugs, analysisIds = [], entityType) => {
  const qs = new URLSearchParams({ slugs: [...slugs].join(','), entity_type: requireKind('getBulkFacts', entityType) });
  if (analysisIds.length) qs.set('analysis_ids', [...analysisIds].join(','));
  return get(`/api/analyses/facts?${qs}`);
};

/* ── Running an analysis ─────────────────────────────────────────────── */

/** repo -> /api/projects/, database -> /api/databases/ — the per-card "Run"
 *  action's per-analysis route, same dispatch shape as `_questionsPath`/
 *  `_surveyResultsPath` above.
 *
 *  FILESYSTEM (F44, 2026-11-01): `web/routes/filesystems.py`'s
 *  `POST /{slug}/analyses/{analysis_id}/run` (Files build step 6) runs one
 *  Analytic Library step over the walk's kept rows — the route the Folder
 *  Survey card's Derive press (`runFilesystemAnalysis`) already uses. Before
 *  F44 a filesystem fell through to the repo path and 404'd as "Project ...
 *  not found". An id that route does not run gets its own 400 naming why.
 *  It takes no `force`: FastAPI ignores the `?force=true` runAnalysis may
 *  append, and the Files route has no freshness skip to override. */
function _runAnalysisPath(entityType, slug, analysisId) {
  const enc = encodeURIComponent(slug);
  const aid = encodeURIComponent(analysisId);
  if (entityType === 'database') return `/api/databases/${enc}/analyses/${aid}/run`;
  if (entityType === 'filesystem') return `/api/filesystems/${enc}/analyses/${aid}/run`;
  return `/api/projects/${enc}/analyses/${aid}/run`;
}

/** `entityType` is REQUIRED (no default; omitting it throws) — pass
 *  `apiEntityType(state.resourceType)` at every /next boundary crossing,
 *  same convention as `getQuestions` above. Before this, EVERY caller
 *  (including a database/filesystem's own "Run"/"re-run" button on a
 *  Questions-checklist row) posted to the repo-only route regardless of the
 *  resource's real type. */
export const runAnalysis = (slug, analysisId, entityType, { force = false, pressedOn = '' } = {}) => {
  // `pressedOn` ("4 Analysis"): the stage the Run → was pressed on, for the run's Activity row (W55).
  const q = [force ? 'force=true' : '', pressedOn ? `pressed_on=${encodeURIComponent(pressedOn)}` : ''].filter(Boolean).join('&');
  return post(`${_runAnalysisPath(requireKind('runAnalysis', entityType), slug, analysisId)}${q ? `?${q}` : ''}`);
};

/** ONE database analysis with another login: a saved one (`{login_id}`, an ordinary queued run), or one typed for that run
 *  (`{user, password}`, brief section 8). A typed password goes in
 *  the body of this call and nowhere else; the server runs it in its own process (not queued, not
 *  stored, not retried) and no response carries the password back. Database only. */
export const runAnalysisWithCredential = (slug, analysisId, credential) =>
  post(_runAnalysisPath('database', slug, analysisId), runLogin(credential));

/* ── Prerequisite proposals (design §17.1, web/routes/prerequisites.py) ───
 *
 * `/plan` asks what `stepKey` needs before it can answer, WITHOUT running
 * anything — the exact question a UI has to ask before it can offer "answering
 * this needs X first — estimated 40s; run it?" rather than dispatching a run
 * that silently degrades to a skip. `stepKey` is the resolver's own vocabulary
 * (`re_analysis_steps`/`step_registry` keys), not always identical to an
 * `analysis_id` — a caller passing an `analysis_id` that happens not to be a
 * declared step key gets back `status: "satisfied"` (prerequisite_resolver.
 * resolve() returns SATISFIED for an unrecognised key), which is the correct,
 * conservative answer rather than a false proposal.
 *
 * The response is one of `PlanRequest`'s three shapes:
 *   {status: "satisfied"}                                   — run it, nothing to ask
 *   {status: "auto_run", auto_run: [steps...]}               — within budget;
 *     the ordinary run endpoint will run these first on its own, unasked
 *   {status: "proposal", proposal: {...Proposal.as_dict()}}  — crosses tier;
 *     needs the user's yes before anything runs (`runPrerequisites` below)
 *   {status: "unsatisfiable", reason}                        — nothing produces
 *     what is missing; there is no accept button for this one
 */
export const planPrerequisites = (entityType, slug, stepKey) =>
  post('/api/prerequisites/plan', { entity_type: entityType, slug, step_key: stepKey });

/** The user's yes on a `proposal` plan. Runs exactly the steps the plan
 *  named, in the order it named them (`PlanRequest`'s docstring: a proposal
 *  recomputed at accept time could differ from what was shown, so the
 *  client sends back what it displayed rather than a bare "go"). `demandedBy`
 *  is the step that asked for them, recorded on the producers' own
 *  `step_runs` rows so the accepted chain's cost is attributable.
 *
 *  `capabilityConsented` is the second axis's version of the same contract
 *  (REPLY-DATABASE-CREDENTIAL-CAPABILITY-VISIBILITY.md §7.1's "run partially
 *  and say so"): the user was shown a credential shortfall and accepted it.
 *  Sent explicitly rather than inferred server-side, for exactly the reason
 *  `steps` is — the server runs what the user was shown. Without it the
 *  re-resolve inside the executor raises the same shortfall again and skips
 *  the step the user just approved. */
export const runPrerequisites = (entityType, slug, steps, demandedBy = '',
                                 capabilityConsented = false) =>
  post('/api/prerequisites/run', { entity_type: entityType, slug, steps,
                                   demanded_by: demandedBy,
                                   capability_consented: capabilityConsented });

/** §7.1's third choice at the gate: raise an RFA naming the step a credential
 *  shortfall blocked. Distinct from the standing RFA the `credential_
 *  capability` probe raises on its own — that one says the grants are narrow,
 *  this one says which analysis somebody could not run because of it. The
 *  server re-resolves rather than trusting anything sent here, so a stale
 *  client-side fraction cannot reach a database owner. */
export const raiseCapabilityRfa = (entityType, slug, stepKey) =>
  post('/api/prerequisites/capability-rfa',
       { entity_type: entityType, slug, step_key: stepKey });

export const getActivityEntry = (entryId) =>
  get(`/api/activity/${encodeURIComponent(entryId)}`);

/** `filters` is the advanced filter, sent to the server so it applies before the page limit:
 *  {entityType, intent, operation, status, since}. Empty values are left off the query. */
export const listActivity = (limit = 50, filters = {}) => {
  const qs = new URLSearchParams({ limit: String(limit) });
  const map = { entityType: 'entity_type', entitySlug: 'entity_slug', intent: 'intent', operation: 'operation', status: 'status',
    statusNot: 'status_not', since: 'since' };
  for (const [k, q] of Object.entries(map)) if (filters[k]) qs.set(q, filters[k]);
  return get(`/api/activity/?${qs}`);
};
export const listRfas = () => get('/api/activity/rfas');

/** Record a response action (defer | reassign | complete | reopen — "reopen"
 *  is just `status: 'open'` again, the same endpoint) against one RFA.
 *  `web/routes/activity.py:update_rfa_action` — recorded locally first (see
 *  next/rfa.js's own note on why), with a best-effort Egeria ToDo sync
 *  attempted server-side, non-blocking of this call's result. */
export const updateRfaAction = (rfaId, { status, assignee = '', deferUntil = '', resolutionNote = '' } = {}) =>
  patch(`/api/activity/rfas/${encodeURIComponent(rfaId)}`,
        { status, assignee, defer_until: deferUntil, resolution_note: resolutionNote });

/** Dismiss one RFA as not_applicable | wont_do. Recorded against the finding's content, so the same finding
 *  from a later survey stays dismissed; nothing is deleted and nothing is written to Egeria. */
export const dismissRfa = (rfaId, { reason, note = '' } = {}) =>
  post(`/api/activity/rfas/${encodeURIComponent(rfaId)}/dismiss`, { reason, note });

/** Restore a dismissed RFA (the dismissal row is kept as history, marked cleared). */
export const restoreRfaDismissal = (dismissalId) =>
  post(`/api/activity/rfas/dismissals/${encodeURIComponent(dismissalId)}/clear`, {});

/** A free-text note on one RFA, independent of its status. Saved locally first; when the RFA already has an
 *  Egeria ToDo the server also creates an ActivityEntry note on it (best-effort, `rfa_egeria_sync.sync_rfa_note`). */
export const saveRfaNote = (rfaId, notes) =>
  patch(`/api/activity/rfas/${encodeURIComponent(rfaId)}/notes`, { notes });

/** A run started from this page is followed by its own press, which redraws what it changed. Keyed by activity id: the
 *  address (stage and tab) it was followed from. */
const followed = new Map();
const here = () => globalThis.location?.search || '';
export function noteFollowed(id) { if (id) followed.set(String(id), here()); }
/** Is this run's own press still on screen to redraw it? False once the person has moved to another stage or tab. */
export const followedHere = (id) => followed.has(String(id)) && followed.get(String(id)) === here();

/**
 * Poll one activity entry until it stops running.
 *
 * Resolves with the finished entry. Rejects on timeout — which is NOT the
 * same as failure, and a caller must render it as "we stopped watching",
 * never as "it failed". A pending marker that cannot distinguish a stalled
 * run from a slow one is worse than no marker at all.
 *
 * @param {object} opts
 * @param {number} opts.intervalMs   gap between polls
 * @param {number} opts.timeoutMs    give up after this long
 * @param {(entry: object) => void} opts.onTick  called with each poll result
 */
export async function pollActivity(entryId, {
  intervalMs = 2000,
  slowMs = 10000,
  fastForMs = 60_000,
  timeoutMs = 30 * 60_000,
  onTick = () => {},
} = {}) {
  noteFollowed(entryId);
  const deadline = Date.now() + timeoutMs;
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const started = Date.now();
  let entry = null;
  for (;;) {
    // A failed read is not a status: keep the last answer and ask again, at the same pace.
    try {
      entry = await getActivityEntry(entryId);
      onTick(entry);
      const status = (entry?.status || '').toLowerCase();
      // Only these words mean "still going"; anything else is the end (ok, error, partial, ...).
      if (status && !['running', 'queued', 'pending', 'claimed', 'submitted'].includes(status)) {
        return entry;
      }
    } catch (err) {
      if (err?.status === 404) throw err;
    }
    if (Date.now() >= deadline) {
      const err = new Error(`Still running after ${Math.round(timeoutMs / 1000)}s`);
      err.name = 'PollTimeout';
      err.entry = entry;
      throw err;
    }
    await sleep(Date.now() - started < fastForMs ? intervalMs : slowMs);
  }
}

/**
 * The failure a finished activity entry PERSISTED, or null when it did not
 * fail. pollActivity resolves with the entry whatever its terminal status, so
 * a caller that ignores the return value discards a failed run (the parity
 * inventory's D-43). Derived from the row's own `status`, never from which
 * branch the caller took.
 *
 * The reason is `detail.error` (what the analysis workflows write on failure;
 * `detail` arrives as a JSON string), else the row's `summary`. When the
 * backend recorded neither, `reason` is '' and the caller must say so rather
 * than invent one.
 */
export function activityFailure(entry) {
  const status = (entry?.status || '').toLowerCase();
  if (status !== 'error' && status !== 'failed') return null;
  let detail = entry.detail;
  if (typeof detail === 'string') {
    try { detail = JSON.parse(detail); } catch { detail = null; }
  }
  const reason = String((detail && detail.error) || entry.summary || '').trim();
  return { status, reason };
}

/** The sentence a row shows for a failure: the real reason, or the plain fact
 *  that none was recorded. */
export const failureText = (f) => `Failed — ${f.reason || 'no reason recorded'}`;

/* ── Curate ─────────────────────────────────────────────────────────────── */

/** The review-and-commit plan: three columns, the manifest, the record. A
 *  local read on the server, so it renders when Egeria is down. */
export const getCuratePlan = (slug) => get(`/api/projects/${encodeURIComponent(slug)}/curate/plan`);

/** Catalogue →. Returns {curation, activity_id, run_id}; 401 anonymous,
 *  409 outside the population. */
export const curateCommit = (slug, selection) =>
  post(`/api/projects/${encodeURIComponent(slug)}/curate/commit`, selection);

/** The newest curation record, without the plan (which can take half a minute): {curation: record|null}.
 *  The running-commit line under the Curate tabs reads it so it survives a reload. */
/** A repository's one Publish as ONE queued server run (T71-6 S3b): {status: 'started'|'running', activity_id, run_id},
 *  or {status: 'not_queued', words} when this Resource Explorer cannot keep the session for a queued run (the page then
 *  runs the parts itself). `commit` is the Contents band's part: {confirm, resurvey_stale}, {skip: why} or null. */
export const publishRepoAll = (slug, { withoutProject = false, commit = null } = {}) =>
  post(`/api/egeria/${encodeURIComponent(slug)}/publish-all`, { without_project: !!withoutProject, commit });

export const getLatestCuration = (slug) =>
  get(`/api/projects/${encodeURIComponent(slug)}/curate/commits/latest`);

export const getCuration = (slug, id) =>
  get(`/api/projects/${encodeURIComponent(slug)}/curate/commits/${encodeURIComponent(id)}`);

/* ── Price ──────────────────────────────────────────────────────────────── */

/** What a run of this analysis costs -- RunCost: {seconds, steps_seconds,
 *  publish_seconds, basis: measured|declared|unknown, runs, split_runs, via,
 *  sentence}. Read for the run popover and the depth offer; the caller
 *  renders "not known" on any failure rather than withholding the action. */
export const getRunCost = (analysisId) =>
  get(`/api/analyses/${encodeURIComponent(analysisId)}/cost`);

/* ── Depth offer ────────────────────────────────────────────────────────── */

/** The analyses at the analysis and assessment tiers that have never run
 *  on this resource, each priced with the split, and a measured-only total
 *  that names what it excludes. {slug, measured_before, analyses[], total}. */
export const getDepthOffer = (slug) => get(`/api/projects/${encodeURIComponent(slug)}/depth-offer`);

/** Record what happened to the offer on the verdict it belongs to:
 *  outcome declined | accepted | chose, with the ids and run ids. */
export const postDepthOfferOutcome = (githubUrl, { outcome, analysisIds = [], runIds = [] }) =>
  post('/api/discovery/disposition/depth-offer', { github_url: githubUrl, outcome, analysis_ids: analysisIds, run_ids: runIds });

/** DepthOffer's sibling for layer 2 (owner's ruling, 2026-09-15): promoting
 *  accepted architecture-recovery verdicts into real Egeria components,
 *  instead of running never-run analyses. {slug, curation_id, layer1_done,
 *  already_decided, total_components, accepted, remaining_components, cost}. */
export const getCatalogueDepthOffer = (slug) => get(`/api/projects/${encodeURIComponent(slug)}/catalogue-depth-offer`);

/** Record the outcome on ONE catalogue record — once per record, same
 *  outcome vocabulary as DepthOffer's. */
export const postCatalogueDepthOfferOutcome = (slug, curationId, outcome) =>
  post(`/api/projects/${encodeURIComponent(slug)}/curate/commits/${encodeURIComponent(curationId)}/layer2-offer`,
       { outcome });
/* ── Records ────────────────────────────────────────────────────────────── */

/** Save a report: the act of writing a list down. `members` null = the
 *  whole list. The server re-reads the list and snapshots it. */
export const saveReport = (slug, analysisId, { question = '', metric = '', members = null, facet = '', name = '', scope = 'all', corrects = '' } = {}) =>
  post(`/api/projects/${encodeURIComponent(slug)}/members/${encodeURIComponent(analysisId)}/report`,
       { question, metric, members, facet, name, scope, corrects });

/** Both kinds, newest first, reports carrying out_of_date. `entityType`
 *  is REQUIRED — pass the `apiEntityType()`-translated value for a
 *  database/filesystem, routed to `list_entity_records`'s sibling endpoint
 *  (Backlog.md, "Disposition is NOT fixed here", 2026-09-22); the repo path
 *  is unchanged. `recordExportHref`/`getRecord` (a bare GET by record id)
 *  needed no sibling — that route never checked entity_type at all. */
export const listRecords = (slug, entityType) =>
  requireKind('listRecords', entityType) === 'repo'
    ? get(`/api/projects/${encodeURIComponent(slug)}/records`)
    : get(`/api/projects/entity/${encodeURIComponent(entityType)}/${encodeURIComponent(slug)}/records`);
export const recordExportHref = (slug, id, fmt) =>
  `/api/projects/${encodeURIComponent(slug)}/records/${encodeURIComponent(id)}?fmt=${fmt}`;

/** The three acts on a report: scope | rfa | journal (`work_list` is legacy
 *  and no longer offered). `scope` puts the resource in `investigation`'s
 *  scope. `rows` null = the whole report. The server acts on the stored
 *  snapshot. `entityType` as above. */
export const actOnRecord = (slug, id, { action, rows = null, name = '', suggestTo = [], journalId = '', investigation = '' } = {}, entityType) =>
  post(
    requireKind('actOnRecord', entityType) === 'repo'
      ? `/api/projects/${encodeURIComponent(slug)}/records/${encodeURIComponent(id)}/act`
      : `/api/projects/entity/${encodeURIComponent(entityType)}/${encodeURIComponent(slug)}/records/${encodeURIComponent(id)}/act`,
    { action, rows, name, suggest_to: suggestTo, journal_id: journalId, investigation },
  );

/* ── Component review ───────────────────────────────────────────────────── */

/** The branches under `prefix` ('' = root): counts, type mix, low-confidence
 *  count, declared ports, the resolved verdict. */
export const getComponentTree = (slug, prefix = '') =>
  get(`/api/projects/${encodeURIComponent(slug)}/components/tree?prefix=${encodeURIComponent(prefix)}`);
export const getComponentLeaves = (slug, branch) =>
  get(`/api/projects/${encodeURIComponent(slug)}/components/leaves?branch=${encodeURIComponent(branch)}`);
/** Every component, slim (path, name, type, readings) and capped, for the component search. The reply carries
 *  the server's own `total` and `truncated`, so a cut is said, never silent. */
export const getComponentFinder = (slug, limit = 5000) =>
  get(`/api/projects/${encodeURIComponent(slug)}/components/leaves?branch=&groups=false&limit=${limit}`);
/** A person moves a node between the blueprint and the runtime dependencies, with a reason
 *  (DESIGN-BLUEPRINT-NODE-ADMISSION.md). `to` is 'built_here' or 'referenced_only'. */
export const postNodeReclassify = (slug, scopeLocator, to, reason) =>
  post(`/api/projects/${encodeURIComponent(slug)}/components/reclassify`, { scope_locator: scopeLocator, to, reason });
/** One verdict row per scope. A decision only: nothing is written to Egeria until Publish. `onlyScopes` are
 *  the scopes whose verdict is for THAT component alone, not for the components under it. */
export const postBranchVerdicts = (slug, scopeLocators, verdict, note = '', onlyScopes = []) =>
  post(`/api/projects/${encodeURIComponent(slug)}/components/verdicts`,
       { scope_locators: scopeLocators, verdict, note, ...(onlyScopes.length ? { only_scopes: onlyScopes } : {}) });

/** What a Publish press for the architecture would write now (and what the last press did, per item). */
export const getArchitecturePublishPlan = (slug) =>
  get(`/api/projects/${encodeURIComponent(slug)}/architecture/publish-plan`);

/** Publish the architecture: the accepted components, then the accepted blueprints, are written to Egeria. */
export const postArchitecturePublish = (slug) =>
  post(`/api/projects/${encodeURIComponent(slug)}/architecture/publish`, {});

/** SPEC-CURATE-SELECTION-AND-BLUEPRINTS.md §2 — clustering.py's candidate
 *  blueprints, each carrying its own verdict/materialization state and its
 *  members'/children's, already resolved server-side. `perspectives` lists
 *  every reading present, since a cluster only exists within one (§3). */
export const getComponentBlueprints = (slug) =>
  get(`/api/projects/${encodeURIComponent(slug)}/components/blueprints`);

/** Accept/reject one cluster. A decision only: nothing is written to Egeria until Publish
 *  (postArchitecturePublish). The shape and identifier chosen here are kept on the verdict for that press. */
export const postBlueprintVerdict = (slug, perspective, clusterName, verdict, note = '', shape = '', identifier = '') =>
  post(`/api/curate/blueprint-verdicts/repo/${encodeURIComponent(slug)}`,
       { perspective, cluster_name: clusterName, verdict, note, ...(shape ? { shape } : {}),
         ...(identifier ? { identifier } : {}) });

/* ── Automate ────────────────────────────────────────────────────────────
 * The 8th intent (`web/routes/automate.py`, `web/routes/schedules.py`).
 * Local-first: subscriptions and schedules live in RE's own registry, not
 * as Egeria NotificationType elements yet — see notification_subscriptions'
 * table docstring in registry.py. */

/** Subscriptions, each carrying `has_schedule` — whether an enabled,
 *  recurring schedule exists for the same (entity, analysis_id). Detection
 *  only ever runs off a scheduled completion, so an active subscription
 *  with no schedule can never fire; callers must show that, not hide it. */
export const listSubscriptions = ({ entityType = '', entitySlug = '', analysisId = '', activeOnly = false } = {}) => {
  const params = new URLSearchParams();
  if (entityType) params.set('entity_type', entityType);
  if (entitySlug) params.set('entity_slug', entitySlug);
  if (analysisId) params.set('analysis_id', analysisId);
  if (activeOnly) params.set('active_only', 'true');
  const qs = params.toString();
  return get(`/api/automate/subscriptions${qs ? `?${qs}` : ''}`);
};

export const setSubscriptionActive = (id, active) =>
  post(`/api/automate/subscriptions/${encodeURIComponent(id)}/${active ? 'activate' : 'deactivate'}`);

/** Create one. `entityType` must be the real `apiEntityType(state.resourceType)`-
 *  translated value ('repo' | 'database' | 'filesystem') — the repo-only
 *  Questions-engine gate this used to sit behind (app.js's old "Repos only,
 *  in /next" branch) was lifted by the database/filesystem generalization,
 *  so a question row can now legitimately be open on any of the three. A
 *  caller that still hardcodes 'repo' here sends a database/filesystem
 *  slug to the server tagged as a repo, which 404s against the wrong
 *  registry lookup (`web/routes/automate.py`'s `create_subscription`) —
 *  found live 2026-09-28 as "Repo 'laz_local_adventureworks' not found"
 *  from a database resource's own notify dialog. */
export const createSubscription = (entityType, entitySlug, analysisId, label = '') =>
  post('/api/automate/subscriptions',
       { entity_type: entityType, entity_slug: entitySlug, analysis_id: analysisId, label });

/** Every scheduled analysis across every resource — what a subscription
 *  actually needs to fire. Global by design; there is no per-resource
 *  variant because the Automate pane's own filter checkbox does that
 *  client-side, same as the current UI's Schedules overview. */
export const listAllSchedules = () => get('/api/schedules/');

/** Schedules for exactly one resource — `GET /api/schedules/{entityType}/{slug}`,
 *  same route classic's Schedules editor and `saveSchedule` below both read
 *  back from after a save, so a caller can show what was actually stored
 *  (cadence, `next_run`) rather than assuming the POST body it sent. */
export const getSchedules = (entityType, entitySlug) =>
  get(`/api/schedules/${encodeURIComponent(entityType)}/${encodeURIComponent(entitySlug)}`);

export const deleteSchedule = (entityType, entitySlug, analysisId) =>
  request(`/api/schedules/${encodeURIComponent(entityType)}/${encodeURIComponent(entitySlug)}/${encodeURIComponent(analysisId)}`,
          { method: 'DELETE' });

/** Create/update a cadence for one (entity, analysis_id) — the same
 *  `POST /api/schedules/{entityType}/{slug}` route the per-card "⏱ Schedule"
 *  action posts to (classic's `saveSchedule()`, index.html) and chat's inline
 *  scheduling form reuses (`_chatSubmitSchedule()`) — one scheduling code
 *  path, not a new one for every place that offers to set a cadence. */
export const saveSchedule = (entityType, entitySlug, analysisId, schedule, enabled = true, targetKind = 'analysis',
  { onlyIfFaster = false } = {}) =>
  post(`/api/schedules/${encodeURIComponent(entityType)}/${encodeURIComponent(entitySlug)}`,
       { analysis_id: analysisId, schedule, enabled, target_kind: targetKind,
         ...(onlyIfFaster ? { only_if_faster: true } : {}) });

/** Runs THE SCHEDULE, through the same dispatch its timer uses — so what
 *  this does is exactly what the cadence would do, not a separate code
 *  path that could diverge from it. Does NOT advance `next_run`; the
 *  caller is expected to say so, the same distinction classic's
 *  `runScheduleNow` draws (index.html). */
export const runScheduleNow = (entityType, entitySlug, analysisId) =>
  post(`/api/schedules/${encodeURIComponent(entityType)}/${encodeURIComponent(entitySlug)}/${encodeURIComponent(analysisId)}/run`);

/* ── Admin (PLAN-FINISH-REPOS.md item 5) ────────────────────────────────────
 * Read-mostly system/catalog-configuration views, reachable from the header's
 * own ⚙ Admin button — see next/admin/*.js. Every route here already backs
 * classic's index.html Admin panes; nothing new was added on the server. */

/** The Annotation Types registry — every schema RE knows how to publish as
 *  an Egeria annotation, and its property/class bindings. */
export const listAnnotationTypes = () => get('/api/analyses/annotation-types');
export const getAnnotationType = (typeName) =>
  get(`/api/analyses/annotation-types/${encodeURIComponent(typeName)}`);

/** Register/edit/delete an annotation type (SPEC-ADMIN-THE-FOUR-GAPS.md §4 —
 *  the routes already existed; next/admin/annotation_types.js made zero
 *  write calls until this pass). `type` is immutable once registered —
 *  editing sends only the mutable fields, matching classic's own
 *  disabled-Type-Key-on-edit behaviour. */
export const registerAnnotationType = (body) => post('/api/analyses/annotation-types', body);
export const updateAnnotationType = (typeName, body) =>
  put(`/api/analyses/annotation-types/${encodeURIComponent(typeName)}`, body);
export const deleteAnnotationType = (typeName) =>
  del(`/api/analyses/annotation-types/${encodeURIComponent(typeName)}`);

/** Blast-radius number for a delete/rename confirmation — a LOWER BOUND on
 *  how many projects have a local record of publishing this type, never a
 *  full annotation count (see the route's own docstring in analyses.py).
 *  `exact` is always false; callers must not read `projects_published: 0`
 *  as "unused". */
export const getAnnotationTypeUsage = (typeName) =>
  get(`/api/analyses/annotation-types/${encodeURIComponent(typeName)}/usage`);

/** The full, unscoped Question catalog — every authored question with its
 *  funnel stage, perspectives and answering mechanism. Includes retired
 *  entries (flagged via `retired`, never hidden — see question_catalog.js). */
export const listQuestionCatalog = (resourceType) =>
  get(`/api/analyses/question-catalog?resource_type=${encodeURIComponent(requireKind('listQuestionCatalog', resourceType, 'resourceType'))}`);

/** Append-only writes (SPEC-ADMIN-THE-FOUR-GAPS.md §4, project owner
 *  decision 2026-09-20): add a new question, or retire an existing one.
 *  There is deliberately no "edit" call — question_catalog_writer.py
 *  refuses a reworded add (same question text, different fields) as a
 *  duplicate rather than upserting it. */
export const addQuestionCatalogEntry = (body) => post('/api/analyses/question-catalog/questions', body);
export const retireQuestionCatalogEntry = (question) =>
  post('/api/analyses/question-catalog/questions/retire', { question });

/** The in-process log ring buffer (`observability/logging_setup.py`) —
 *  bounded, in-memory, empty after a restart. The response carries buffer
 *  metadata (held/capacity/full/note) alongside the records precisely so a
 *  caller can tell "nothing logged", "buffer emptied by a restart" and "your
 *  filter excluded everything" apart — collapsing them to one empty state is
 *  the absence-as-answer failure this codebase keeps finding. */
export const listLogs = ({ limit = 300, level = '', logger = '' } = {}) => {
  const params = new URLSearchParams({ limit: String(limit) });
  if (level) params.set('level', level);
  if (logger) params.set('logger', logger);
  return get(`/api/logs/?${params}`);
};

/** Prefect flow-run status for locally-dispatched (`executes_at: prefect`)
 *  survey steps only — `executes_at: egeria` steps are coordinated by Egeria
 *  itself and are not reflected here. */
export const getPrefectStatus = () => get('/api/prefect/status');
export const listPrefectFlowRuns = (limit = 50) => get(`/api/prefect/flow-runs?limit=${limit}`);
export const cancelPrefectFlowRun = (flowRunId) =>
  post(`/api/prefect/flow-runs/${encodeURIComponent(flowRunId)}/cancel`);

/* ── Egeria Alignment (Resync) — resource_explorer/egeria_resync.py ────────
 * Scanning never writes; apply() runs only the step names it is given, in
 * the module's own dependency order regardless of the order sent. */

/** Four states on purpose (see admin/resync.js): enforced, settling, not
 *  enforced, and "could not tell" all read differently — a private-zone
 *  check that failed must never render the same as one that passed. */
export const getPrivateZone = () => get('/api/egeria/private-zone');

/** Read-only. `reachable: false` must never be presented as "no drift" — an
 *  unread catalog is not a catalog known to be fine. */
export const getResyncScan = () => get('/api/egeria/resync/scan');

/** The scheduled scan-and-clear loop's own status — last_run_at,
 *  consecutive_failures, etc. Cheap: reads in-process state, same contract
 *  as getBootstrapStatus(), never calls Egeria itself. Lets the "already
 *  scheduled" rows distinguish "ran and found nothing" from "hasn't run in
 *  days" — otherwise identical clean rows. */
export const getResyncStatus = () => get('/api/egeria/resync/scheduler-status');

/** Runs exactly the named repair steps — nothing runs unless asked for by
 *  name. `steps` is a plain array of `Finding.repair_step` values. */
// planHashes: step -> the plan hash its scan showed (`finding.plan_hash`); reattach_by_name refuses without it.
export const applyResyncSteps = (steps, planHashes = {}) =>
  post('/api/egeria/resync/apply', { steps, plan_hashes: planHashes });

/* ── Egeria on a resource (parity slice G1) ────────────────────────────────
 * The Publish section of Curate (next/stages/publish.js). The state and the
 * words come from proof rows on the server; the browser never decides one. */

export const egeriaReportsPath = (entityType, slug) => {
  requireKind('egeriaReportsPath', entityType);
  const s = encodeURIComponent(slug);
  return entityType === 'database' ? `/api/databases/${s}`
    : entityType === 'filesystem' ? `/api/filesystems/${s}`
    : `/api/egeria/${s}`;
};

/** RE's own records only: in Egeria or not, the asset GUID, the last report row, the project. */
export const getRepoPublishState = (slug) => get(`/api/egeria/${encodeURIComponent(slug)}/publish-state`);

/** Publish the survey report WHOLE. 428 (ApiError.status) means no project answer: the caller
 *  shows the two choices and presses again with `withoutProject: true`. No zones: never a per-press choice. */
export const publishRepoReport = (slug, { withoutProject = false } = {}) =>
  post(`/api/egeria/${encodeURIComponent(slug)}/publish-report`, { without_project: withoutProject });

/** Record the repository's Egeria project answer ("declined" = publish without one). RE's registry only. */
export const setRepoProjectContext = (slug, status) =>
  post(`/api/project-context/repo/${encodeURIComponent(slug)}`, { status });

/** Run the survey and NOTHING else (brief section 1): no publish, no Egeria write. `steps` names the
 *  steps to run (the stale ones); omitted runs them all. */
export const resurveyRepo = (slug, { steps = null } = {}) =>
  post(`/api/egeria/${encodeURIComponent(slug)}/resurvey`, steps ? { steps } : {});

/** The kept survey, assembled from the registry (no Egeria call): metrics, file types, data files, dependencies. */
export const getSurveyReport = (slug) => get(`/api/egeria/${encodeURIComponent(slug)}/survey-report`);

/** Repair a stale Egeria link: action is republish | resurvey | discard. Republish and resurvey WRITE a new
 *  SurveyReport to Egeria; discard writes nothing there. None archives or deletes in Egeria (the bulk
 *  delete routes are deliberately not wrapped here). */
export const resolveEgeriaLink = (entityType, slug, action) =>
  post(`/api/egeria/linkage/${encodeURIComponent(entityType)}/${encodeURIComponent(slug)}/resolve`, { action });

/** Forget RE's cached Egeria GUIDs and survey history for this resource. Egeria is not contacted. */
export const forgetEgeriaLinks = (slug) => post(`/api/egeria/${encodeURIComponent(slug)}/forget-links`);

/** SurveyReports that exist in Egeria right now for the resource's asset, whoever ran them. */
export const getEgeriaReports = (entityType, slug) => get(`${egeriaReportsPath(entityType, slug)}/egeria-surveys`);

/** The annotations under one live SurveyReport, by the report's own GUID. */
export const getEgeriaReportAnnotations = (entityType, slug, reportGuid) =>
  get(`${egeriaReportsPath(entityType, slug)}/egeria-surveys/${encodeURIComponent(reportGuid)}/annotations`);

/** Read only: the file-type annotations the survey report carries, and the retired DataSets. */
export const getFileTypeMeasurements = (slug) => get(`/api/egeria/${encodeURIComponent(slug)}/file-type-measurements`);

/* ── Repair — per-repository correction (resource_explorer/repair.py) ──────
 * A different job from Resync: fixing one repo that was registered wrong,
 * not reconciling the store against Egeria. Every mutation below is a real
 * write and its caller is expected to confirm first, naming the blast
 * radius from the response fields these routes already return. */

export const repairRename = (slug, newSlug) =>
  post(`/api/admin/repair/repos/${encodeURIComponent(slug)}/rename`, { new_slug: newSlug });
export const repairGithubUrl = (slug, newUrl, confirm = false) =>
  post(`/api/admin/repair/repos/${encodeURIComponent(slug)}/github-url`,
       { new_url: newUrl, confirm });
export const repairEnableCollection = (slug, collectionType) =>
  post(`/api/admin/repair/repos/${encodeURIComponent(slug)}/collections/enable`,
       { collection_type: collectionType });
export const getRepairDrift = (slug) =>
  get(`/api/admin/repair/repos/${encodeURIComponent(slug)}/drift`);
export const getRepairMemberships = (slug) =>
  get(`/api/admin/repair/repos/${encodeURIComponent(slug)}/memberships`);
export const repairRepointMembership = (slug, fromInvestigation, toInvestigation) =>
  post(`/api/admin/repair/repos/${encodeURIComponent(slug)}/memberships/repoint`,
       { from_investigation: fromInvestigation, to_investigation: toInvestigation });
export const repairDropMembership = (slug, investigationSlug) =>
  request(`/api/admin/repair/repos/${encodeURIComponent(slug)}/memberships/`
          + `${encodeURIComponent(investigationSlug)}`, { method: 'DELETE' });

/* ── Dependencies, one table with a kind column (brief section 3) ───────── */

/** The repository's dependencies: `{heading, kinds, counts, rows, runtime_state, summary}`. */
export const getDependencyTable = (slug) =>
  get(`/api/projects/${encodeURIComponent(slug)}/dependencies`);

/** A person confirms (or withdraws) proposed runtime rows; the answer is the table re-read. */
export const confirmRuntimeDependencies = (slug, keys, verdict) =>
  post(`/api/projects/${encodeURIComponent(slug)}/dependencies/confirm`, { keys, verdict });


/* ── Parity P1: the shell, Egeria links, the Publish Queue ─────────────────── */

/** Reads only. The /health/ready answer is 200 {status:'ok'} or 503 {status:'error', detail}; a network failure
 *  throws the ApiError status 0 that `request` raises. */
export const getHealthReady = () => get('/health/ready');

/** Who this server connects to Egeria as, which view server and platform, and the build it was started from. */
export const getWhoami = () => get('/api/egeria/whoami');

/** The admin credential the Admin → Feedback gate stores (same sessionStorage key), as request headers. Admin-only
 *  routes (retry, bootstrap run, bulk linkage resolve) are 403 without it. Storage that throws means no header. */
export function adminHeaders() {
  try {
    const t = globalThis.sessionStorage?.getItem('re_admin_token') || '';
    return t ? { 'X-Admin-Token': t } : {};
  } catch { return {}; }
}
const adminPost = (path, body) =>
  request(path, {
    method: 'POST',
    headers: { ...JSON_HEADERS, ...adminHeaders() },
    body: body === undefined ? undefined : JSON.stringify(body),
  });

/** {admin, configured}: whether this browser's credential is an admin one, and whether any admin is configured. */
export const getAdminStatus = () => request('/api/egeria/admin-status', { headers: adminHeaders() });

/** True when the control should read "admin only": this caller is not an admin, and either an admin is configured or
 *  none is and the deployment is not open (owner ruling 2026-10-14: unconfigured fails closed unless
 *  RE_ADMIN_OPEN_WHEN_UNCONFIGURED is set, reported as `open`). A status that could not be read, or one from a server
 *  that predates `open`, locks only on `configured` (the server still enforces). */
export const adminLocked = (status) => !!status && status.admin !== true
  && (status.configured === true || status.open === false);

export const getBootstrapStatus = () => get('/api/bootstrap/status');

/** "Run bootstrap now". `force` is deliberately NOT a parameter: a forced run re-runs every batch and, for a batch
 *  that is not idempotent, duplicates step links. The banner only ever heals what is missing. */
export const runBootstrapMissingOnly = () => adminPost('/api/bootstrap/run', { force: false });

/** W65: run ONE bootstrap batch (Admin › Repair › "Declare RE's survey engine in Egeria" sends 'engine-host'),
 *  missing-only, under the same 409 lock as the heal. Never forced: `force` is not a parameter here either. */
export const runBootstrapBatch = (batch) => adminPost('/api/bootstrap/run', { batch });

/** W65: what a one-batch run will do (documents, elements, identity, time), read without an Egeria call. */
export const getBootstrapPrice = (batch) => get(`/api/bootstrap/price/${encodeURIComponent(batch)}`);

export const listStaleLinkages = () => get('/api/egeria/linkage/stale');

/** action: republish | resurvey | discard. Every action clears the unusable link first. */
export const resolveStaleLinkage = (entityType, slug, action) =>
  post(`/api/egeria/linkage/${encodeURIComponent(entityType)}/${encodeURIComponent(slug)}/resolve`, { action });

/** The rows the person SAW, never a server-side "everything stale". `dryRun` defaults to the safe direction. */
export const resolveAllLinkages = (targets, action, { dryRun = true } = {}) =>
  adminPost('/api/egeria/linkage/resolve-all', { targets, action, dry_run: dryRun });

export const listOutbox = ({ status = '', limit = 200 } = {}) => {
  const qs = new URLSearchParams({ limit: String(limit) });
  if (status) qs.set('status', status);
  return get(`/api/outbox/?${qs}`);
};
/** Returns one DEAD row to the queue. The server refuses an archive, delete or detach kind (409). */
export const retryOutboxRow = (rowId) => adminPost(`/api/outbox/${encodeURIComponent(rowId)}/retry`);

/* ── API reference (a repository's operations, from up to three sources) ──
 * GET reads every known source, which is best, the comparisons and what is missing and why. PUT registers a
 * running instance's OpenAPI URL: a rejected URL is an ANSWER (`ok: false`, `reason`), not an error. */
export const getApiReference = (slug) => get(`/api/api-reference/${encodeURIComponent(slug)}`);
export const putApiInstance = (slug, url) => put(`/api/api-reference/${encodeURIComponent(slug)}/instance`, { url });
export const refetchApiInstance = (slug) => post(`/api/api-reference/${encodeURIComponent(slug)}/instance/refetch`);
export const clearApiInstance = (slug) => del(`/api/api-reference/${encodeURIComponent(slug)}/instance`);
/** Admin, read-only: the prefix map of what Egeria's platform container can read, each pair with its source and date. */
export const getEgeriaMounts = () => get('/api/egeria/mounts');
/** The installed analytic steps and each one left out, with why (Admin, read-only). */
export const getStepPackages = () => get('/api/analyses/step-packages');
export const getApiFetchPolicy = () => get('/api/api-reference/policy');

/** The value profile's and quality checks' settings in force, each with what it means (Admin, read-only). */
export const getQualitySettings = () => get('/api/quality-checks/settings');

/* ── First index, asked first (first_index.py) ─────────────────────────── */

/** The figures the ask shows for these repositories: measured ones with their source, estimated ones or null. */
export const getFirstIndexAsk = (slugs) =>
  get(`/api/first-index/ask?${slugs.map((s) => `slug=${encodeURIComponent(s)}`).join('&')}`);

/** A yes that names each repository in `slugs`. `path`: 'single' | 'all' | 'each' (which button was used). */
export const queueFirstIndex = ({ slugs, batchId = '', batchTotal = 0, path = 'single' }) =>
  post('/api/first-index/queue', { slugs, batch_id: batchId, batch_total: batchTotal, path });

/** Take a yes back before the repository has started; a 409 means it has. */
export const withdrawFirstIndex = (runId) =>
  post(`/api/first-index/withdraw/${encodeURIComponent(runId)}`);

/** The First indexing list: one line per repository, from run rows. */
export const getFirstIndexProgress = () => get('/api/first-index/progress');

/* ── Quality-check review (Curate, Structure tab) ────────────────────────
 * `web/routes/quality_checks.py`. The read answers groups by table with counts (no rows); with `schema` and `table`
 * it answers that one group's rows. The write records ONE verdict as the signed-in person and reads it back. */
export const getQualityProposals = (slug, params = {}) => {
  const q = new URLSearchParams(Object.entries(params).filter(([, v]) => v)).toString();
  return get(`/api/quality-checks/${encodeURIComponent(slug)}/proposals${q ? `?${q}` : ''}`);
};
export const postQualityVerdict = (slug, checkKey, verdict, note = '') =>
  post(`/api/quality-checks/${encodeURIComponent(slug)}/verdict`, { check_key: checkKey, verdict, note });
/** What a Publish would do (`preview`), each check's rule state, and whether the database is in Egeria. Reads RE's own rows. */
export const getQualityRules = (slug) => get(`/api/quality-checks/${encodeURIComponent(slug)}/rules`);
/** Publish the accepted checks as Egeria DataQualityRules, as the signed-in person; answers state, state_words and outcomes. */
export const postQualityPublish = (slug) => post(`/api/quality-checks/${encodeURIComponent(slug)}/publish-rules`, {});
/** Opt one table into (watch = true) or out of Table Comparison, the baseline-match checks; read back like a verdict. */
export const postQualityTableComparison = (slug, schemaName, tableName, watch, note = '') =>
  post(`/api/quality-checks/${encodeURIComponent(slug)}/table-comparison`,
    { schema_name: schemaName, table_name: tableName, watch, note });
