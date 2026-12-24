/** Named logins on the page: choose one of yours or a shared one, type another, save, share and remove. Real app.js and
 *  login-choice.js; only fetch is stubbed. A typed password must reach a request body and nothing else. */
import assert from 'node:assert/strict';
import { beforeEach, test } from 'node:test';
import { makeDomEnvironment, ensureLoaderRegistered } from './dom-harness.mjs';

const PW = 'test-password-not-real';
const { document, window } = makeDomEnvironment();
ensureLoaderRegistered();
globalThis.location = window.location;
globalThis.getComputedStyle = window.getComputedStyle.bind(window);
const app = await import('/static/next/app.js');
const { ranAsHtml } = await import('/static/next/login-choice.js');
const { forgetAllCredentials } = await import('/static/next/run-credential.js');
const { surveyedByWords } = await import('/static/next/stages/understanding-glance.js');
const text = (el) => el.textContent.replace(/\s+/g, ' ').trim();
const tick = (ms = 20) => new Promise((r) => setTimeout(r, ms));

const MINE = { id: 'l1', name: 'Payroll', purpose: 'month end', user: 'payroll_reader', owner: 'ann', mine: true, shared: false, address_changed: false };
const THEIRS = { ...MINE, id: 'l2', name: 'Audit', user: 'auditor', purpose: '', owner: 'ben', mine: false, shared: true };
let calls; let answer;
beforeEach(() => {
  forgetAllCredentials();
  calls = [];
  answer = { logins: [MINE, THEIRS], signed_in: true, cannot_save: '' };
  globalThis.fetch = async (url, o = {}) => {
    const method = o.method || 'GET';
    const body = o.body ? JSON.parse(o.body) : null;
    calls.push({ url: String(url), method, body });
    const say = (status, b) => ({ ok: status < 400, status, statusText: 'x', json: async () => b });
    if (method === 'GET') return answer.status ? say(answer.status, { detail: 'the registry did not answer' }) : say(200, answer);
    if (method === 'POST') return answer.refuse ? say(400, { detail: answer.refuse }) : say(201, { ...MINE, id: 'new', name: body.name, user: body.user, purpose: body.purpose });
    if (method === 'PUT') return say(200, { ...MINE, shared: body.shared });
    return say(200, { removed: true });
  };
});
const changes = () => calls.filter((c) => c.method !== 'GET');

async function open() {
  app.state.databases = [{ slug: 'shop', db_user: 'erin' }];
  const got = [];
  app.openAnalysisOverrideDialog({ analysis_id: 'schema_inventory', name: 'Schema' }, 'shop', (c) => got.push(c));
  await tick();
  const d = document.getElementById('wl-detail');
  const $ = (s) => d.querySelector(s);
  return { d, $, got, go: async () => { $('[data-act="go"]').click(); await tick(); },
    pick: (v) => $(`input[name="login-choice"][value="${v}"]`).click(),
    type: (u = 'dana') => { $('[data-run-override-user]').value = u; $('[data-run-override-password]').value = PW; } };
}

test('saved logins are listed with whose they are, and none is chosen for the person', async () => {
  const { $, got, go } = await open();
  assert.match(text($('[data-login-row="l1"]')), /^Payroll · payroll_reader · yours, private share… remove… month end$/);
  assert.match(text($('[data-login-row="l2"]')), /^Audit · auditor · shared by ben$/, 'nothing to change on somebody else\'s');
  assert.equal($('input[name="login-choice"]:checked'), null);
  await go();
  assert.deepEqual(got, []);
  assert.equal(text($('[data-run-override-error]')), 'Choose a login.');
  assert.equal($('[data-act="go"]').disabled, false);
});

test('a saved login goes to the run as its id only', async () => {
  const { got, pick, go } = await open();
  pick('l2'); await go();
  assert.deepEqual(got, [{ login_id: 'l2' }]);
  const api = await import('/static/re-api.js');
  await api.runAnalysisWithCredential('shop', 'schema_inventory', got[0]);
  await api.runNativeSurvey('shop', 'Q', { entityType: 'database', credential: got[0] });
  await api.runSurveyDefinition('shop', 'S', { entityType: 'database', credential: got[0] });
  assert.deepEqual(changes().map((c) => c.body), [{ login_id: 'l2' }, { process_qualified_name: 'Q', login_id: 'l2' }, { survey_definition_ref: 'S', login_id: 'l2' }]);
});

test('before a run with a private or a typed login, the page says everyone will see the results', async () => {
  const { $, pick } = await open();
  const notice = () => text($('[data-login-notice]'));
  assert.equal(notice(), '');
  pick('l1'); assert.match(notice(), /^Everyone who can see this database will see the results of this run, labelled with the login used\.$/);
  pick('l2'); assert.equal(notice(), '');
  pick('another'); assert.match(notice(), /^Everyone/);
});

test('another login can be saved as one\'s own and used; the password leaves the page', async () => {
  const { d, $, got, pick, type, go } = await open();
  pick('another'); type();
  $('input[name="login-keep"][value="save"]').click();
  assert.match(text($('[data-login-save]')), /Only you can use it until you share it\. Its name and its user are shown beside the results it makes, never the password\./);
  $('[data-login-name]').value = 'Month end';
  await go();
  assert.deepEqual(changes(), [{ url: '/api/databases/shop/logins', method: 'POST', body: { name: 'Month end', user: 'dana', password: PW, purpose: '' } }]);
  assert.deepEqual(got, [{ login_id: 'new' }]);
  assert.ok(!d.outerHTML.includes(PW));
});

test('when a login cannot be saved here, the page says why and it can still be used for this run', async () => {
  answer.cannot_save = 'Saving a login needs an encryption key to be set. An administrator can make a key.';
  const { $, got, pick, type, go } = await open();
  pick('another'); type();
  const save = $('input[name="login-keep"][value="save"]');
  assert.equal(save.disabled, true);
  assert.equal(text($('[data-login-cannot-save]')), answer.cannot_save, 'read without choosing anything');
  save.click();
  assert.ok($('[data-login-save]').classList.contains('hidden'));
  await go();
  assert.deepEqual(got, [{ user: 'dana', password: PW }]);
  assert.deepEqual(changes(), []);
});

test('cancelled while the login is being tested, nothing runs', async () => {
  const cancelDuringTheTest = async (d) => {
    const plain = globalThis.fetch;
    let release;
    const held = new Promise((r) => { release = r; });
    globalThis.fetch = async (url, o = {}) => { if (o.method === 'POST') await held; return plain(url, o); };
    d.querySelector('input[name="login-choice"][value="another"]').click();
    d.querySelector('[data-run-override-user]').value = 'dana';
    d.querySelector('[data-run-override-password]').value = PW;
    d.querySelector('input[name="login-keep"][value="save"]').click();
    d.querySelector('[data-login-name]').value = 'Mine';
    d.querySelector('[data-act="go"]').click();
    await tick();
    assert.equal(text(d.querySelector('[data-act="go"]')), 'Starting…');
    [...d.querySelectorAll('[data-act="close"]')].at(-1).click();
    release();
    await tick();
    assert.deepEqual(changes().map((c) => c.url), ['/api/databases/shop/logins'], 'the save, and no run after it');
  };
  const { d, got } = await open();
  await cancelDuringTheTest(d);
  assert.deepEqual(got, []);

  calls = [];
  app.state.resourceType = 'db';
  app.planSurveyRun({ display_name: 'Scan', qualified_name: 'S', steps: ['a'], steps_local: ['a'] }, 'shop');
  const plan = document.getElementById('wl-detail');
  plan.querySelector('[data-run-override]').click();
  await tick();
  await cancelDuringTheTest(plan);
});

test('a login the database refuses is not saved, nothing runs, and what was typed stays', async () => {
  answer.refuse = 'Login not saved: the database refused dana.';
  const { $, got, pick, type, go } = await open();
  pick('another'); type(); $('input[name="login-keep"][value="save"]').click(); $('[data-login-name]').value = 'n';
  await go();
  assert.equal(text($('[data-run-override-error]')), answer.refuse);
  assert.deepEqual(got, []);
  assert.equal($('[data-run-override-user]').value, 'dana');
});

test('each box to type in keeps its label once something is typed', async () => {
  const { $, type } = await open();
  type();
  const labels = ['run-override-user', 'run-override-password', 'login-name', 'login-purpose'].map((a) => text($(`[data-${a}]`).closest('label')));
  assert.deepEqual(labels, ['database user', 'password', 'name to save it under', 'what it is for (optional)']);
});

test('sharing asks first; to stop does not', async () => {
  const { $ } = await open();
  $('[data-login-row="l1"] [data-login-share]').click(); await tick();
  assert.match(text($('[data-login-row="l1"] [data-login-ask]')), /^Let anyone who can run a survey on this database use this login\? They will not see the password\. Yes No$/);
  assert.equal($('[data-login-yes]').getAttribute('aria-label'), 'Yes, share Payroll');
  assert.ok($('[data-login-row="l1"] [data-login-acts]').classList.contains('hidden'), 'the question stands in place of the links');
  const focused = () => $('[data-login-list]').ownerDocument.activeElement;
  assert.equal(focused(), $('[data-login-question]'), 'the keyboard goes to the question, not to an answer');
  $('[data-login-no]').click();
  assert.equal(focused(), $('[data-login-row="l1"] [data-login-share]'), 'and back');
  assert.ok(!$('[data-login-row="l1"] [data-login-acts]').classList.contains('hidden'));
  assert.equal(text($('[data-login-row="l1"] [data-login-ask]')), '');
  $('[data-login-row="l1"] [data-login-share]').click(); await tick();
  assert.equal(changes().length, 0);
  $('[data-login-yes]').click(); await tick();
  assert.deepEqual(changes()[0], { url: '/api/databases/shop/logins/l1/shared', method: 'PUT', body: { shared: true } });
  assert.match(text($('[data-login-row="l1"]')), /yours, shared stop sharing/);
  assert.equal(focused(), $('[data-login-row="l1"] [data-login-share]'));
  $('[data-login-row="l1"] [data-login-share]').click(); await tick();
  assert.deepEqual(changes()[1].body, { shared: false });
});

test('removing needs a second press and takes the row away', async () => {
  const { $ } = await open();
  $('[data-login-row="l1"] [data-login-remove]').click();
  assert.match(text($('[data-login-row="l1"] [data-login-ask]')), /^Remove this login\? A run waiting to start with it will stop\. Results already made keep its name\. Yes No$/);
  $('[data-login-yes]').click(); await tick();
  assert.equal(changes()[0].method, 'DELETE');
  assert.equal($('[data-login-row="l1"]'), null);
});

test('a login saved for another address cannot be chosen, and says who can put it right', async () => {
  answer.logins = [{ ...MINE, address_changed: true }, { ...THEIRS, address_changed: true }];
  const { $ } = await open();
  assert.equal($('input[value="l1"]').disabled, true);
  assert.match(text($('[data-login-row="l1"]')), /address has changed since this login was saved\. Remove it and save it again to use it\./);
  assert.match(text($('[data-login-row="l2"]')), /ben needs to save it again\./);
});

test('with no saved logins, or when they cannot be read, another login is ready to type', async () => {
  answer = { logins: [] };
  let o = await open();
  assert.equal(o.$('[data-login-another-fields]').classList.contains('hidden'), false);
  answer = { status: 500 };
  o = await open();
  assert.match(text(o.$('[data-login-unread]')), /^Saved logins could not be read: /);
  o.type(); await o.go();
  assert.deepEqual(o.got, [{ user: 'dana', password: PW }]);
});

test('what somebody already typed is kept when the saved logins arrive', async () => {
  app.openAnalysisOverrideDialog({ analysis_id: 'a', name: 'A' }, 'shop', () => {});
  const d = document.getElementById('wl-detail');
  d.querySelector('[data-run-override-user]').value = 'dana';
  await tick();
  assert.equal(d.querySelector('input[name="login-choice"]:checked').value, 'another');
  assert.ok(d.querySelector('[data-login-row="l1"]'));
});

test('a result says which login it was made with, when that is not the one everyone uses', () => {
  const row = (made_with) => { const d = document.createElement('div');
    d.innerHTML = app.byAnalysisCardHtml('shop', 'schema_inventory', 'Schema', '', { status: 'done', board: { id: 'schema_inventory', has_results: true, last_run_at: '2026-12-24T10:00:00Z', analyses: [], made_with } }, new Set(), false, true);
    return d.querySelector('summary'); };
  const named = row({ user: 'payroll_reader', scope: 'saved login', login: 'Payroll', login_owner: 'ann' });
  assert.match(text(named), /run .+ · login Payroll$/);
  assert.equal(named.querySelector('[data-made-with] [title]').title, 'connected as payroll_reader; login saved by ann');
  assert.match(text(row({ user: 'dana', scope: 'this run' })), /· login dana$/);
  assert.equal(row(null).querySelector('[data-made-with]'), null);
});

test('every place a run is named says which login it used', () => {
  const ran = { user: 'payroll_reader', scope: 'saved login', login: 'Payroll', login_owner: 'ann' };
  const box = document.createElement('div');
  box.innerHTML = ranAsHtml(ran);
  assert.equal(text(box), 'ran as payroll_reader (login Payroll, saved by ann)');
  box.innerHTML = app.analysisRanAsHtml({ last_run_ran_as: ran });
  assert.match(text(box), /login Payroll/);
  box.innerHTML = app.stepSourceHtml({ answered_by: 'local', ran_as: ran });
  assert.match(text(box), /login Payroll/);
  assert.equal(surveyedByWords({ source: 'local', surveyed_as: 'payroll_reader', login: 'Payroll' }), "RE's own survey, as payroll_reader (login Payroll)");
  box.innerHTML = ranAsHtml({ user: 'x', scope: 'this run' });
  assert.equal(text(box), 'ran as x (this run)');
});
