/** Behavior: item C3 (2026-11-19), a file system's Publish says what it does, re-publishes, and Curate reviews proposals.
 *
 *  Real fs-survey.js, publish.js, publish-table.js, curate-bands.js and re-api.js against a jsdom DOM; only fetch is stubbed.
 *
 *  - one name per action: Curate's root-folder button is "Attach root folder" ("Root folder attached · confirm" once
 *    attached) and calls the attach endpoint and nothing else;
 *  - the measures table has no press of its own, and the Survey card's Publish opens Curate, where the one Publish is:
 *    the same endpoint for the same lead, whichever button is pressed;
 *  - the Survey card's Publish comes back while a chosen measure is not on the report yet, in the same published line
 *    (no new line, no list), and "already published · nothing new to send" is shown as the press's answer;
 *  - the proposals band is ONE line while collapsed; lists open on demand, 20 at a time; Confirm / Reject save a signed
 *    verdict and draw the server's answer (TR-107 S3 P3: the changed row and its section's counts, no band redraw); a
 *    verdict whose proposal vanished reads "no longer proposed".
 */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { makeDomEnvironment, ensureLoaderRegistered } from './dom-harness.mjs';

ensureLoaderRegistered();
const tick = (ms = 30) => new Promise((r) => setTimeout(r, ms));
const text = (el) => el.textContent.replace(/\s+/g, ' ').trim();
const ok = (b) => ({ ok: true, status: 200, json: async () => b });

async function setUp(fetchImpl, me = { user_id: 'dan' }) {
  const { document, window } = makeDomEnvironment();
  globalThis.fetch = fetchImpl || (async () => ok({}));
  globalThis.location = window.location;
  globalThis.getComputedStyle = window.getComputedStyle.bind(window);
  globalThis.history = window.history;
  const api = await import('/static/re-api.js');
  api.clearCache();
  const app = await import('/static/next/app.js');
  Object.assign(app.state, { selectedSlug: 'loading_bay', resourceType: 'filesystem', me, groups: [], projects: [], databases: [],
    filesystems: [{ slug: 'loading_bay', display_name: 'Loading bay' }], filesystemsLoaded: true });
  const host = document.createElement('div');
  document.body.appendChild(host);
  return { document, host, app };
}

const EGERIA = { state: 'egeria', surveyor: "Egeria's Folder Survey", checked_date: '2026-10-25', sentence: 'Egeria can read it' };
const RE = { state: 're_only', surveyor: 'Resource Explorer', checked_date: '2026-10-25', sentence: 'Resource Explorer can read it' };

const EGERIA_VIEW = (over = {}, ext = {}) => ({
  state: 'measured', reach: EGERIA, leads: EGERIA.surveyor, surveyor: "Egeria's Folder Survey", surveyed_at: '2026-11-19T01:20:55',
  report_guid: 'r-egeria', published: true, publish: null, pre_reset: null, report_sentence: '', detail_lines: [], limits: null,
  egeria_asset: true, egeria_run_state: 'complete', egeria_run_since: '', results: { measured: true, counts: { files: 10 }, times: {}, file_types: [], extensions: [], inaccessible: { count: 0, listed: [] } },
  price: { priced: false, words: '' }, measure_price: { words: '' }, file_profiles: null, narrative_docs: null, class_match: null, derived: null,
  extensions: { run_id: 'x', surveyed_at: '2026-11-19T01:32:00', led_by: 'egeria', capped_words: '', report_sentence: '', folders: {}, owners: {}, modes: {},
    hashing: {}, narratives: [], narratives_not_shown: 0, not_walked_by_name: {}, rows: { kept: true, files: 10, runs_kept: 1, error: '' },
    report_guid: 'r-ext', published: true, publish: { published: true, landed_words: '12 of 12 annotations in Egeria' }, measures_pending: 0, ...ext },
  ...over,
});
const RE_VIEW = (over = {}) => EGERIA_VIEW({ reach: RE, leads: RE.surveyor, surveyor: 'Resource Explorer', report_guid: 'r-re', published: true,
  publish: { published: true, landed_words: '9 of 9 annotations in Egeria' }, extensions: null, ...over });

// ── one name per action ─────────────────────────────────────────────────────────────────────────────────────────

test("Curate's file system button is 'Publish', then 'Publish again', and asks attach-root for a queued run with the saved items", async () => {
  const calls = [];
  let root = { state: 'not_attached' };
  const { host } = await setUp(async (url, o = {}) => {
    const u = String(url); const m = (o.method || 'GET').toUpperCase();
    calls.push(`${m} ${u}${o.body ? ` ${o.body}` : ''}`);
    if (m === 'GET' && /root-folder$/.test(u)) return ok(root);
    if (m === 'POST' && /attach-root$/.test(u)) { root = { state: 'attached', guid: 'g-1', read_back_at: '2026-11-19T10:00:00' }; return ok(root); }
    return ok([]);
  });
  const publish = await import('/static/next/stages/publish.js');
  await publish.renderPublishFilesystem(host, 'loading_bay');
  const b = host.querySelector('[data-fs-publish-go]');
  assert.equal(text(b), 'Publish');
  b.click();
  await tick(80);
  assert.equal(text(host.querySelector('[data-fs-publish-go]')), 'Publish again');
  const writes = calls.filter((c) => !c.startsWith('GET'));
  assert.deepEqual(writes, ['POST /api/filesystems/loading_bay/attach-root {"send_saved_items":true,"queued":true}']);
});

const TABLE = (chosen) => ({ entity_type: 'filesystem', slug: 'loading_bay', chosen, press: 'chosen measures go inside the survey report',
  rows: [{ analysis_id: 'fs_permissions', analysis: 'Permissions', measure: 'fs_permissions', locator: 'fs_permissions/fs_permissions',
    unit: 'files', value: 3, value_words: '3 files', as_of: '2026-11-19T01:00:00', confidence: { words: 'measured' }, scope: 'resource',
    writes_as: { route: 'native', type: 'ResourceProfileAnnotation', words: 'ResourceProfileAnnotation', writable: true }, publishable: true, why_not: '',
    choice: chosen ? { choice: 'publish', by: 'dan', at: '2026-11-19T01:00:00', standing: 'sent by every Publish until Keep in RE' } : null,
    published: { state: 'local', words: 'local · not published' } }] });

async function tableWith({ reach, chosen = 1, answer }) {
  const calls = [];
  const env = await setUp(async (url, o = {}) => {
    const u = String(url); const m = (o.method || 'GET').toUpperCase();
    calls.push(`${m} ${u}`);
    if (u.includes('/api/publish-table/')) return ok(TABLE(chosen));
    if (/\/reach$/.test(u)) return ok(reach);
    if (m === 'POST') return ok(answer || { published: true, landed_words: '12 of 12 annotations in Egeria', report_guid: 'r-1' });
    return ok({});
  });
  const { renderPublishTable } = await import('/static/next/stages/publish-table.js');
  await renderPublishTable(env.host, 'loading_bay', 'filesystem');
  return { ...env, calls };
}

test('the measures table has no press of its own: a choice says it goes with every Publish', async () => {
  const t = await tableWith({ reach: EGERIA, chosen: 1 });
  assert.equal(t.host.querySelector('[data-publish-chosen]'), null);
  assert.match(text(t.host), /sent by every Publish until Keep in RE/);
  assert.match(t.host.querySelector('[data-publish-choice="publish"]').title, /with the page's one Publish$/);
  assert.equal(t.calls.filter((c) => c.startsWith('POST')).length, 0);
});

test("the Survey card's Publish opens Curate and sends nothing", async () => {
  const calls = [];
  const s = await setUp(async (url, o = {}) => {
    const u = String(url); calls.push(`${(o.method || 'GET').toUpperCase()} ${u}`);
    if (/folder-survey$/.test(u)) return ok(EGERIA_VIEW({ published: false, publish: null }, { published: false, publish: null }));
    return ok({});
  });
  for (const id of ['content', 'intent-nav', 'rail-evidence', 'perspective-row', 'app-grid']) {
    if (!s.document.getElementById(id)) { const d = s.document.createElement('div'); d.id = id; s.document.body.appendChild(d); }
  }
  s.document.defaultView.matchMedia = () => ({ matches: true, addEventListener() {}, removeEventListener() {} });
  const fs = await import('/static/next/fs-survey.js');
  const app = await import('/static/next/app.js');
  await fs.mountFolderSurvey(s.host, 'loading_bay');
  s.host.querySelector('[data-fs-act="publish-measures"]').click();
  await tick(120);
  assert.equal(app.state.stage, 'curate');
  assert.equal(calls.filter((c) => c.startsWith('POST')).length, 0);
});

// ── the Survey card: the Publish returns while a chosen measure is not on the report ───────────────────────────────

test('the Survey card offers Publish again, in the same published line, while chosen measures are not on the report', async () => {
  const fs = await import('/static/next/fs-survey.js');
  const { host } = await setUp();
  for (const [name, view, act, line] of [
    ['egeria-led', EGERIA_VIEW({}, { measures_pending: 2 }), 'publish-measures', '[data-fs-measures-published]'],
    ['re-led', RE_VIEW({ measures_pending: 1 }), 'publish', '[data-fs-published]'],
  ]) {
    host.innerHTML = fs.folderSurveyCardHtml(view);
    const b = host.querySelector(`[data-fs-act="${act}"]`);
    assert.ok(b, `${name}: the Publish is back`);
    assert.equal(text(b), 'Publish on Curate ›');
    assert.match(text(host.querySelector(line)), / · \d results? not on the report yet$/);
    assert.equal(host.querySelectorAll(line).length, 1, 'one line, not a list');
    const clean = name === 'egeria-led' ? EGERIA_VIEW({}, { measures_pending: 0 }) : RE_VIEW({ measures_pending: 0 });
    host.innerHTML = fs.folderSurveyCardHtml(clean);
    assert.equal(host.querySelector(`[data-fs-act="${act}"]`), null, `${name}: nothing pending, published: no button`);
    assert.doesNotMatch(text(host.querySelector(line)), /not on the report/);
  }
});

// ── the proposals band ──────────────────────────────────────────────────────────────────────────────────────────

const proposals = (n, over = {}) => Array.from({ length: n }, (_, i) => ({ key: `d${i}/README.md`, file: `d${i}/README.md`, folder: `d${i}`,
  title: `Folder ${i}`, description: `About folder ${i}.`, listed: true, verdict: null, ...over }));
const REVIEW = (over = {}) => {
  const folders = { kind: 'fs_folder_description', run: 'r1', items: proposals(45), gone: [], not_kept: 0, proposed: 45, confirmed: 3, rejected: 0, to_review: 42 };
  const classes = { kind: 'fs_data_class', run: 'm1', items: [], gone: [], not_kept: 0, proposed: 0, confirmed: 0, rejected: 0, to_review: 0 };
  return { folders, classes, to_review: 45, confirmed: 3, proposed: 45, stays: 'Confirmed descriptions stay in Resource Explorer; confirmed data classes go to Egeria only when you press Send.', ...over };
};

/** The band's visible lines: leaf blocks, a closed <details> counting only its summary. */
function visibleLines(host) {
  const root = host.cloneNode(true);
  root.querySelectorAll('details:not([open])').forEach((d) => [...d.children].filter((c) => c.tagName !== 'SUMMARY').forEach((c) => c.remove()));
  return [...root.querySelectorAll('div, summary, li')].filter((e) => !e.querySelector('div, summary, li, details') && text(e) !== '').map((e) => text(e));
}

async function reviewBand(review, { onVerdict } = {}) {
  const calls = [];
  const env = await setUp(async (url, o = {}) => {
    const u = String(url); const m = (o.method || 'GET').toUpperCase();
    const body = o.body ? JSON.parse(o.body) : null;
    calls.push({ m, u, body });
    if (m === 'GET' && /\/review$/.test(u)) return ok(review);
    if (m === 'PUT' && /\/review\/verdict$/.test(u)) return ok(onVerdict(body));
    return ok({});
  });
  const bands = await import('/static/next/stages/curate-bands.js');
  await bands.renderFilesystemReview(env.host, 'loading_bay');
  return { ...env, calls, bands };
}

test('the collapsed band is one line, "N proposals to review · M confirmed"', async () => {
  const { host } = await reviewBand(REVIEW());
  const own = (h) => visibleLines(h).filter((l) => l !== 'Glossary terms on columns');      // its own section, read apart
  assert.deepEqual(own(host), ['45 proposals to review · 3 confirmed']);
  const one = REVIEW();
  one.to_review = 1; one.confirmed = 3;
  const { host: h2 } = await reviewBand(one);
  assert.deepEqual(own(h2), ['1 proposal to review · 3 confirmed']);
});

test('with nothing proposed and no verdict held, the band keeps its old sentence', async () => {
  const empty = { folders: { items: [], gone: [] }, classes: { items: [], gone: [] }, to_review: 0, confirmed: 0 };
  const { host } = await reviewBand(empty);
  assert.match(text(host), /^No folder descriptions or data classes to review yet\./);
});

test('open, a list shows 20 and pages by "more"; a data-class match names the file, column and class', async () => {
  const r = REVIEW();
  r.classes.items = [{ key: 'a.csv::email::DataClass::Email', file: 'a.csv', column: 'email', data_class: 'Email Address', privacy_relevant: true, listed: true, verdict: null }];
  r.classes.proposed = 1; r.classes.to_review = 1; r.to_review = 46;
  const { host } = await reviewBand(r);
  const details = host.querySelector('[data-fs-review-details]');
  details.open = true;
  const list = host.querySelector('[data-review-list="folders"]');
  assert.equal(list.querySelectorAll('[data-review-item]').length, 20);
  const more = host.querySelector('[data-review-more="folders"]');
  assert.equal(text(more), 'more (25)');
  more.click();
  assert.equal(host.querySelector('[data-review-list="folders"]').querySelectorAll('[data-review-item]').length, 40);
  host.querySelector('[data-review-more="folders"]').click();
  assert.equal(host.querySelector('[data-review-list="folders"]').querySelectorAll('[data-review-item]').length, 45);
  assert.equal(host.querySelector('[data-review-more="folders"]'), null);
  assert.match(text(host.querySelector('[data-review-list="classes"]')), /a\.csv › email matches Email Address · privacy-relevant/);
  const labels = [...host.querySelector('[data-review-item]').querySelectorAll('button')].map(text);
  assert.deepEqual(labels, ['Confirm', 'Reject']);
  assert.match(text(host.querySelector('[data-fs-review-stays]')), /stay in Resource Explorer; confirmed data classes go to Egeria only when you press Send\./);
});

test('Confirm saves one signed verdict and the band shows the server answer, count and all', async () => {
  const r = REVIEW();
  const { host, calls } = await reviewBand(r, { onVerdict: (body) => {
    assert.deepEqual(body, { kind: 'fs_folder_description', key: 'd0/README.md', verdict: 'confirm' });
    const item = { ...proposals(1)[0], verdict: { verdict: 'confirm', by: 'dan', at: '2026-11-19T12:00:00', run: 'r1' } };
    return { kind: 'fs_folder_description', item, proposed: 45, confirmed: 1, rejected: 0, to_review: 44 };
  } });
  host.querySelector('[data-fs-review-details]').open = true;
  host.querySelector('[data-review-item="d0/README.md"] [data-review-verdict="confirm"]').click();
  await tick(60);
  assert.equal(calls.filter((c) => c.m === 'PUT').length, 1);
  assert.equal(text(host.querySelector('[data-fs-review-line]')), '44 proposals to review · 1 confirmed');
  const row = host.querySelector('[data-review-item="d0/README.md"]');
  assert.match(text(row.querySelector('[data-review-verdict-words]')), /^confirmed by dan 2026-11-19$/);
  assert.equal(row.querySelector('[data-review-verdict="confirm"]').getAttribute('aria-pressed'), 'true');
  assert.equal(host.querySelector('[data-fs-review-details]').open, true, 'stays open after a verdict');
});

test('a data-class row says what Egeria holds, and says it again after a Publish', async () => {
  const r = REVIEW();
  const row = { key: 'k', file: 'a.csv', column: 'email', data_class: 'Email Address', listed: true, verdict: { verdict: 'confirm', by: 'pat', at: '2026-12-23' },
    egeria: "Noted on the file. Egeria doesn't list this column yet" };
  r.classes = { kind: 'fs_data_class', run: 'm1', items: [row], gone: [], not_kept: 0, proposed: 1, confirmed: 1, rejected: 0, to_review: 0 };
  const { host } = await reviewBand(r);
  const said = () => text(host.querySelector('[data-review-list="classes"] [data-review-egeria]'));
  assert.equal(said(), row.egeria);
  host.querySelector('[data-fs-review-details]').open = true;
  row.egeria = 'Linked to the column in Egeria';
  host.ownerDocument.dispatchEvent(new host.ownerDocument.defaultView.CustomEvent('re:published', { detail: { slug: 'loading_bay' } }));
  await tick(60);
  assert.equal(said(), 'Linked to the column in Egeria');
  assert.equal(host.querySelector('[data-fs-review-details]').open, true, 'an open list stays open');
});

test('TR-107 S3 P3: a verdict patches its one row and the counts, and does not redraw the band', async () => {
  const r = REVIEW();
  r.classes = { kind: 'fs_data_class', run: 'm1', items: [{ key: 'a.csv::email::DataClass::Email', file: 'a.csv', column: 'email',
    data_class: 'Email Address', privacy_relevant: true, listed: true, verdict: null }], gone: [], not_kept: 0,
  proposed: 1, confirmed: 0, rejected: 0, to_review: 1 };
  r.to_review = 43; r.confirmed = 3;
  const { host, calls } = await reviewBand(r, { onVerdict: (body) => {
    const item = { ...r.classes.items[0], verdict: { verdict: 'confirm', by: 'dan', at: '2026-11-29T12:00:00', run: 'm1' } };
    assert.equal(body.key, item.key);
    return { kind: 'fs_data_class', item, proposed: 1, confirmed: 1, rejected: 0, to_review: 0 };
  } });
  host.querySelector('[data-fs-review-details]').open = true;
  const band = host.querySelector('[data-fs-review]');
  const folderList = host.querySelector('[data-review-list="folders"]');
  const otherRow = host.querySelector('[data-review-item="d1/README.md"]');
  const classList = host.querySelector('[data-review-list="classes"]');
  host.querySelector('[data-review-item="a.csv::email::DataClass::Email"] [data-review-verdict="confirm"]').click();
  await tick(60);
  assert.equal(calls.filter((c) => c.m === 'PUT').length, 1);
  assert.equal(calls.filter((c) => c.m === 'GET' && /\/review$/.test(c.u)).length, 1, 'no second read of the review');
  // the band, both lists and every other row are the same nodes: nothing was redrawn
  assert.equal(host.querySelector('[data-fs-review]'), band);
  assert.equal(host.querySelector('[data-review-list="folders"]'), folderList);
  assert.equal(host.querySelector('[data-review-list="classes"]'), classList);
  assert.equal(host.querySelector('[data-review-item="d1/README.md"]'), otherRow);
  const row = host.querySelector('[data-review-item="a.csv::email::DataClass::Email"]');
  assert.match(text(row.querySelector('[data-review-verdict-words]')), /^confirmed by dan 2026-11-29$/);
  assert.equal(row.querySelector('[data-review-verdict="confirm"]').getAttribute('aria-pressed'), 'true');
  // the counts: this section from the answer, the totals re-summed over both lists (folders 42 + classes 0; 3 + 1)
  assert.equal(text(host.querySelector('[data-fs-review-line]')), '42 proposals to review · 4 confirmed');
  assert.doesNotMatch(host.innerHTML, /send-classes|Send confirmed/, 'confirmed or not, the band has no press of its own to Egeria');
  assert.equal(host.querySelector('[data-fs-review-details]').open, true);
  // the patched row answers a second press: one more PUT
  row.querySelector('[data-review-verdict="reject"]').click();
  await tick(60);
  assert.equal(calls.filter((c) => c.m === 'PUT').length, 2);
});

test('a verdict whose proposal is no longer proposed is listed as such, never dropped', async () => {
  const r = REVIEW();
  r.folders.gone = [{ key: 'old/NOTES.md', file: 'old/NOTES.md', folder: 'old', listed: false, words: 'no longer proposed',
    verdict: { verdict: 'reject', by: 'mandy', at: '2026-11-18T09:00:00', run: '2026-11-17T01:00:00' } }];
  const { host } = await reviewBand(r);
  host.querySelector('[data-fs-review-details]').open = true;
  const gone = host.querySelector('[data-review-gone="old/NOTES.md"]');
  assert.match(text(gone), /no longer proposed · rejected by mandy 2026-11-18 · proposed by the run of 2026-11-17/);
});

test('nobody signed in: Confirm and Reject are off, with the reason', async () => {
  const calls = [];
  const env = await setUp(async (url, o = {}) => { calls.push(String(url)); return ok(REVIEW()); }, null);
  const bands = await import('/static/next/stages/curate-bands.js');
  await bands.renderFilesystemReview(env.host, 'loading_bay');
  env.host.querySelector('[data-fs-review-details]').open = true;
  const b = env.host.querySelector('[data-review-verdict="confirm"]');
  assert.equal(b.disabled, true);
  assert.match(b.title, /sign in to give a verdict/);
});
