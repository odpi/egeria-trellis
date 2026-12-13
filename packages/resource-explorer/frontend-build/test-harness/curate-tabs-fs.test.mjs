/** Brief S3: a file system's Curate is two tabs (Describe and publish / Structure). Real app.js and router, a stub server
 *  behind fetch that records every call, and the REAL default gate (no test sets it). What is pinned:
 *    - the strip is "Describe and publish", "Structure", then the shared tabs: there is no Contents tab;
 *    - every file-system control is on exactly its tab (Findable, What people say, the measures table and the Publish band on
 *      Describe; the proposals and "Send confirmed data classes" on Structure), and Describe holds no proposal action;
 *    - the Structure label's count says what the review says, in four states: reading, "N to review", "none to review",
 *      and not read (a failed read never reads as none);
 *    - confirming a proposal and sending the confirmed data classes still work, from Structure;
 *    - a file system opened without a tab, or with a stale or unknown tab (an old curate_contents link), lands on Describe. */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { makeDomEnvironment, ensureLoaderRegistered } from './dom-harness.mjs';

const wait = (ms = 250) => new Promise((r) => setTimeout(r, ms));
const norm = (el) => el.textContent.replace(/\s+/g, ' ').trim();
const ok = (b) => ({ ok: true, status: 200, json: async () => b });

const item = (i, over = {}) => ({ key: `d${i}/README.md`, file: `d${i}/README.md`, folder: `d${i}`, title: `Folder ${i}`, description: `About folder ${i}.`, listed: true, verdict: null, ...over });
const cls = (over = {}) => ({ key: 'a.csv::email::DataClass::Email', file: 'a.csv', column: 'email', data_class: 'Email Address', privacy_relevant: false, listed: true, verdict: null, ...over });
const REVIEW = ({ folders = 3, classes = [cls()], toReview, confirmed = 0 } = {}) => {
  const f = { kind: 'fs_folder_description', run: 'r1', items: Array.from({ length: folders }, (_, i) => item(i)), gone: [], not_kept: 0, proposed: folders, confirmed: 0, rejected: 0, to_review: folders };
  const c = { kind: 'fs_data_class', run: 'm1', items: classes, gone: [], not_kept: 0, proposed: classes.length, confirmed, rejected: 0, to_review: classes.length - confirmed };
  return { folders: f, classes: c, to_review: toReview ?? f.to_review + c.to_review, confirmed, proposed: f.proposed + c.proposed,
    stays: 'Confirmed descriptions stay in Resource Explorer; confirmed data classes go to Egeria only when you press Send.' };
};

function makeServer({ review = REVIEW(), reviewFails = false, reviewGate = null, onVerdict = null, sendAnswer = { sent: 1, added: 1, nothing_new: false, words: 'published 1' } } = {}) {
  const s = { calls: [] };
  globalThis.fetch = async (url, opts = {}) => {
    const u = String(url); const method = (opts.method || 'GET').toUpperCase();
    s.calls.push({ method, url: u, body: opts.body ? JSON.parse(opts.body) : undefined });
    if (method === 'GET' && /\/review$/.test(u)) {
      if (reviewGate) await reviewGate;
      if (reviewFails) return { ok: false, status: 500, statusText: 'review down', json: async () => ({ detail: 'review down' }) };
      return ok(review);
    }
    if (method === 'PUT' && /\/review\/verdict$/.test(u)) return ok(onVerdict(JSON.parse(opts.body)));
    if (method === 'POST' && /\/review\/publish-data-classes$/.test(u)) return ok(sendAnswer);
    if (u.includes('/api/journal/')) return ok({ entries: [], suggested_to: [] });
    if (u.includes('/api/analyses/facts')) return ok({ subjects: {} });
    if (u.includes('/api/filesystems/')) return ok([{ slug: 'loading_bay', group_slug: '' }]);
    if (u.includes('/api/curate/') || u.includes('/api/projects/groups') || u.includes('/api/projects/?')) return ok([]);
    if (u.includes('/questions')) return ok({ questions: [] });
    return ok({});
  };
  return s;
}

async function setUp({ search = '', initialTab = '', ...serverOpts } = {}) {
  delete globalThis.localStorage;
  const { document, window } = makeDomEnvironment();
  Object.defineProperty(globalThis, 'localStorage', { value: window.localStorage, configurable: true, writable: true });
  window.HTMLElement.prototype.scrollIntoView = function scrollIntoView() {};
  const server = makeServer(serverOpts);
  ensureLoaderRegistered();
  globalThis.location = window.location; globalThis.history = window.history;
  window.history.replaceState(null, '', `/next${search}`);
  window.matchMedia = window.matchMedia || (() => ({ matches: true, addEventListener() {}, removeEventListener() {} }));
  const app = await import('/static/next/app.js');
  Object.assign(app.state, { resourceType: 'filesystem', selectedSlug: 'loading_bay', stage: 'scouting', subTab: 'questions',
    investigations: [], investigation: '', workListSlug: null, workListIndex: false, me: { user_id: 'me' }, curate: {},
    groups: [], databasesLoaded: true, filesystemsLoaded: true, perspectives: [], allPerspectives: [],
    databases: [], filesystems: [{ slug: 'loading_bay', group_slug: '' }] });
  for (const id of ['content', 'intent-nav', 'rail-evidence', 'perspective-row', 'app-grid']) {
    const d = document.createElement('div'); d.id = id; document.body.appendChild(d);
  }
  app.renderIntentNav();
  if (search) app.readUrl();
  if (initialTab) await app.openCurate({ tab: initialTab });
  else document.querySelector('#intent-nav button[data-stage="curate"]').click();
  await wait(500);
  return { document, window, app, server };
}
const panels = (document) => Object.fromEntries([...document.querySelectorAll('[data-curate-tab-panel]')].map((p) => [p.dataset.curateTabPanel, p]));
const where = (document, sel) => Object.entries(panels(document)).filter(([, p]) => p.querySelector(sel)).map(([n]) => n);
const structureWord = (document) => {
  const b = [...document.querySelectorAll('[data-subtab-rail] [data-tab-counts]')].map(norm);
  assert.equal(b.length, 1, 'exactly one tab carries a count (Structure)');
  return b[0];
};
const structureLabel = (document) => norm(document.querySelector('[data-subtab="curate_structure"]') || document.querySelector('[data-subtab-rail] span.border-b'));

test('a file system gets two Curate tabs, Describe and publish then Structure, and no Contents', async () => {
  const { document, app } = await setUp();
  assert.equal(app.state.stage, 'curate');
  assert.equal(app.state.subTab, 'curate_describe');
  const ids = app.visibleSubTabs().map((t) => t.id);
  assert.deepEqual(ids.slice(0, 3), ['curate_describe', 'curate_structure', 'questions']);
  assert.ok(!ids.includes('curate_contents'));
  assert.deepEqual(Object.keys(panels(document)), ['describe', 'structure']);
  assert.equal(document.querySelector('[data-subtab="curate_contents"]'), null);
  assert.equal(document.getElementById('question-rows'), null, 'Curate is no longer drawn inside the Questions frame');
});

test('each file-system control is on exactly its tab; Describe holds no proposal action', async () => {
  const { document } = await setUp({ review: REVIEW({ folders: 3, classes: [cls(), cls({ key: 'b.csv::id::DataClass::Id', file: 'b.csv', column: 'id', data_class: 'Identifier' })], confirmed: 1 }) });
  const TABLE = [
    ['describe', '[data-curate-band="findable"]'], ['describe', '[data-curate-tag-input]'], ['describe', '[data-curate-group-select]'],
    ['describe', '[data-curate-band="people"]'], ['describe', '#journal-save'], ['describe', '[data-curate-band="measures"]'],
    ['describe', '[data-curate-band="publish"]'],
    ['structure', '[data-curate-work="filesystem"]'], ['structure', '[data-fs-review]'], ['structure', '[data-fs-review-details]'],
    ['structure', '[data-fs-send-area]'], ['structure', '[data-fs-send-classes]'], ['structure', '[data-review-verdict="confirm"]'],
    ['structure', '[data-review-verdict="reject"]'], ['structure', '[data-fs-review-stays]'],
  ];
  for (const [name, sel] of TABLE) assert.deepEqual(where(document, sel), [name], `${sel} is on ${name} and nowhere else`);
  for (const sel of ['[data-review-verdict]', '[data-fs-send-classes]', '[data-fs-review]', '[data-review-list]']) {
    assert.equal(panels(document).describe.querySelector(sel), null, `Describe has no ${sel}`);
  }
});

test('Structure count, state 1: while the review has not arrived the label says "reading"', async () => {
  let release;
  const gate = new Promise((r) => { release = r; });
  const { document } = await setUp({ reviewGate: gate });
  assert.match(structureWord(document), /reading/);
  assert.doesNotMatch(structureWord(document), /none|to review/);
  release();
  await wait(300);
  assert.match(structureWord(document), /\d+ to review/);
});

test('Structure count, state 2: the label says "N to review" with the review\'s own to-review total', async () => {
  const { document } = await setUp({ review: REVIEW({ folders: 3, classes: [cls()] }) });
  assert.match(structureWord(document), /4 to review/);
  const cueEl = document.querySelector('[data-subtab-rail] [data-tab-counts] [data-cue]');
  assert.notEqual(cueEl.dataset.cue, 'measured', 'no tick beside "N to review"');
  assert.doesNotMatch(cueEl.textContent, /✓/);
  assert.match(norm(panels(document).structure), /4 proposals to review · 0 confirmed/, 'the label and the band say the same number');
});

test('Structure count, state 3: loaded and empty says "none to review"', async () => {
  const { document } = await setUp({ review: REVIEW({ folders: 0, classes: [] }) });
  assert.match(structureWord(document), /none to review/);
  // T71-6 S1: the tab opens on its summary line (the same words as the label), then the short tab
  const summary = panels(document).structure.querySelector('[data-curate-tab-summary]');
  assert.match(norm(summary), /none to review/);
  assert.equal(summary.querySelector('button'), null, 'a zero count is words, not a link to an empty section');
  const rest = panels(document).structure.cloneNode(true);
  rest.querySelector('[data-curate-tab-summary]').remove();
  assert.match(norm(rest), /^Nothing to review for file systems yet\./, 'Structure is a short tab when nothing is proposed');
});

test('Structure count, state 4: a failed read says "not read", never none and never reading', async () => {
  const { document } = await setUp({ reviewFails: true });
  const w = structureWord(document);
  assert.match(w, /not read/);
  assert.doesNotMatch(w, /none|reading|to review/);
  assert.match(norm(panels(document).structure), /The proposals could not be read/);
});

test('confirming a proposal from Structure saves it and moves the label; Send still sends the confirmed classes', async () => {
  const sent = [];
  const base = REVIEW({ folders: 0, classes: [cls()] });
  const { document, server } = await setUp({
    review: base,
    onVerdict: (body) => {
      assert.equal(body.verdict, 'confirm');
      return { item: cls({ verdict: { verdict: 'confirm', by: 'me', at: '2026-12-01T10:00:00' } }), proposed: 1, confirmed: 1, rejected: 0, to_review: 0 };
    },
  });
  assert.match(structureWord(document), /1 to review/);
  const st = panels(document).structure;
  st.querySelector('[data-fs-review-details]').open = true;
  assert.equal(st.querySelector('[data-fs-send-classes]'), null, 'nothing confirmed yet: no Send button');
  st.querySelector('[data-review-verdict="confirm"]').click();
  await wait(200);
  assert.ok(server.calls.some((c) => c.method === 'PUT' && /\/review\/verdict$/.test(c.url)), 'the verdict was PUT');
  assert.match(structureWord(document), /none to review/, 'the label follows the saved verdict');
  const send = st.querySelector('[data-fs-send-classes]');
  assert.ok(send, 'the Send button appears in Structure once a data class is confirmed');
  assert.equal(send.disabled, false);
  send.click();
  await wait(200);
  sent.push(...server.calls.filter((c) => c.method === 'POST' && /\/review\/publish-data-classes$/.test(c.url)));
  assert.equal(sent.length, 1, 'one Send POST');
  assert.match(norm(st.querySelector('[data-fs-send-feedback]')), /sent 1 confirmed data classes/);
  assert.equal(panels(document).describe.querySelector('[data-fs-send-classes]'), null, 'Describe never shows the Send button');
});

test('a file system opened with no tab, a stale curate_contents, or an unknown tab lands on Describe', async () => {
  for (const initialTab of ['', 'curate_contents', 'nonsense', 'curate_describe']) {
    const { app, document } = await setUp({ initialTab });
    assert.equal(app.state.subTab, 'curate_describe', `tab "${initialTab}" lands on Describe`);
    assert.equal(panels(document).describe.hidden, false);
    assert.equal(panels(document).structure.hidden, true);
  }
});

test('a pasted URL with tab=curate_contents (an old link) is rewritten to Describe; tab=curate_structure is kept', async () => {
  const base = '?type=filesystem&resource=loading_bay&stage=curate';
  let r = await setUp({ search: `${base}&tab=curate_contents` });
  assert.equal(r.app.state.subTab, 'curate_describe');
  assert.equal(new URLSearchParams(r.window.location.search).get('tab'), 'curate_describe');
  r = await setUp({ search: `${base}&tab=curate_structure` });
  assert.equal(r.app.state.subTab, 'curate_structure');
  assert.equal(r.document.querySelector('[data-curate-tab-panel="structure"]').hidden, false);
});

test('a file-system Understanding and the repo and database Curate strips are exactly what they were', async () => {
  const { app } = await setUp();
  app.state.stage = 'understanding';
  assert.deepEqual(app.visibleSubTabs().map((t) => t.id), ['questions', 'survey', 'by_analysis', 'disposition'], 'file-system Understanding is unchanged');
  for (const kind of ['repo', 'db']) {
    app.state.resourceType = kind;
    app.state.stage = 'curate';
    assert.deepEqual(app.visibleSubTabs().slice(0, 3).map((t) => t.id), ['curate_describe', 'curate_contents', 'curate_structure'], `${kind} keeps all three`);
  }
});

test('the Structure label says the same words in the strip while Describe is showing', async () => {
  const { document } = await setUp({ review: REVIEW({ folders: 2, classes: [] }) });
  assert.match(structureLabel(document), /Structure.*2 to review/);
});
