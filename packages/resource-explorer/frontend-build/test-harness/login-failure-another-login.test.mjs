/** A run the database refused the login for: the row says who and why, and offers another login, for one run or saved
 *  for this database. Real app.js; only fetch is stubbed. The fake password must reach a request body and nothing else. */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { makeDomEnvironment, ensureLoaderRegistered } from './dom-harness.mjs';

const PW = 'test-password-not-real';
const { document, window } = makeDomEnvironment();
ensureLoaderRegistered();
globalThis.location = window.location;
globalThis.getComputedStyle = window.getComputedStyle.bind(window);
const app = await import('/static/next/app.js');
const cred = await import('/static/next/credential-change.js');
const ns = await import('/static/next/stages/native-surveys.js');
const text = (el) => el.textContent.replace(/\s+/g, ' ').trim();
const tick = (ms = 30) => new Promise((r) => setTimeout(r, ms));
const WORDS = 'could not log in as erin: the user or password was not accepted';
const ROW = (over = {}) => ({ analysis_id: 'schema_inventory', name: 'Schema', runnable: true, uses_credential: 'stored', questions: [],
  last_run_at: '2026-12-22T10:00:00Z', last_run_status: 'error', cost: null, ...over });
const draw = (html) => { const d = document.createElement('div'); d.innerHTML = html; document.body.appendChild(d); return d; };
const fetchWith = (status, body) => { const calls = [];
  globalThis.fetch = async (url, o = {}) => { calls.push({ url: String(url), method: o.method || 'GET', body: o.body ? JSON.parse(o.body) : null });
    return { ok: status < 400, status, statusText: 'x', json: async () => body }; };
  return calls; };
const open = (opts) => { app.state.databases = [{ slug: 'shop', db_user: 'erin' }];
  app.openAnalysisOverrideDialog(ROW(), 'shop', opts.onGo || (() => {}), opts); return document.getElementById('wl-detail'); };
const type = (d, user = 'dana') => { d.querySelector('[data-run-override-user]').value = user; d.querySelector('[data-run-override-password]').value = PW; };

test('the row says who could not log in and why, with the way to another login, and no raw error beside it', () => {
  app.state.selectedSlug = 'shop';
  app.state.analysisRunFailures.set('shop|schema_inventory', 'Failed — FATAL: password authentication failed');
  const d = draw(app.analysisIndexRowHtml(ROW({ last_run_login_failure: { user: 'erin', words: WORDS } })));
  assert.match(text(d), new RegExp(`Failed — ${WORDS} · use another login…`));
  assert.ok(d.querySelector('[data-analysis-login="schema_inventory"]'));
  assert.equal(d.querySelector('[data-analysis-run-failed]'), null);
  const other = draw(app.analysisIndexRowHtml(ROW()));
  assert.equal(other.querySelector('[data-analysis-login]'), null);
  assert.ok(other.querySelector('[data-analysis-run-failed]'), 'any other failure reads as before');
  app.state.analysisRunFailures.clear();
});

test('without a refused login the dialog has no save choice', () => {
  const d = open({});
  assert.equal(d.querySelector('[data-act="save"]'), null);
  assert.equal(d.querySelector('[data-run-override-failure]'), null);
});

test('running with this login is the first and highlighted choice; saving says before the press that it replaces everyone\'s login', () => {
  const d = open({ failure: WORDS, onSaved: () => {} });
  const [first, second] = [...d.querySelectorAll('[data-act="go"], [data-act="save"]')];
  assert.equal(text(first), 'Run with this login');
  assert.match(first.className, /border-accent/);
  assert.equal(text(second), "Replace everyone's login, then run");
  assert.doesNotMatch(second.className, /border-accent/);
  assert.match(text(d.querySelector('[data-run-override-save-note]')),
    /replaces the login everyone uses for this database, including its schedules and Egeria's own surveys\./);
  assert.equal(open({}).querySelector('[data-run-override-save-note]'), null, 'nothing about saving where it is not offered');
});

test('changing the stored login says the same', () => {
  const d = draw(cred.credentialChangeHtml({ slug: 'shop', db_user: 'erin' }));
  assert.match(text(d), /This replaces the login everyone uses for this database, including its schedules and Egeria's own surveys\./);
});

test('once: the login goes to the run and nothing is saved', async () => {
  const calls = fetchWith(200, {}); let got = null;
  const d = open({ failure: WORDS, onSaved: () => assert.fail('not saved'), onGo: (c) => { got = c; } });
  assert.match(text(d), new RegExp(`The last run ${WORDS}\\.`));
  type(d); d.querySelector('[data-act="go"]').click(); await tick();
  assert.deepEqual(got, { user: 'dana', password: PW });
  assert.equal(calls.filter((c) => c.method !== 'GET').length, 0);
});

test('save: tested and stored by the one credentials route, then the plain run', async () => {
  const calls = fetchWith(200, { db_user: 'dana' }); let saved = 0;
  const d = open({ failure: WORDS, onSaved: () => { saved += 1; }, onGo: () => assert.fail('not a one-run start') });
  type(d); const b = d.querySelector('[data-act="save"]'); b.click(); b.click();
  await tick();
  const changes = calls.filter((c) => c.method !== 'GET');
  assert.equal(changes.length, 1);
  assert.equal(changes[0].method, 'PATCH');
  assert.match(changes[0].url, /\/api\/databases\/shop\/credentials$/);
  assert.deepEqual(changes[0].body, { db_user: 'dana', db_password: PW });
  assert.equal(saved, 1);
  assert.equal(app.state.databases[0].db_user, 'dana');
});

test('a refused save says so, keeps the dialog open and runs nothing', async () => {
  fetchWith(400, { detail: 'Credential not saved: the server at h:5432 refused this credential' });
  const d = open({ failure: WORDS, onSaved: () => assert.fail('not saved') });
  type(d); d.querySelector('[data-act="save"]').click(); await tick();
  assert.match(d.querySelector('[data-run-override-error]').textContent, /refused this credential/);
  assert.equal(d.querySelector('[data-act="save"]').disabled, false);
  assert.equal(app.state.databases[0].db_user, 'erin');
  assert.ok(!document.documentElement.outerHTML.includes(PW), 'the password is not in the markup');
});

const LINE = (n) => `<div data-card><div><span data-native-fixable>step 2 failed · ${WORDS} · <button data-native-fix-credential>use another login ›</button></span></div>
  ${'<button data-coordinate-egeria-options="q"></button>'.repeat(n)}</div>`;
test('a coordinated run line offers saving, and one run through its own card\'s options only', () => {
  app.state.databases = [{ slug: 'shop', db_user: 'erin' }];
  for (const [n, offered] of [[1, true], [0, false], [2, false]]) {
    const root = draw(LINE(n)); let pressed = 0;
    root.querySelectorAll('[data-coordinate-egeria-options]').forEach((o) => o.addEventListener('click', () => { pressed += 1; }));
    ns.bindRunLineControls(root, 'shop');
    root.querySelector('[data-native-fix-credential]').click();
    assert.ok(root.querySelector('[data-cred-save]'), 'the save form opens');
    const once = root.querySelector('[data-native-login-once]');
    assert.equal(!!once, offered, `${n} options buttons`);
    if (once) { once.click(); assert.equal(pressed, 1); }
  }
});
