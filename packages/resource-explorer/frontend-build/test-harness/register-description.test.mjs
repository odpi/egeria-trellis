/** Behavior: an optional Description on the register panels (file system and database), and one read-only line in
 *  the resource header that shows the stored description (FS register description brief 5c2236d9 + Addendum 1).
 *
 *  Real fs-register.js, db-register.js, app.js and re-api.js against a jsdom DOM; only fetch is stubbed.
 *
 *  - each panel renders a Description field; a typed description is in the registration body (the file system's
 *    local and S3 bodies, the database's body); an empty one sends '';
 *  - HTML typed into it is escaped when the form re-renders;
 *  - on the database panel, typing a description after a passed connection test keeps Register available;
 *  - the header shows a file system's or a database's stored description, escaped, and nothing when it is empty; a
 *    repository's header is unchanged.
 *  Credentials in database bodies are obvious placeholders only.
 */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { makeDomEnvironment, ensureLoaderRegistered } from './dom-harness.mjs';

const tick = (ms = 30) => new Promise((r) => setTimeout(r, ms));
const PLACEHOLDER_USER = 'test-placeholder-user';
const PLACEHOLDER_PW = 'test-placeholder-not-a-password';
const HTML = '<img src=x onerror="window.__pwned=1">copy of <b>host</b>:/data';

function backend() {
  const calls = [];
  globalThis.fetch = async (url, options = {}) => {
    const u = String(url);
    const method = (options.method || 'GET').toUpperCase();
    const body = options.body ? JSON.parse(options.body) : null;
    calls.push({ method, url: u, body });
    const ok = (b) => ({ ok: true, status: 200, json: async () => b });
    if (/\/reach-mechanisms$/.test(u)) return ok({ mechanisms: [{ name: 's3' }], skipped: {}, secrets_store_configured: true });
    if (/\/check-reach$/.test(u)) return ok({ reachable: true, sentence: 'reachable' });
    if (method === 'POST' && u === '/api/filesystems/check-mount') return ok({ state: 'readable' });
    if (method === 'POST' && /\/api\/filesystems\/?$/.test(u)) {
      return ok({ slug: body.slug, display_name: body.display_name, local_mount_point: body.local_mount_point || '',
        canonical_mount_point: '', description: body.description, status: 'active' });
    }
    if (method === 'POST' && u === '/api/databases/_test-connection') return ok({ status: 'ok', sentence: 'Connected to x' });
    if (method === 'POST' && u === '/api/databases/register') return ok({ slug: body.slug, display_name: body.display_name });
    const reg = u.match(/^\/api\/databases\/([^/]+)\/registration$/);
    if (method === 'GET' && reg) return ok({ slug: reg[1], registered_at: new Date().toISOString(), registered_by: 'dan' });
    if (method === 'GET' && u === '/api/db-servers/') return ok([]);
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

// ── the file-system panel ────────────────────────────────────────────────────────────────────────────────────────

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

async function fsRegister(t, { s3 = false, description = null } = {}) {
  if (s3) choose(t.f('protocol'), 's3');
  set(t.f('slug'), 'my-data');
  set(t.f('display_name'), 'My data');
  if (description !== null) set(t.f('description'), description);
  if (s3) set(t.f('bucket'), 'datalake');
  else {
    set(t.f('local_mount_point'), '/mnt/mydata');
    choose(t.f('local_mount_point'), '/mnt/mydata');
  }
  await tick();
  t.body.querySelector('[data-act="fsr-register"]').click();
  await tick(120);
  const post = t.calls.find((c) => c.method === 'POST' && /\/api\/filesystems\/?$/.test(c.url));
  assert.ok(post, 'the registration was posted');
  return post.body;
}

test('the file-system Description field renders after Display name and starts empty', async () => {
  const t = await openFs();
  const inputs = [...t.body.querySelectorAll('[data-fsr]')].map((i) => i.dataset.fsr);
  assert.equal(inputs.indexOf('description'), inputs.indexOf('display_name') + 1, 'right after Display name');
  assert.equal(t.f('description').value, '');
  assert.match(t.f('description').getAttribute('placeholder'), /^What this is and how it reaches this machine/);
  assert.match(t.f('description').getAttribute('placeholder'), /<host>:<path>/, 'the hint is shown literally');
});

test('a typed description is sent in the local registration body', async () => {
  const body = await fsRegister(await openFs(), { description: 'copy of nas:/data, rsync 2026-11-30' });
  assert.equal(body.description, 'copy of nas:/data, rsync 2026-11-30');
  assert.equal(body.local_mount_point, '/mnt/mydata');
});

test('a typed description is sent in the S3 registration body', async () => {
  const body = await fsRegister(await openFs(), { s3: true, description: 'the public lake' });
  assert.equal(body.description, 'the public lake');
  assert.equal(body.protocol, 's3');
  assert.equal(body.bucket, 'datalake');
});

test("an empty file-system description sends ''", async () => {
  assert.equal((await fsRegister(await openFs())).description, '');
  assert.equal((await fsRegister(await openFs(), { s3: true })).description, '');
});

test('HTML typed into the file-system description is escaped when the form re-renders', async () => {
  const t = await openFs();
  set(t.f('description'), HTML);
  choose(t.f('protocol'), 's3');                 // re-renders the whole form from memory
  assert.equal(t.f('description').value, HTML, 'the value survives the re-render as text');
  assert.equal(t.body.querySelector('img'), null, 'no element is injected');
  assert.equal(t.body.querySelector('b'), null);
  assert.equal(t.window.__pwned, undefined);
});

// ── the database panel ───────────────────────────────────────────────────────────────────────────────────────────

async function openDb() {
  const e = env();
  const api = await import('/static/re-api.js');
  api.clearCache();
  const app = await import('/static/next/app.js');
  (await import('/static/next/db-register.js')).resetRegisterOneDatabase();
  app.state.resourceType = 'db';
  app.state.databases = [];
  app.state.databasesLoaded = true;
  app.state.groups = [];
  app.state.me = { user_id: 'dan' };
  const side = e.document.createElement('div');
  side.id = 'sidebar';
  e.document.body.appendChild(side);
  app.renderSidebar();
  e.document.querySelector('#sidebar [data-act="find-repos"]').click();
  await tick();
  const dlg = e.document.getElementById('wl-detail');
  dlg.querySelector('[data-act="register-db"]').click();
  await tick();
  const f = (key) => dlg.querySelector(`[data-rdb="${key}"]`);
  return { ...e, dlg, f };
}

async function dbFillAndTest(t, description = null) {
  set(t.f('slug'), 'appdb'); set(t.f('display_name'), 'App DB'); set(t.f('host'), 'pg.example.invalid');
  set(t.f('port'), '5999'); set(t.f('database_name'), 'appdb');
  set(t.f('db_user'), PLACEHOLDER_USER); set(t.f('db_password'), PLACEHOLDER_PW);
  if (description !== null) set(t.f('description'), description);
  t.dlg.querySelector('[data-act="rdb-test"]').click();
  await tick();
}

async function dbRegister(t) {
  t.dlg.querySelector('[data-act="rdb-register"]').click();
  await tick(60);
  const post = t.calls.find((c) => c.url === '/api/databases/register');
  assert.ok(post, 'the registration was posted');
  return post.body;
}

test('the database Description field renders after the main fields and starts empty', async () => {
  const t = await openDb();
  const inputs = [...t.dlg.querySelectorAll('[data-rdb]')].map((i) => i.dataset.rdb);
  assert.ok(inputs.includes('description'));
  assert.ok(inputs.indexOf('description') > inputs.indexOf('display_name'), 'after Display name');
  assert.ok(inputs.indexOf('description') < inputs.indexOf('db_user'), 'before the credential');
  assert.equal(t.f('description').value, '');
  assert.equal(t.f('description').getAttribute('placeholder'), 'What this database is and where it lives');
});

test('a typed database description is sent in the registration body', async () => {
  const t = await openDb();
  await dbFillAndTest(t, 'orders for the shop, read replica');
  assert.equal((await dbRegister(t)).description, 'orders for the shop, read replica');
});

test("an empty database description sends ''", async () => {
  const t = await openDb();
  await dbFillAndTest(t);
  assert.equal((await dbRegister(t)).description, '');
});

test('typing a database description after a passed test keeps Register available', async () => {
  const t = await openDb();
  await dbFillAndTest(t);
  assert.equal(t.dlg.querySelector('[data-act="rdb-register"]').disabled, false, 'the test passed');
  set(t.f('description'), 'added after the test');
  assert.equal(t.dlg.querySelector('[data-act="rdb-register"]').disabled, false, 'a description needs no re-test');
  assert.equal((await dbRegister(t)).description, 'added after the test');
});

test('HTML typed into the database description is escaped when the form re-renders', async () => {
  const t = await openDb();
  set(t.f('description'), HTML);
  t.dlg.querySelector('[data-act="rdb-toggle-egeria"]').click();      // re-renders the form from memory
  await tick();
  assert.equal(t.f('description').value, HTML, 'the value survives the re-render as text');
  assert.equal(t.dlg.querySelector('img'), null, 'no element is injected');
  assert.equal(t.window.__pwned, undefined);
});

// ── the resource header ──────────────────────────────────────────────────────────────────────────────────────────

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

for (const kind of ['filesystem', 'db']) {
  test(`the ${kind} header shows the stored description, escaped, and nothing when it is empty`, async () => {
    const shown = await header(kind, { description: `${HTML}\nsecond line` });
    const line = shown.querySelector('[data-resource-description]');
    assert.ok(line, 'one read-only line');
    assert.equal(line.textContent, `${HTML}\nsecond line`, 'the stored text, as text');
    assert.equal(shown.querySelector('img'), null, 'no element is injected');
    assert.equal(shown.querySelector('b'), null);
    assert.equal(shown.querySelector('[data-fs-description]'), null, 'one attribute for both types');
    const empty = await header(kind, { description: '' });
    assert.equal(empty.querySelector('[data-resource-description]'), null);
    const absent = await header(kind, {});
    assert.equal(absent.querySelector('[data-resource-description]'), null);
  });
}

// #1140 CI: an empty description must add ZERO bytes to the header, so the byte-identity pins elsewhere
// (curate-tabs-repo, understanding-single) still hold. The header with a description, minus exactly its one line, must
// equal the header with an empty one, byte for byte; and empty and absent must be identical.
for (const kind of ['filesystem', 'db', 'repo']) {
  test(`an empty ${kind} description adds no bytes to the header`, async () => {
    const empty = (await header(kind, { description: '' })).innerHTML;
    const absent = (await header(kind, {})).innerHTML;
    assert.equal(empty, absent);
    const withIt = (await header(kind, { description: 'D' })).innerHTML;
    // innerHTML serialises the bare attribute as data-resource-description=""
    const line = '\n    <div data-resource-description="" class="mt-s1 max-w-[70ch] whitespace-pre-line text-caveat text-ink-muted">D</div>';
    if (kind === 'repo') assert.equal(withIt, empty, 'the repository header never draws it');
    else {
      assert.ok(withIt.includes(line), 'the line, with its own newline and indent');
      assert.equal(withIt.replace(line, ''), empty, 'without it the header is byte-identical');
    }
  });
}

test('a repository header with a description is unchanged', async () => {
  const withIt = await header('repo', { description: 'a GitHub description' });
  const without = await header('repo', {});
  assert.equal(withIt.querySelector('[data-resource-description]'), null);
  assert.equal(withIt.innerHTML, without.innerHTML);
});
