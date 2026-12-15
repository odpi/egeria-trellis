/** The investigation page asks once what this caller may change (`rights` on the GET): a caller who may not sees the
 *  reason once, near the top, and the change controls disabled, not refused after the press. A refused close,
 *  suspend or reopen shows the server's own words. An admin or curator can set an owner; an ownerless
 *  investigation says who can give it one. */
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';
import { makeDomEnvironment, ensureLoaderRegistered } from './dom-harness.mjs';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const INDEX_HTML = fs.readFileSync(path.resolve(HERE, '../../resource_explorer/web/static/next/index.html'), 'utf8');
const tick = (ms = 60) => new Promise((r) => setTimeout(r, ms));
const text = (el) => el.textContent.replace(/\s+/g, ' ').trim();

const NOT_YOURS = 'Only the person who created this investigation, or a Portal admin or curator, can change it.';
const OWNERLESS = 'This investigation has no recorded owner, so only a Portal admin or curator can change it, or give it an owner.';

async function setUp({ rights, status = 'open', refuse = null, createdBy = 'owen', role = 'user', members = [], promoted = false, isMine = false } = {}) {
  const calls = [];
  const { document, window } = makeDomEnvironment();
  globalThis.fetch = async (url, opts = {}) => {
    const u = String(url);
    const ok = (b) => ({ ok: true, status: 200, json: async () => b });
    if (opts.method === 'POST' || opts.method === 'PUT') {
      calls.push([opts.method, u, opts.body ? JSON.parse(opts.body) : null]);
      if (refuse) return { ok: false, status: 403, statusText: 'Forbidden', json: async () => ({ detail: refuse }), text: async () => refuse };
      return ok({ slug: 'c360' });
    }
    if (u === '/api/journal/investigation/c360') return ok({ entries: [], suggested_to: [] });
    if (/feedback-state/.test(u)) return ok({ notes: [], to_send: 0 });
    if (/\/members$/.test(u)) return ok(members);
    if (/\/next-steps$/.test(u)) return ok({ steps: [], complete: true });
    if (/\/dispositions$/.test(u)) return ok({});
    if (/\/link-status$/.test(u)) return ok({});
    if (u === '/api/investigations/purposes') return ok({ purposes: [] });
    if (u === '/api/investigations/classifications') return ok({ classifications: [], bindings: [] });
    if (/^\/api\/investigations\/c360$/.test(u)) {
      return ok({ slug: 'c360', display_name: 'Customer 360', status, description: 'd', project_classification: 'StudyProject',
        purposes: [], visibility: 'shared', is_mine: isMine, created_by: createdBy, egeria_project_guid: promoted ? 'proj-guid' : null,
        egeria_project_qualified_name: promoted ? 'Project::Investigation::c360' : '',
        delete_stop: null, ...(rights === undefined ? {} : { rights }) });
    }
    return ok([]);
  };
  ensureLoaderRegistered();
  globalThis.location = window.location; globalThis.history = window.history;
  globalThis.getComputedStyle = window.getComputedStyle.bind(window);
  window.matchMedia = window.matchMedia || (() => ({ matches: true, addEventListener() {}, removeEventListener() {} }));
  window.history.replaceState(null, '', '/next');
  document.body.innerHTML = INDEX_HTML.match(/<body[^>]*>([\s\S]*)<\/body>/)[1].replace(/<script[\s\S]*?<\/script>/g, '');
  const api = await import('/static/re-api.js'); api.clearCache();
  const app = await import('/static/next/app.js');
  const inv = await import('/static/next/stages/investigation.js');
  app.state.stage = 'investigation'; app.state.me = { user_id: 'me', role }; app.state.investigations = [];
  inv.openInvestigationDetail('c360');
  await inv.renderInvestigation();
  await tick();
  return { document, calls, inv };
}

const q = (t, sel) => t.document.querySelector(sel);
const MEMBER = [{ entity_type: 'repo', entity_slug: 'crm' }];

test('a caller who may not change it sees the reason once and every change control disabled', async () => {
  const t = await setUp({ rights: { can_change: false, words: NOT_YOURS, can_set_owner: false, owner: 'owen' }, members: MEMBER });
  const notes = t.document.querySelectorAll('[data-inv-rights-note]');
  assert.equal(notes.length, 1, 'the reason is said once');
  assert.equal(text(notes[0]), NOT_YOURS);
  for (const sel of ['[data-act="inv-edit"]', '[data-act="inv-reclassify"]', '[data-act="inv-suspend"]', '[data-act="inv-close"]',
    '[data-act="inv-promote"]', '[data-act="inv-bind"]', '[data-act="inv-add-menu"]', '[data-remove-member]', '[data-disposition]']) {
    const c = q(t, sel);
    assert.ok(c, `${sel} is on the page`);
    assert.equal(c.disabled, true, `${sel} is disabled`);
  }
  assert.equal(q(t, '[data-act="inv-export-scope"]').disabled, false, 'reading and export stay');
  assert.equal(q(t, '[data-act="inv-set-owner"]'), null, 'set owner is an admin\'s');
});

test('a caller who may change it sees no note and nothing disabled by rights', async () => {
  const t = await setUp({ rights: { can_change: true, words: '', can_set_owner: false, owner: 'me' }, members: MEMBER });
  assert.equal(q(t, '[data-inv-rights-note]'), null);
  assert.equal(t.document.querySelectorAll('[data-rights-disabled]').length, 0);
  assert.equal(q(t, '[data-act="inv-close"]').disabled, false);
});

test('an older server with no rights: everything stays offered', async () => {
  const t = await setUp({ rights: undefined });
  assert.equal(q(t, '[data-inv-rights-note]'), null);
  assert.equal(q(t, '[data-act="inv-close"]').disabled, false);
});

for (const [act, status, verb] of [['inv-close', 'open', 'close'], ['inv-suspend', 'open', 'suspend'], ['inv-reopen', 'closed', 'reopen']]) {
  test(`a refused ${verb} shows the server's words on the button`, async () => {
    const t = await setUp({ rights: undefined, status, refuse: NOT_YOURS });
    if (act === 'inv-close') {
      const obs = new t.document.defaultView.MutationObserver(() => {
        t.document.querySelector('[data-confirm-yes]')?.click();
      });
      obs.observe(t.document.body, { childList: true, subtree: true });
    }
    q(t, `[data-act="${act}"]`).click();
    await tick(150);
    assert.deepEqual(t.calls.map((c) => c[1]), [`/api/investigations/c360/${verb}`]);
    const note = q(t, `[data-act="${act}"]`).nextElementSibling;
    assert.ok(note && note.hasAttribute('data-inline-note'), 'a note on the button');
    assert.equal(text(note), NOT_YOURS);
  });
}

test('an ownerless investigation tells a non-admin who can change it or give it an owner', async () => {
  const t = await setUp({ createdBy: '', rights: { can_change: false, words: OWNERLESS, can_set_owner: false, owner: '' } });
  assert.match(text(q(t, '[data-inv-rights-note]')), /Portal admin or curator can change it, or give it an owner/);
});

test('an admin sees Set owner on an ownerless investigation, and saving sends the owner', async () => {
  const t = await setUp({ createdBy: '', role: 'admin', rights: { can_change: true, words: '', can_set_owner: true, owner: '' } });
  assert.match(text(q(t, '[data-inv-rights-note]')), /no recorded owner\. You can give it one/);
  const btn = q(t, '[data-act="inv-set-owner"]');
  assert.equal(text(btn), 'Set owner…');
  btn.click();
  await tick();
  q(t, '#inv-owner-id').value = 'owen';
  q(t, '#inv-owner-save').click();
  await tick(150);
  assert.deepEqual(t.calls[0], ['PUT', '/api/investigations/c360/owner', { owner: 'owen' }]);
});

test('a refused set owner shows the server\'s words, and a blank owner is not sent', async () => {
  const t = await setUp({ role: 'admin', refuse: 'Only a Portal admin or curator can set an investigation\'s owner.',
    rights: { can_change: true, words: '', can_set_owner: true, owner: 'owen' } });
  assert.equal(text(q(t, '[data-act="inv-set-owner"]')), 'Change owner…');
  q(t, '[data-act="inv-set-owner"]').click();
  await tick();
  q(t, '#inv-owner-id').value = '  ';
  q(t, '#inv-owner-save').click();
  await tick();
  assert.equal(t.calls.length, 0);
  assert.equal(text(q(t, '#inv-owner-error')), 'Name the owner: a user id.');
  q(t, '#inv-owner-id').value = 'olive';
  q(t, '#inv-owner-save').click();
  await tick(150);
  assert.equal(text(q(t, '#inv-owner-error')), 'Only a Portal admin or curator can set an investigation\'s owner.');
});

const confirmAll = (t) => {
  const obs = new t.document.defaultView.MutationObserver(() => { t.document.querySelector('[data-confirm-yes]')?.click(); });
  obs.observe(t.document.body, { childList: true, subtree: true });
};

test('a promoted investigation: Unbind, Relink and Publish again are disabled too', async () => {
  const t = await setUp({ promoted: true, rights: { can_change: false, words: NOT_YOURS, can_delete: false, delete_words: 'x', can_set_owner: false, owner: 'owen' } });
  for (const sel of ['[data-act="inv-unbind"]', '[data-act="inv-relink"]', '[data-act="inv-sync"]']) {
    const c = q(t, sel);
    assert.ok(c, `${sel} is on the page`);
    assert.equal(c.disabled, true, `${sel} is disabled`);
  }
});

test('Delete follows its own rule: disabled with its words when this caller may not delete', async () => {
  const DEL = 'Only the person who created this investigation, or a Portal admin or curator, can delete it.';
  const t = await setUp({ isMine: true, rights: { can_change: true, words: '', can_delete: false, delete_words: DEL, can_set_owner: false, owner: 'owen' } });
  const b = q(t, '[data-act="inv-delete"]');
  assert.ok(b);
  assert.equal(b.disabled, true);
  assert.equal(b.title, DEL);
  const ok = await setUp({ isMine: true, rights: { can_change: true, words: '', can_delete: true, delete_words: '', can_set_owner: false, owner: 'me' } });
  assert.equal(q(ok, '[data-act="inv-delete"]').disabled, false);
});

test('a refused unbind shows the server\'s words on the button', async () => {
  const t = await setUp({ promoted: true, refuse: NOT_YOURS, rights: undefined });
  confirmAll(t);
  q(t, '[data-act="inv-unbind"]').click();
  await tick(150);
  assert.deepEqual(t.calls.map((c) => c[1]), ['/api/investigations/c360/egeria-project']);
  const note = q(t, '[data-act="inv-unbind"]').nextElementSibling;
  assert.ok(note && note.hasAttribute('data-inline-note'));
  assert.equal(text(note), NOT_YOURS);
});


// #1260 follow-up: seen on an ownerless investigation as a Portal guest. The note showed and Edit, Reclassify, Suspend
// and Close were greyed, but on the scope list each row's Remove, the "+ add…" and the Add form still LOOKED live (no
// disabled style, no reason). Every member-change control now looks disabled and carries the note's own words; none of
// them sends anything.
test('with can_change false, no live Remove or Add on the scope list: each greyed with the reason', async () => {
  const members = [{ entity_type: 'repo', entity_slug: 'crm' }, { entity_type: 'repo', entity_slug: 'erp' }];
  const t = await setUp({ rights: { can_change: false, words: OWNERLESS, can_set_owner: false, owner: '' }, createdBy: '',
    role: 'guest', members });
  const sent = [];
  const realFetch = globalThis.fetch;
  globalThis.fetch = async (url, opts = {}) => {
    if ((opts.method || 'GET') !== 'GET') sent.push([opts.method, String(url)]);
    return realFetch(url, opts);
  };
  const controls = [...t.document.querySelectorAll('[data-remove-member]'), ...t.document.querySelectorAll('[data-disposition]'),
    q(t, '[data-act="inv-add-menu"]'), q(t, '[data-act="inv-add-member"]'),
    q(t, '#inv-add-type'), q(t, '#inv-add-slug'), q(t, '#inv-add-rationale')];
  assert.equal(t.document.querySelectorAll('[data-remove-member]').length, 2, 'one Remove per row');
  for (const c of controls) {
    const name = c.dataset.removeMember || c.dataset.disposition || c.dataset.act || c.id;
    assert.equal(c.disabled, true, `${name} is disabled`);
    assert.equal(c.getAttribute('aria-disabled'), 'true', `${name} says so to a screen reader`);
    assert.match(c.className, /disabled:opacity-60/, `${name} looks disabled`);
    assert.equal(c.title, OWNERLESS, `${name} carries the reason`);
  }
  for (const b of t.document.querySelectorAll('[data-remove-member]')) b.click();
  q(t, '[data-act="inv-add-member"]').click();
  q(t, '[data-act="inv-add-menu"]').click();
  await tick();
  assert.deepEqual(sent, [], 'nothing is sent');
  assert.equal(q(t, '[data-add-menu]'), null, 'the add menu does not open');
  globalThis.fetch = realFetch;
});
