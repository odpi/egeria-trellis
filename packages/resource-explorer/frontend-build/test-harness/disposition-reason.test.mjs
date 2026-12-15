/** Behaviour: every control that sets a disposition offers an optional reason, and the history says it. SYNTHETIC data.
 *  - the picker sends what is typed in its reason box, and never stops a first choice to ask;
 *  - reversing using/abandoned/ignored asks, and a blank answer is accepted;
 *  - inside an investigation the control asks; cancelling changes nothing and puts the old choice back; the reason goes
 *    in the body, never in the address;
 *  - a history line shows the reason escaped, which absence it is when there is none, and the investigation it was made in. */
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { test } from 'node:test';
import { makeDomEnvironment, ensureLoaderRegistered } from './dom-harness.mjs';

const INDEX_HTML = fs.readFileSync(new URL('../../resource_explorer/web/static/next/index.html', import.meta.url), 'utf8');
const tick = (ms = 60) => new Promise((r) => setTimeout(r, ms));

async function setUp() {
  const { document, window } = makeDomEnvironment();
  const posts = [];
  globalThis.fetch = async (url, opts = {}) => {
    const u = String(url);
    const ok = (b) => ({ ok: true, status: 200, json: async () => b });
    if ((opts.method || 'GET') !== 'GET') { posts.push({ url: u, body: opts.body ? JSON.parse(opts.body) : null }); return ok({}); }
    if (u === '/api/journal/investigation/c360') return ok({ entries: [], suggested_to: [] });
    if (/feedback-state/.test(u)) return ok({ notes: [], to_send: 0 });
    if (/\/members$/.test(u)) return ok([{ entity_type: 'repo', entity_slug: 'crm' }]);
    if (/\/next-steps$/.test(u)) return ok({ steps: [], complete: true });
    if (/\/dispositions$/.test(u)) return ok({ 'repo/crm': 'tracking', 'repo:crm': 'tracking' });
    if (/\/link-status$/.test(u)) return ok({});
    if (u === '/api/investigations/purposes') return ok({ purposes: [] });
    if (u === '/api/investigations/classifications') return ok({ classifications: [], bindings: [] });
    if (/^\/api\/investigations\/c360$/.test(u)) {
      return ok({ slug: 'c360', display_name: 'Customer 360', status: 'open', description: 'd', project_classification: 'StudyProject',
        purposes: [], visibility: 'shared', is_mine: true, created_by: 'me', egeria_project_guid: null,
        egeria_project_qualified_name: '', delete_stop: null, rights: { can_change: true, words: '', can_set_owner: false, owner: 'me' } });
    }
    return ok([]);
  };
  ensureLoaderRegistered();
  globalThis.CSS = globalThis.CSS || { escape: (x) => String(x).replace(/[^\w-]/g, (c) => `\\${c}`) };
  globalThis.location = window.location; globalThis.history = window.history;
  globalThis.getComputedStyle = window.getComputedStyle.bind(window);
  window.matchMedia = window.matchMedia || (() => ({ matches: true, addEventListener() {}, removeEventListener() {} }));
  window.history.replaceState(null, '', '/next');
  document.body.innerHTML = INDEX_HTML.match(/<body[^>]*>([\s\S]*)<\/body>/)[1].replace(/<script[\s\S]*?<\/script>/g, '');
  const api = await import('/static/re-api.js'); api.clearCache();
  const app = await import('/static/next/app.js');
  return { document, window, posts, app };
}

const dispositionPosts = (t) => t.posts.filter((p) => /disposition/.test(p.url));

async function picker(current) {
  const t = await setUp();
  t.app.state.openData = [{ slug: 'rain', title: 'Rain', disposition: current }];
  const slot = t.document.createElement('div');
  t.document.body.appendChild(slot);
  t.app.mountOpenDataDisposition(slot, 'rain');
  return { ...t, slot };
}

test('the picker sends the typed reason, and a first choice with none is never stopped', async () => {
  const t = await picker('undecided');
  const box = t.slot.querySelector('[data-disp-reason]');
  assert.equal(box.getAttribute('aria-label'), 'Reason (optional)');
  assert.equal(box.getAttribute('maxlength'), null, 'a long reason is refused with words, never cut short');
  box.value = '  it feeds the forecast ';
  t.slot.querySelector('[data-disp="investigating"]').click();
  await tick();
  assert.deepEqual(dispositionPosts(t).map((p) => [p.body.disposition, p.body.reason]), [['investigating', 'it feeds the forecast']]);

  const u = await picker('undecided');
  u.slot.querySelector('[data-disp="tracking"]').click();
  await tick();
  assert.deepEqual(dispositionPosts(u).map((p) => [p.body.disposition, p.body.reason || '']), [['tracking', '']]);
});

test('a reversal asks why, and a blank answer is accepted', async () => {
  const t = await picker('using');
  t.slot.querySelector('[data-disp="abandoned"]').click();
  await tick();
  assert.equal(dispositionPosts(t).length, 0, 'it asks first');
  assert.match(t.document.body.textContent, /why\? \(optional\)/);
  const record = [...t.document.querySelectorAll('button')].find((b) => b.textContent.trim() === 'record');
  record.click();
  await tick();
  assert.deepEqual(dispositionPosts(t).map((p) => [p.body.disposition, p.body.reason || '']), [['abandoned', '']]);
});

async function investigation() {
  const t = await setUp();
  const inv = await import('/static/next/stages/investigation.js');
  t.app.state.stage = 'investigation'; t.app.state.me = { user_id: 'me', role: 'user' }; t.app.state.investigations = [];
  inv.openInvestigationDetail('c360');
  await inv.renderInvestigation();
  await tick();
  const sel = t.document.querySelector('select[data-disposition]');
  const choose = async (value) => { sel.value = value; sel.dispatchEvent(new t.window.Event('change', { bubbles: true })); await tick(); };
  return { ...t, sel, choose };
}

test('inside an investigation the reason goes in the body, not in the address', async () => {
  const t = await investigation();
  await t.choose('using');
  assert.equal(dispositionPosts(t).length, 0, 'it asks first');
  t.document.querySelector('[data-prompt-input]').value = 'holds the customers';
  t.document.querySelector('[data-prompt-yes]').click();
  await tick();
  const [post] = dispositionPosts(t);
  assert.deepEqual(post.body, { reason: 'holds the customers' });
  assert.match(post.url, /\/dispositions\/repo\/crm\?disposition=using$/);
});

test('cancelling the question inside an investigation changes nothing and puts the choice back', async () => {
  const t = await investigation();
  const before = t.sel.value;
  await t.choose('abandoned');
  t.document.querySelector('[data-prompt-no]').click();
  await tick();
  assert.equal(dispositionPosts(t).length, 0);
  assert.equal(t.sel.value, before);
});

test('a history line shows the reason escaped, or which absence it is, and the investigation', async () => {
  await setUp();
  const { verdictLineHtml } = await import('/static/next/format.js');
  const esc = (s) => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  const line = (r) => verdictLineHtml({ disposition: 'using', decided_at: '2026-12-01T00:00:00Z', ...r }, esc);
  const typed = line({ reason: '<img src=x onerror=alert(1)>', reason_words: '<img src=x onerror=alert(1)>' });
  assert.ok(!typed.includes('<img') && typed.includes('&lt;img'));
  assert.match(line({ reason: '', reason_words: 'no reason given' }), / · no reason given/);
  assert.match(line({ reason: '', reason_words: 'reason not shown to you' }), / · reason not shown to you/);
  const inside = line({ investigation: 'c360', investigation_name: '<b>360</b>', reason: 'r' });
  assert.ok(inside.includes('in investigation &lt;b&gt;360&lt;/b&gt;'));
});

test('the two bulk controls and the discovery list ask the same optional question', () => {
  const src = (f) => fs.readFileSync(new URL(`../../resource_explorer/web/static/next/${f}`, import.meta.url), 'utf8');
  for (const [file, start] of [['app.js', 'async function bulkDisposition('], ['worklist.js', 'async function bulkDisposition('],
    ['discovery-import.js', 'async function setRowDisposition(']]) {
    const s = src(file);
    const at = s.indexOf(start);
    assert.ok(at > 0, `${file}: ${start}`);
    const body = s.slice(at, at + 2500);
    assert.match(body, /inPagePrompt\(\{/, file);
    assert.match(body, /Reason \(optional\)/i, file);
    assert.match(body, /=== null\) (return|\{)/, `${file}: cancel marks nothing`);
  }
});
