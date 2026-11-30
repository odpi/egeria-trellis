/** Behavior: reach provenance, the lab flag and "Edit details…" (BRIEF-RE-REACH-PROVENANCE-2026-11-30 (a), (b), (d); the
 *  Architect's POINT 1, POINT 2, R4, R5).
 *
 *  Real app.js, reach-provenance.js, fs-register.js, fs-survey.js, publish-table.js and re-api.js against a jsdom DOM;
 *  only fetch is stubbed.
 *
 *  - a resource with nothing recorded gets ZERO header bytes (the fields explicitly '' / false equal them absent);
 *  - the header's reach line per recorded mode and the lab line, escaped; a `<script>` description stays text;
 *  - the register form's reach fields render, show per mode, refuse an address before the press, and are sent only
 *    when set (a blank form sends the body it always did);
 *  - "Edit details…" in the name menu opens the dialog prefilled and PATCHes only the changed keys; an address is refused
 *    before the press; the database dialog edits the description only;
 *  - the folder-survey card draws its Egeria presses off for a lab file system, and labels Owners/Groups "as seen
 *    through <kind>" only when the view carries fidelity; the publish table shows a finding's fidelity only when sent.
 *  Host names are synthetic (`datahost-1`). Documentation-range addresses only (RFC 5737/3849).
 */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { makeDomEnvironment, ensureLoaderRegistered } from './dom-harness.mjs';

const tick = (ms = 30) => new Promise((r) => setTimeout(r, ms));
const text = (el) => el.textContent.replace(/\s+/g, ' ').trim();

function backend() {
  const calls = [];
  globalThis.fetch = async (url, options = {}) => {
    const u = String(url);
    const method = (options.method || 'GET').toUpperCase();
    const body = options.body ? JSON.parse(options.body) : null;
    calls.push({ method, url: u, body });
    const ok = (b) => ({ ok: true, status: 200, json: async () => b });
    if (/\/reach-mechanisms$/.test(u)) return ok({ mechanisms: [{ name: 's3' }], skipped: {}, secrets_store_configured: true });
    if (method === 'POST' && u === '/api/filesystems/check-mount') return ok({ state: 'readable' });
    if (method === 'POST' && /\/api\/filesystems\/?$/.test(u)) return ok({ slug: body.slug, display_name: body.display_name });
    if (method === 'PATCH' && /^\/api\/filesystems\/[^/]+$/.test(u)) {
      return ok({ slug: 'r1', changed: Object.keys(body), note: '', reach_mode: '', reach_host: '', mount_kind: '',
        copied_at: '', copy_source: '', lab_no_egeria: false, ...body });
    }
    if (method === 'PATCH' && /\/description$/.test(u)) return ok({ slug: 'r1', description: body.description, changed: ['description'] });
    if (method === 'GET' && u.startsWith('/api/investigations/')) return ok([]);
    return ok(u.includes('/groups') || u.includes('/projects/') || u.includes('/databases/') || u.includes('/filesystems') ? [] : {});
  };
  return calls;
}

function env() {
  const { document, window } = makeDomEnvironment();
  const calls = backend();
  ensureLoaderRegistered();
  globalThis.location = window.location;
  globalThis.getComputedStyle = window.getComputedStyle.bind(window);
  globalThis.history = window.history;
  window.matchMedia = window.matchMedia || (() => ({ matches: true, addEventListener() {}, removeEventListener() {} }));
  return { document, window, calls };
}

function set(el, value) {
  el.value = value;
  el.dispatchEvent(new el.ownerDocument.defaultView.Event('input', { bubbles: true }));
}
function choose(el, value) {
  el.value = value;
  el.dispatchEvent(new el.ownerDocument.defaultView.Event('change', { bubbles: true }));
}

// ── the header ──────────────────────────────────────────────────────────────────────────────────────────────────────

async function header(resourceType, row) {
  const e = env();
  const api = await import('/static/re-api.js');
  api.clearCache();
  const app = await import('/static/next/app.js');
  app.state.resourceType = resourceType;
  const list = { filesystem: 'filesystems', db: 'databases', repo: 'projects' }[resourceType];
  app.state[list] = [{ slug: 'r1', display_name: 'R1', disposition: 'undecided', ...row }];
  app.state.selectedSlug = 'r1';
  app.state.workingSet = new Set();
  app.state.me = { user_id: 'dan' };
  app.state.overview = null;
  const host = e.document.createElement('div');
  host.innerHTML = app.resourceHeaderHtml('r1');
  return host;
}

const UNSET = { reach_mode: '', reach_host: '', mount_kind: '', copied_at: '', copy_source: '', lab_no_egeria: false };

for (const kind of ['filesystem', 'db', 'repo']) {
  test(`nothing recorded adds zero bytes to the ${kind} header`, async () => {
    const absent = (await header(kind, {})).innerHTML;
    const explicit = (await header(kind, { ...UNSET })).innerHTML;
    assert.equal(explicit, absent);
    assert.equal((await header(kind, { ...UNSET, description: '' })).innerHTML, absent);
  });
}

test('the reach line per recorded mode, and only for a file system', async () => {
  const cases = [
    [{ reach_mode: 'local' }, 'How RE reaches this: local disk'],
    [{ reach_mode: 'copy', copy_source: 'datahost-1:/srv/data', copied_at: '2026-11-30T09:00:00Z' },
      'How RE reaches this: copy of datahost-1:/srv/data, taken 2026-11-30T09:00:00Z'],
    [{ reach_mode: 'mount', mount_kind: 'sshfs', reach_host: 'datahost-1' }, 'How RE reaches this: mounted over sshfs from datahost-1'],
    [{ reach_mode: 'object', bucket: 'lake' }, 'How RE reaches this: object store lake'],
    [{ reach_mode: 'remote_worker', reach_host: 'datahost-1' }, 'How RE reaches this: read by a worker on datahost-1'],
  ];
  for (const [row, words] of cases) {
    const h = await header('filesystem', row);
    assert.equal(text(h.querySelector('[data-reach-line]')), words);
  }
  // POINT 1: S3 with nothing recorded draws no reach line in the header
  const s3 = await header('filesystem', { protocol: 's3', bucket: 'lake' });
  assert.equal(s3.querySelector('[data-reach-line]'), null);
  assert.equal(s3.innerHTML, (await header('filesystem', { protocol: 's3', bucket: 'lake', ...UNSET })).innerHTML);
  // a database row never draws it
  assert.equal((await header('db', { reach_mode: 'local' })).querySelector('[data-reach-line]'), null);
});

test('the reach line and the lab line are text, never markup, and add exactly their own lines', async () => {
  const evil = '<img src=x onerror="window.__pwned=1">';
  const h = await header('filesystem', { reach_mode: 'mount', mount_kind: 'other', reach_host: evil, lab_no_egeria: true });
  assert.equal(h.querySelector('img'), null);
  assert.equal(text(h.querySelector('[data-reach-line]')), `How RE reaches this: mounted over other from ${evil}`);
  assert.equal(text(h.querySelector('[data-lab-line]')), 'Lab: RE-led only; nothing is sent to Egeria');
  const plain = (await header('filesystem', {})).innerHTML;
  const lab = (await header('filesystem', { lab_no_egeria: true })).innerHTML;
  const line = '\n    <div data-lab-line="" class="mt-s1 text-caveat text-accent-ink">Lab: RE-led only; nothing is sent to Egeria</div>';
  assert.ok(lab.includes(line));
  assert.equal(lab.replace(line, ''), plain, 'without the lab line the header is byte-identical');
});

test('R5: a <script> description renders as text', async () => {
  for (const kind of ['filesystem', 'db']) {
    const h = await header(kind, { description: '<script>window.__pwned=1</script>' });
    assert.equal(h.querySelector('script'), null);
    assert.equal(h.querySelector('[data-resource-description]').textContent, '<script>window.__pwned=1</script>');
  }
});

// ── the pure checks ─────────────────────────────────────────────────────────────────────────────────────────────────

test('R4: addresses are refused, names are not (documentation-range addresses only, RFC 5737/3849)', async () => {
  env();
  const rp = await import('/static/next/reach-provenance.js');
  for (const a of ['192.0.2.10', '198.51.100.0/24', '203.0.113.1', '2001:db8::1', '[2001:db8::1]', 'fe80::1%en0']) {
    assert.ok(rp.isIpLiteral(a), a);
  }
  for (const n of ['node-10', 'datahost-1', 'pop-os', 'datahost-1.tailnet.example']) assert.ok(!rp.isIpLiteral(n), n);
  for (const s of ['192.0.2.10:/srv', '[2001:db8::1]:/srv', '2001:db8::1:/srv', 'fe80::1%en0:/srv']) {
    assert.ok(rp.copySourceNamesAnAddress(s), s);
  }
  assert.ok(!rp.copySourceNamesAnAddress('datahost-1:/srv/data'));
  assert.match(rp.detailsRefusal({ reach_host: '192.0.2.10' }), /host name, not an IP address/);
  assert.equal(rp.detailsRefusal({ reach_host: 'node-10' }), '');
});

// ── the register form ───────────────────────────────────────────────────────────────────────────────────────────────

async function openFs() {
  const e = env();
  const api = await import('/static/re-api.js');
  api.clearCache();
  const mod = await import('/static/next/fs-register.js');
  const el = await mod.openRegisterFileSystemDialog();
  const body = el.querySelector('#wl-detail-body');
  const f = (key) => body.querySelector(`[data-fsr="${key}"]`);
  return { ...e, body, f, mod };
}

async function fillRequired(t) {
  set(t.f('slug'), 'new-fs');
  set(t.f('display_name'), 'New FS');
  set(t.f('local_mount_point'), '/srv/new');
  await tick();
}

const fsPost = (t) => t.calls.find((c) => c.method === 'POST' && /\/api\/filesystems\/?$/.test(c.url));

test('the register form shows the reach fields, per mode, all optional', async () => {
  const t = await openFs();
  assert.ok(t.f('reach_mode') && t.f('reach_host') && t.f('lab_no_egeria'));
  assert.equal(t.f('reach_mode').value, '');
  assert.equal(t.f('mount_kind'), null);
  assert.equal(t.f('copy_source'), null);
  choose(t.f('reach_mode'), 'mount');
  await tick();
  assert.ok(t.f('mount_kind') && !t.f('copy_source'));
  choose(t.f('reach_mode'), 'copy');
  await tick();
  assert.ok(t.f('copy_source') && t.f('copied_at') && !t.f('mount_kind'));
});

test('a blank reach record sends the registration body it always did', async () => {
  const t = await openFs();
  await fillRequired(t);
  t.body.querySelector('[data-act="fsr-register"]').click();
  await tick(60);
  const post = fsPost(t);
  assert.ok(post);
  for (const k of Object.keys(UNSET)) assert.ok(!(k in post.body), `${k} not sent`);
});

test('a recorded reach and the lab flag are sent', async () => {
  const t = await openFs();
  await fillRequired(t);
  choose(t.f('reach_mode'), 'copy');
  await tick();
  set(t.f('copy_source'), 'datahost-1:/srv/data');
  set(t.f('copied_at'), '2026-11-30T09:00:00Z');
  t.f('lab_no_egeria').checked = true;
  t.f('lab_no_egeria').dispatchEvent(new t.window.Event('change', { bubbles: true }));
  await tick();
  t.body.querySelector('[data-act="fsr-register"]').click();
  await tick(60);
  const post = fsPost(t);
  assert.equal(post.body.reach_mode, 'copy');
  assert.equal(post.body.copy_source, 'datahost-1:/srv/data');
  assert.equal(post.body.copied_at, '2026-11-30T09:00:00Z');
  assert.equal(post.body.lab_no_egeria, true);
});

test('an address in the host is refused before the press', async () => {
  const t = await openFs();
  await fillRequired(t);
  set(t.f('reach_host'), '192.0.2.10');
  await tick();
  assert.match(t.body.querySelector('[data-fsr-reach-cue]').textContent, /host name, not an IP address/);
  assert.equal(t.body.querySelector('[data-act="fsr-register"]').disabled, true);
  set(t.f('reach_host'), 'node-10');
  await tick();
  assert.equal(t.body.querySelector('[data-fsr-reach-cue]').textContent, '');
  assert.equal(t.body.querySelector('[data-act="fsr-register"]').disabled, false);
});

// ── Edit details… ───────────────────────────────────────────────────────────────────────────────────────────────────

async function dialog(kind, row) {
  const e = env();
  const rp = await import('/static/next/reach-provenance.js');
  const host = e.document.createElement('div');
  e.document.body.appendChild(host);
  host.innerHTML = rp.editDetailsHtml(kind, row);
  const saved = [];
  let cancelled = false;
  rp.bindEditDetails(host, kind, 'r1', row, { onSaved: (a, sent) => saved.push({ a, sent }), onCancel: () => { cancelled = true; } });
  const f = (key) => host.querySelector(`[data-ed="${key}"]`);
  return { ...e, host, f, saved, cancelledRef: () => cancelled };
}

const patches = (t) => t.calls.filter((c) => c.method === 'PATCH');

test('the file-system dialog is prefilled and says "not recorded" for an unset mode', async () => {
  const t = await dialog('filesystem', { description: 'old words', reach_host: 'datahost-1', lab_no_egeria: true });
  assert.equal(t.f('description').value, 'old words');
  assert.equal(t.f('reach_host').value, 'datahost-1');
  assert.equal(t.f('lab_no_egeria').checked, true);
  assert.equal(t.f('reach_mode').value, '');
  assert.equal(t.f('reach_mode').selectedOptions[0].textContent, 'not recorded');
});

test('Save PATCHes only the changed keys', async () => {
  const t = await dialog('filesystem', { description: 'old words', reach_host: 'datahost-1' });
  choose(t.f('reach_mode'), 'mount');
  await tick();
  assert.equal(t.host.querySelector('[data-ed-when="mount"]').hidden, false);
  choose(t.f('mount_kind'), 'sshfs');
  t.host.querySelector('[data-ed-save]').click();
  await tick(60);
  const p = patches(t);
  assert.equal(p.length, 1);
  assert.equal(p[0].url, '/api/filesystems/r1');
  assert.deepEqual(p[0].body, { reach_mode: 'mount', mount_kind: 'sshfs' });
  assert.equal(t.saved.length, 1);
});

test('an address is refused in the dialog before the press', async () => {
  const t = await dialog('filesystem', {});
  t.f('copy_source').value = '[2001:db8::1]:/srv';
  t.host.querySelector('[data-ed-save]').click();
  await tick(30);
  assert.equal(patches(t).length, 0);
  assert.match(text(t.host.querySelector('[data-ed-error]')), /source host must be a host name/);
});

test('nothing changed sends nothing; Cancel closes', async () => {
  const t = await dialog('filesystem', { description: 'same' });
  t.host.querySelector('[data-ed-save]').click();
  await tick(30);
  assert.equal(patches(t).length, 0);
  assert.ok(t.host.querySelector('[data-ed-nothing]'));
  t.host.querySelector('[data-ed-cancel]').click();
  assert.equal(t.cancelledRef(), true);
});

test('the database dialog edits the description only, and empty clears it', async () => {
  const t = await dialog('database', { description: 'orders' });
  assert.equal(t.f('reach_mode'), null);
  assert.equal(t.f('lab_no_egeria'), null);
  t.f('description').value = '';
  t.host.querySelector('[data-ed-save]').click();
  await tick(60);
  const p = patches(t);
  assert.equal(p.length, 1);
  assert.equal(p[0].url, '/api/databases/r1/description');
  assert.deepEqual(p[0].body, { description: '' });
});

test('a <script> description is prefilled as text', async () => {
  const t = await dialog('filesystem', { description: '</textarea><script>window.__pwned=1</script>' });
  assert.equal(t.host.querySelector('script'), null);
  assert.equal(t.f('description').value, '</textarea><script>window.__pwned=1</script>');
});

// ── the folder-survey card and the publish table ───────────────────────────────────────────────────────────────────

const REACH_RE = { state: 'lab', sentence: 'Lab: RE-led only; nothing is sent to Egeria', surveyor: 'Resource Explorer', why: '', decided: true };
const EXT = { run_id: 'w1', surveyed_at: '2026-11-30T10:00:00', led_by: 're', capped_words: '', report_sentence: 'surveyed by Resource Explorer',
  folders: { folders_with_files: 3, deepest_folder_depth: 2, largest_folders: [], depth_histogram: [] },
  owners: { distinct_owners: 2, distinct_groups: 1, world_readable_files: 0 }, modes: {},
  hashing: { off: true }, narratives_summary: {}, narratives: [], narratives_not_shown: 0, not_walked_by_name: {},
  rows: { kept: true, files: 3, runs_kept: 1, error: '' }, report_guid: '', published: false, publish: null };
const VIEW = (over = {}) => ({
  state: 'measured', reach: REACH_RE, leads: 'Resource Explorer', surveyor: 'Resource Explorer', surveyed_at: '2026-11-30T10:00:00',
  report_guid: '', published: false, publish: null, report_sentence: 'surveyed by Resource Explorer', detail_lines: [], limits: null,
  extensions: EXT, results: { measured: true, counts: { files: 3 }, times: {}, file_types: [], extensions: [], inaccessible: { count: 0, listed: [], requested: false } },
  ...over,
});

async function card(view) {
  const e = env();
  const fs = await import('/static/next/fs-survey.js');
  const host = e.document.createElement('div');
  host.innerHTML = fs.folderSurveyCardHtml(view);
  return host;
}

test('a lab file system draws its Egeria presses off, with the lab words', async () => {
  const off = await card(VIEW({ lab_no_egeria: true }));
  const publish = off.querySelector('[data-fs-act="publish"]');
  assert.ok(publish && publish.disabled);
  assert.equal(text(off.querySelector('[data-fs-lab]')), 'Lab: RE-led only; nothing is sent to Egeria · publishing is off');
  assert.equal((await card(VIEW())).querySelector('[data-fs-lab]'), null);
  assert.equal(off.querySelector('[data-fs-act="survey"]').disabled, false, 'the RE walk stays on');
  const on = await card(VIEW());
  assert.equal(on.querySelector('[data-fs-act="publish"]').disabled, false);
});

test('a card with no lab flag and no fidelity is byte-identical to one with them absent', async () => {
  const base = (await card(VIEW())).innerHTML;
  assert.equal((await card(VIEW({ lab_no_egeria: undefined, fidelity: undefined }))).innerHTML, base);
});

test('Owners and Groups say what a recorded copy or mount changes, only when the view carries it', async () => {
  const plain = await card(VIEW());
  assert.ok(!plain.textContent.includes('as seen through'));
  const labelled = await card(VIEW({ fidelity: { owner: 'as seen through sshfs: the mounting user', group: 'as seen through sshfs: the mounting user' } }));
  assert.match(labelled.textContent, /Owners\s*2 · as seen through sshfs: the mounting user/);
  assert.match(labelled.textContent, /Groups\s*1 · as seen through sshfs: the mounting user/);
});

test("a finding's fidelity shows under its Request action only when the server sends it", async () => {
  const e = env();
  const pt = await import('/static/next/stages/publish-table.js');
  const row = { locator: 'x', analysis: 'File Activity', measure: 'Cold Files', unit: 'files', value: 3, as_of: '', confidence: {},
    scope: '', publishable: true, request_action: { step: 'fs_activity', finding: 'fs_activity', run_id: 'r', count: 3, unit: 'files', key: 'k' } };
  const host = e.document.createElement('table');
  host.innerHTML = pt.rowHtml(row, true, 'filesystem');
  assert.equal(host.querySelector('[data-request-action-fidelity]'), null);
  host.innerHTML = pt.rowHtml({ ...row, request_action: { ...row.request_action, fidelity: ['as seen through nfs4: not measured for nfs4'] } }, true, 'filesystem');
  assert.equal(text(host.querySelector('[data-request-action-fidelity]')), 'as seen through nfs4: not measured for nfs4');
});
