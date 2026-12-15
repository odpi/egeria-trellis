/** Behaviour: every control that sets a disposition offers an optional reason, and the history says it. SYNTHETIC data.
 *  - the picker sends what is typed in its reason box, and never stops a first choice to ask;
 *  - reversing using/abandoned/ignored asks, and a blank answer is accepted;
 *  - in lists one press saves: inside an investigation and in discovery results "add a reason" follows, and goes to the
 *    decision that press recorded; bulk marking sends what its reason box holds with each;
 *  - the reason goes in the body, never in the address;
 *  - a history line shows the reason escaped, which absence it is when there is none, and the investigation it was made in. */
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { test } from 'node:test';
import { makeDomEnvironment, ensureLoaderRegistered } from './dom-harness.mjs';

const INDEX_HTML = fs.readFileSync(new URL('../../resource_explorer/web/static/next/index.html', import.meta.url), 'utf8');
const tick = (ms = 60) => new Promise((r) => setTimeout(r, ms));

async function setUp({ refuse = null } = {}) {
  const { document, window } = makeDomEnvironment();
  const posts = [];
  globalThis.fetch = async (url, opts = {}) => {
    const u = String(url);
    const ok = (b) => ({ ok: true, status: 200, json: async () => b });
    if ((opts.method || 'GET') !== 'GET') {
      posts.push({ url: u, body: opts.body ? JSON.parse(opts.body) : null });
      if (refuse && refuse.test(u)) return { ok: false, status: 400, statusText: 'Bad', json: async () => ({ detail: 'too long' }), text: async () => 'too long' };
      const id = `d${posts.length}`;
      return { ...ok({ decision_id: id }), headers: { get: (h) => (h === 'X-RE-Decision' ? id : null) } };
    }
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

async function investigation(opts) {
  const t = await setUp(opts);
  const inv = await import('/static/next/stages/investigation.js');
  t.app.state.stage = 'investigation'; t.app.state.me = { user_id: 'me', role: 'user' }; t.app.state.investigations = [];
  inv.openInvestigationDetail('c360');
  await inv.renderInvestigation();
  await tick();
  const sel = t.document.querySelector('select[data-disposition]');
  const choose = async (value) => { sel.value = value; sel.dispatchEvent(new t.window.Event('change', { bubbles: true })); await tick(); };
  return { ...t, sel, choose };
}

async function answer(t, value) {
  t.document.querySelector('[data-prompt-input]').value = value;
  t.document.querySelector('[data-prompt-yes]').click();
  await tick();
}

test('inside an investigation one press saves, and a reason added after goes to that decision, in the body', async () => {
  const t = await investigation();
  await t.choose('using');
  assert.equal(t.document.querySelector('[data-prompt-dialog]'), null, 'nothing stands between the press and the save');
  assert.match(dispositionPosts(t)[0].url, /\/dispositions\/repo\/crm\?disposition=using$/);
  t.document.querySelector('button[data-add-reason]').click();
  await tick();
  await answer(t, ' holds the customers ');
  assert.deepEqual(t.posts.at(-1), { url: '/api/v1/decisions/d1/reason', body: { reason: 'holds the customers' } });
  assert.equal(t.document.querySelector('button[data-add-reason]'), null, 'once');
});

test('the next choice replaces the offer, and one left blank sends nothing', async () => {
  const t = await investigation();
  await t.choose('using');
  await t.choose('abandoned');
  const offers = t.document.querySelectorAll('button[data-add-reason]');
  assert.deepEqual([...offers].map((b) => b.dataset.addReason), ['d2']);
  offers[0].click();
  await tick();
  await answer(t, '   ');
  assert.equal(t.posts.length, 2);
  assert.ok(t.document.querySelector('button[data-add-reason]'), 'still offered');
});

test('a refused late reason says that the choice is saved', async () => {
  const t = await investigation({ refuse: /\/reason$/ });
  await t.choose('using');
  t.document.querySelector('button[data-add-reason]').click();
  await tick();
  await answer(t, 'x');
  assert.match(t.document.body.textContent, /the choice is saved; the reason was not added: too long/);
  assert.equal(t.sel.value, 'using');
});

test('a choice that is not saved puts the old one back and offers no reason', async () => {
  const t = await investigation({ refuse: /\/dispositions\// });
  const before = t.sel.value;
  await t.choose('abandoned');
  assert.equal(t.sel.value, before);
  assert.equal(t.document.querySelector('button[data-add-reason]'), null);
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

test('bulk marking in the resource list: one press, with what its reason box holds, kept through a redraw', async () => {
  const t = await setUp();
  const { state } = t.app;
  state.resourceType = 'filesystem';
  state.filesystems = [{ slug: 'a', display_name: 'a', disposition: 'undecided' }, { slug: 'b', display_name: 'b', disposition: 'undecided' }];
  state.selectMode = true;
  state.selected = new Set(['a']);
  t.app.renderSidebar();
  const box = () => t.document.querySelector('[data-bulk-reason]');
  box().value = ' same shelf ';
  box().dispatchEvent(new t.window.Event('input', { bubbles: true }));
  state.selected.add('b');
  t.app.renderSidebar();
  assert.equal(box().value, ' same shelf ', 'ticking another row does not lose it');
  const sel = t.document.querySelector('[data-act="sel-disposition"]');
  sel.value = 'tracking';
  sel.dispatchEvent(new t.window.Event('change', { bubbles: true }));
  await tick();
  assert.equal(t.document.querySelector('[data-prompt-dialog]'), null);
  assert.deepEqual(dispositionPosts(t).map((p) => [p.url.split('/').pop(), p.body.disposition, p.body.reason]),
    [['a', 'tracking', 'same shelf'], ['b', 'tracking', 'same shelf']]);
  assert.equal(box()?.value ?? '', '', 'and the next marking starts blank');
});

test('a work list and the discovery results save in one press too', () => {
  const src = (f) => fs.readFileSync(new URL(`../../resource_explorer/web/static/next/${f}`, import.meta.url), 'utf8');
  const body = (file, start) => { const s = src(file); const at = s.indexOf(start); assert.ok(at > 0, start); return s.slice(at, s.indexOf('\n}\n', at)); };
  for (const [file, start] of [['worklist.js', 'async function bulkDisposition('], ['discovery-import.js', 'async function setRowDisposition(']]) {
    assert.doesNotMatch(body(file, start), /inPagePrompt|askLateReason/, file);
  }
  assert.match(src('worklist.js'), /id="wl-disposition-reason"/);
  assert.match(body('discovery-import.js', 'async function addRowReason('), /askLateReason\(\{ decisionId/);
});
