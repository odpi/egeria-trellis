/** Opening an open investigation from the list makes it the current one, so the left panel, chat and its journal follow.
 *  And the top bar says whether its Egeria Project exists. */
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';
import { makeDomEnvironment, ensureLoaderRegistered } from './dom-harness.mjs';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const INDEX_HTML = fs.readFileSync(path.resolve(HERE, '../../resource_explorer/web/static/next/index.html'), 'utf8');
const tick = (ms = 80) => new Promise((r) => setTimeout(r, ms));
const WORDS = 'Egeria Project not created yet: Publish to Egeria creates it';
const row = (slug, extra = {}) => ({ slug, display_name: slug, status: 'open', description: '', purposes: [], visibility: 'shared',
  project_classification: 'StudyProject', egeria_binding: 'egeria', egeria_project_guid: '', egeria_project_words: WORDS, ...extra });
const ROWS = [row('one'), row('two', { egeria_project_guid: 'g', egeria_project_words: undefined }), row('shut', { status: 'closed' }),
  row('here', { egeria_binding: 'local', egeria_project_words: undefined }),
  row('gone', { egeria_project_words: undefined, egeria_context: { status: 'unbound' } })];

async function setUp({ current = '', broken = '' } = {}) {
  const { document, window } = makeDomEnvironment();
  window.localStorage.clear();
  globalThis.fetch = async (url) => {
    const u = String(url);
    const ok = (b) => ({ ok: true, status: 200, json: async () => b });
    if (/\/members$/.test(u)) return ok([]);
    if (/\/next-steps$/.test(u)) return ok({ steps: [], complete: true });
    if (u === '/api/investigations/purposes') return ok({ purposes: [] });
    if (u === '/api/investigations/classifications') return ok({ classifications: [], bindings: [] });
    if (/^\/api\/investigations\/\?/.test(u)) return ok(ROWS);
    const m = u.match(/^\/api\/investigations\/([^/?]+)$/);
    if (m && m[1] === broken) return { ok: false, status: 404, statusText: 'Not Found', json: async () => ({ detail: 'not found' }) };
    if (m) return ok(ROWS.find((r) => r.slug === m[1]));
    return ok({});
  };
  ensureLoaderRegistered();
  globalThis.location = window.location; globalThis.history = window.history;
  globalThis.getComputedStyle = window.getComputedStyle.bind(window);
  window.matchMedia = window.matchMedia || (() => ({ matches: true, addEventListener() {}, removeEventListener() {} }));
  window.history.replaceState(null, '', '/next');
  document.body.innerHTML = INDEX_HTML.match(/<body[^>]*>([\s\S]*)<\/body>/)[1].replace(/<script[\s\S]*?<\/script>/g, '');
  const api = await import('/static/re-api.js'); api.clearCache();
  const { state, setInvestigation } = await import('/static/next/app.js');
  const inv = await import('/static/next/stages/investigation.js');
  Object.assign(state, { stage: 'investigation', me: { user_id: 'me' }, investigations: ROWS, investigation: current, workingSet: new Set() });
  inv.openInvestigationDetail(null);
  await inv.renderInvestigation();
  await tick();
  const open = async (slug) => { document.querySelector(`[data-open-inv="${slug}"]`).click(); await tick(); };
  return { document, state, open, inv, setInvestigation, scope: () => document.getElementById('investigation-scope').textContent };
}

test('opening an open investigation from the list makes it the current one', async () => {
  const t = await setUp({ current: 'two' });
  await t.open('one');
  assert.equal(t.state.investigation, 'one');
  const button = t.document.querySelector('[data-act="inv-make-current"]');
  assert.equal(button.textContent.trim(), 'Current investigation');
  assert.equal(button.disabled, true);
});

test('a closed one, and one that cannot be loaded, are only looked at', async () => {
  const closed = await setUp({ current: 'two' });
  await closed.open('shut');
  assert.equal(closed.state.investigation, 'two');
  assert.equal(closed.document.querySelector('[data-act="inv-make-current"]').disabled, false);
  const broken = await setUp({ current: 'two', broken: 'one' });
  await broken.open('one');
  assert.equal(broken.state.investigation, 'two');
});

test('another investigation chosen in the left panel afterwards stays chosen', async () => {
  const t = await setUp();
  await t.open('one');
  await t.setInvestigation('two');
  await t.inv.renderInvestigation();
  await tick();
  assert.equal(t.state.investigation, 'two');
});

test('the top bar says whether the Egeria Project exists', async () => {
  const t = await setUp();
  const said = {};
  for (const slug of ['one', 'two', 'here', 'gone']) { await t.setInvestigation(slug); said[slug] = t.scope(); }
  assert.deepEqual(said, { one: '· Egeria Project not created yet', two: '· bound to Egeria Project', here: '· ad hoc', gone: '· unbound by reset' });
});
