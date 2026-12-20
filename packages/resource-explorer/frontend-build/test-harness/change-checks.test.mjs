/** Check for changes on the screens (change_check part 2): the press on a Resource Explorer Home card and list row, what
 *  each answer looks like there, "Check all for changes" on a work list and an investigation, and the check as a thing
 *  to schedule and be told about. Real modules against a jsdom DOM; only fetch is stubbed. SYNTHETIC data only. */
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';
import { makeDomEnvironment, ensureLoaderRegistered } from './dom-harness.mjs';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const INDEX_HTML = fs.readFileSync(path.resolve(HERE, '../../resource_explorer/web/static/next/index.html'), 'utf8');
const tick = (ms = 30) => new Promise((r) => setTimeout(r, ms));
const text = (el) => el.textContent.replace(/\s+/g, ' ').trim();
const ok = (b) => ({ ok: true, status: 200, json: async () => b });
const refused = (status, detail) => ({ ok: false, status, statusText: 'x', headers: { get: () => null }, json: async () => ({ detail }), text: async () => detail });

function dom() {
  delete globalThis.localStorage;
  const { document, window } = makeDomEnvironment();
  Object.defineProperty(globalThis, 'localStorage', { value: window.localStorage, configurable: true, writable: true });
  ensureLoaderRegistered();
  globalThis.location = window.location; globalThis.history = window.history;
  globalThis.getComputedStyle = window.getComputedStyle.bind(window);
  window.matchMedia = window.matchMedia || (() => ({ matches: true, addEventListener() {}, removeEventListener() {} }));
  window.history.replaceState(null, '', '/next/');
  return { document, window };
}

const FRESH = { stale: false, fix: null, why: '', source_words: '' };
const CARD = {
  kind: 'filesystem', slug: 'share', status_words: 'surveyed 2026-12-10', numbers: [{ label: 'files', state: 'counted', value: 3, words: '3' }],
  needs_you: [], button: { state: 'up_to_date', words: 'Up to date', enabled: false, in_flight: false }, stale: FRESH,
  in_flight: false, in_flight_words: '', last_activity_at: null, published: true, can_check: true, change_check: null,
};
const now = () => new Date().toISOString();
const UNSURE = { ...CARD, change_check: { result: 'could_not_tell', words: 'could not tell: source unreachable', checked_at: now(), by: 'alice' } };
const SAME = { ...CARD, change_check: { result: 'unchanged_at_level', words: 'unchanged at the top two folder levels', checked_at: now(), by: 'alice' } };
const CHANGED = { ...CARD, stale: { ...FRESH, stale: true, fix: 'survey', why: 'checked 2026-12-15, changed: 1 file(s) added: new.txt' },
  change_check: { result: 'changed', words: 'changed: 1 file(s) added: new.txt', checked_at: now(), by: 'alice' },
  button: { state: 'survey_again', words: 'Survey again', enabled: true, in_flight: false, run: 'filesystem_scouting_survey' } };

async function home({ before = CARD, after = CARD, post = () => ok({ result: 'changed' }), layout = 'cards' } = {}) {
  const { document } = dom();
  const calls = [];
  let card = before;
  globalThis.fetch = async (url, opts = {}) => {
    const u = String(url);
    const method = opts.method || 'GET';
    calls.push({ method, url: u, body: opts.body ? JSON.parse(opts.body) : undefined });
    if (u === '/api/v1/change-checks') { const r = await post(); card = after; return r; }
    if (/\/api\/start(\?|$)/.test(u)) {
      return ok({ cards: [{ kind: 'filesystem', slug: 'share', name: 'Share', owner_words: 'no owner recorded', last_looked_at: null }], unread: [] });
    }
    if (u === '/api/start/filesystem/share') return ok(card);
    return ok({});
  };
  const api = await import('/static/re-api.js'); api.clearCache();
  const sv = await import('/static/next/start-view.js');
  const host = document.createElement('div');
  document.body.appendChild(host);
  const ctl = sv.mountStart(host, { flightMs: 0, listMs: 0, filters: { state: 'all', layout } });
  await ctl.ready; await tick(60);
  const el = () => host.querySelector('[data-start-card="filesystem/share"]');
  return { host, calls, el, press: () => el().querySelector('[data-start-check-changes]') };
}

for (const layout of ['cards', 'list']) {
  test(`the press asks the source and the card (${layout}) then shows Stale with its own fix`, async () => {
    const t = await home({ after: CHANGED, layout });
    assert.equal(text(t.press()), 'Check for changes');
    assert.match(t.press().title, /Surveys nothing/);
    t.press().click(); await tick(80);
    const posts = t.calls.filter((c) => c.method === 'POST');
    assert.equal(posts.length, 1, 'one press asks once and starts no survey');
    assert.deepEqual(posts[0].body, { kind: 'filesystem', slug: 'share', options: {} });
    // W2b H-1/H-4: stale is the card's one reason line, said once (no second "Stale:" line in the fold).
    assert.match(text(t.el().querySelector('[data-start-reason="stale"]')), /^stale: checked 2026-12-15, changed: 1 file\(s\) added: new\.txt/);
    assert.equal(t.el().querySelector('[data-start-stale]'), null);
    assert.equal(text(t.el().querySelector('[data-start-button]')), 'Survey again');
    assert.equal(t.el().querySelector('[data-start-check]'), null, 'the change is not said twice');
  });
}

test('could not tell is a warning on the card, never unchanged; unchanged names its level', async () => {
  let t = await home({ before: UNSURE });
  const line = t.el().querySelector('[data-start-check="could_not_tell"]');
  assert.match(text(line), /^Checked .*: could not tell: source unreachable$/);
  assert.match(line.className, /text-state-warn/);
  t = await home({ before: SAME });
  const same = t.el().querySelector('[data-start-check="unchanged_at_level"]');
  assert.match(text(same), /unchanged at the top two folder levels/);
  assert.doesNotMatch(same.className, /text-state-warn/);
});

test('while it runs the press is not offered twice; a refusal is said on the card', async () => {
  let release;
  const t = await home({ post: () => new Promise((r) => { release = () => r(refused(409, 'already checking: a check of this resource is running')); }) });
  t.press().click(); await tick();
  assert.equal(t.press(), null, 'no second press while one runs');
  assert.match(text(t.el()), /asking the source if it changed/);
  release(); await tick(80);
  assert.match(text(t.el().querySelector('[data-start-error]')), /Could not check for changes: already checking/);
  assert.ok(t.press(), 'and it is offered again');
});

test('a card with nothing to compare with offers no check', async () => {
  const t = await home({ before: { ...CARD, can_check: false } });
  assert.equal(t.press(), null);
});

const ANSWERS = { batch_id: 'b1', counts: { changed: 1, unchanged_at_level: 1, could_not_tell: 1, waiting: 0 },
  words: '1 changed, 1 unchanged, 1 could not tell',
  checks: [{ kind: 'database', slug: 'crm', result: 'changed' }, { slug: 'erp', result: 'unchanged_at_level' }, { slug: 'hr', result: 'could_not_tell' }] };
const WAITING = { ...ANSWERS, counts: { ...ANSWERS.counts, waiting: 2 }, words: '1 changed, 0 unchanged, 0 could not tell, 2 still waiting' };

test('batchHtml links only the changed names and escapes them', async () => {
  dom();
  const { batchHtml, batchWords } = await import('/static/next/change-checks.js');
  const batch = { words: '2 changed', checks: [{ kind: 'repo', slug: '<b>x' }, { kind: 'filesystem', slug: 'a&b', result: 'changed' }, { kind: 'repo', slug: '<i>y', result: 'changed' }] };
  const el = document.createElement('div');
  el.innerHTML = batchHtml(batch, 1);
  assert.equal(text(el), batchWords(batch, 1), 'the same words');
  assert.deepEqual([...el.querySelectorAll('a')].map((a) => [a.textContent, a.getAttribute('href')]),
    [['a&b', '?type=filesystem&resource=a%26b'], ['<i>y', '?type=repo&resource=%3Ci%3Ey']]);
  assert.equal(el.querySelector('i'), null);
});

test('Survey again on a changed repository says what reading the code costs, then queues that and no Scouting scan', async () => {
  const { document } = dom();
  const posts = [];
  globalThis.fetch = async (url, opts = {}) => { if (opts.method === 'POST') posts.push(String(url)); return ok({ activity_id: 'a1' }); };
  const sv = await import('/static/next/start-view.js');
  const button = { state: 'survey_again', words: 'Survey again', enabled: true, run: 'repo_read_code_again', reads: 'Downloads the code again. Last time: about 4m 00s.' };
  const host = document.createElement('div');
  host.innerHTML = sv.buttonHtml(button);
  assert.equal(host.querySelector('button').title, sv.BUTTON_HELP.read_code_again);
  const press = () => sv.runOverview('repo', 'r', () => {}, button.run, [], { button });
  let going = press(); await tick();
  assert.match(text(document.querySelector('[data-confirm-dialog]') || document.body), /Last time: about 4m 00s/);
  document.querySelector('[data-confirm-no]').click();
  assert.equal((await going).cancelled, true);
  assert.deepEqual(posts, [], 'Cancel starts nothing');
  going = press(); await tick();
  document.querySelector('[data-confirm-yes]').click();
  assert.equal((await going).activity_id, 'a1');
  assert.deepEqual(posts, ['/api/projects/r/read-code-again']);
});

test('a person who may not start a survey sees the button disabled with the reason, surveyed before or not', async () => {
  const why = 'You may not start an action on this resource.';
  const button = { state: 'survey_again', words: 'Survey again', enabled: false, refused: true, why, run: 'repo_read_code_again' };
  for (const numbers of [CARD.numbers, [{ label: 'files', state: 'not_surveyed', words: 'not surveyed' }]]) {
    const t = await home({ before: { ...CHANGED, numbers, button } });
    const b = t.el().querySelector('[data-start-button]');
    assert.equal(b.disabled, true);
    assert.equal(text(b), 'Survey again');
    assert.equal(b.title, why);
    assert.equal(text(t.el().querySelector('[data-start-why]')), why);
    assert.doesNotMatch(text(t.el()), /Survey it in the workbench|Get a quick overview/);
    b.click(); await tick();
    assert.equal(document.querySelector('[data-confirm-dialog]'), null, 'no dialog first');
    assert.deepEqual(t.calls.filter((c) => c.method === 'POST'), []);
    assert.ok(t.press(), 'the check only reads, so it is still offered');
  }
});

test('checkAll: queued, then waiting, then the summary with what changed; a second press while it runs says so', async () => {
  dom();
  const bodies = [];
  let reads = 0;
  globalThis.fetch = async (url, opts = {}) => {
    if (opts.method === 'POST') { bodies.push(JSON.parse(opts.body)); return ok({ batch_id: 'b1', queued: [{}, {}, {}], not_checked: [{ kind: 'server', slug: 's' }] }); }
    reads += 1;
    return ok(reads === 1 ? WAITING : ANSWERS);
  };
  const { checkAll } = await import('/static/next/change-checks.js');
  const said = [];
  const first = checkAll({ workList: 'wl-1' }, (w) => said.push(w), { intervalMs: 5 });
  await checkAll({ workList: 'wl-1' }, (w) => said.push(`second: ${w}`), { intervalMs: 5 });
  await first;
  assert.deepEqual(bodies, [{ work_list: 'wl-1' }], 'asked once');
  assert.ok(said.includes('second: These are being checked now.'));
  assert.ok(said.includes('Checking 3 for changes…'));
  assert.ok(said.includes('Checking for changes: 1 changed, 0 unchanged, 0 could not tell, 2 still waiting'));
  assert.equal(said.at(-1), '1 changed, 1 unchanged, 1 could not tell. Changed: crm. 1 of a kind that cannot be checked.');
});

test('checkAll gives up waiting with words, and says a failure', async () => {
  dom();
  globalThis.fetch = async (url, opts = {}) => (opts.method === 'POST' ? ok({ batch_id: 'b1', queued: [{}], not_checked: [] }) : ok(WAITING));
  const { checkAll } = await import('/static/next/change-checks.js');
  let last = [];
  await checkAll({ workList: 'wl-2' }, (...a) => { last = a; }, { intervalMs: 1, maxMs: 0 });
  assert.match(last[0], /2 still waiting\..*Some are still waiting/);
  assert.equal(last[1].warn, true);
  globalThis.fetch = async () => refused(404, "No work list 'x'.");
  await checkAll({ workList: 'x' }, (...a) => { last = a; });
  assert.equal(last[0], "Could not check for changes: No work list 'x'.");
});

test('a work list offers Check all for changes and says the summary in its note', async () => {
  const { document } = dom();
  const posts = [];
  globalThis.fetch = async (url, opts = {}) => {
    const u = String(url);
    if (u === '/api/v1/change-checks') { posts.push(JSON.parse(opts.body)); return ok({ batch_id: 'b1', queued: [{}], not_checked: [] }); }
    if (u === '/api/v1/change-checks/b1') return ok(ANSWERS);
    if (u.includes('/questions')) return ok({ questions: [] });
    if (u.includes('/api/analyses')) return ok([]);
    return ok(u.includes('/filesystems') || u.includes('/projects') || u.includes('/databases') ? [] : {});
  };
  const app = await import('/static/next/app.js');
  const wl = await import('/static/next/worklist.js');
  wl.grid.workList = { slug: 'wl-9', display_name: 'nine', entity_type: 'repo', members: [{ entity_slug: 'crm', entity_type: 'repo' }] };
  const el = document.createElement('div');
  document.body.appendChild(el);
  await wl.renderWorkListPane({ el, stage: 'scouting', stageLabel: 'Scouting', subTabs: app.workListTabsFor('scouting'), perspectives: [], analyses: [], onExit() {},
    host: { currentInvestigation: () => '', investigations: () => [] } });
  await tick(60);
  const b = el.querySelector('[data-act="check-changes"]');
  assert.equal(text(b), 'Check all for changes');
  b.click(); await tick(60);
  assert.deepEqual(posts, [{ work_list: 'wl-9' }]);
  assert.match(text(el.querySelector('[data-check-all]')), /^1 changed, 1 unchanged, 1 could not tell\. Changed: crm\.$/);
  assert.equal(el.querySelector('[data-check-all] [data-check-open="crm"]').getAttribute('href'), '?type=db&resource=crm', 'its name opens it');
});

test('an investigation offers it on its scope, to a person who may not change the investigation too', async () => {
  const { document } = dom();
  const posts = [];
  globalThis.fetch = async (url, opts = {}) => {
    const u = String(url);
    if (u === '/api/v1/change-checks') { posts.push(JSON.parse(opts.body)); return ok({ batch_id: 'b1', queued: [{}], not_checked: [] }); }
    if (u === '/api/v1/change-checks/b1') return ok(ANSWERS);
    if (u === '/api/journal/investigation/c360') return ok({ entries: [], suggested_to: [] });
    if (/feedback-state/.test(u)) return ok({ notes: [], to_send: 0 });
    if (/\/members$/.test(u)) return ok([{ entity_type: 'repo', entity_slug: 'crm' }]);
    if (/\/next-steps$/.test(u)) return ok({ steps: [], complete: true });
    if (/\/(dispositions|link-status)$/.test(u)) return ok({});
    if (u === '/api/investigations/purposes') return ok({ purposes: [] });
    if (u === '/api/investigations/classifications') return ok({ classifications: [], bindings: [] });
    if (u === '/api/investigations/c360') {
      return ok({ slug: 'c360', display_name: 'Customer 360', status: 'open', description: 'd', project_classification: 'StudyProject', purposes: [],
        visibility: 'shared', is_mine: false, created_by: 'owen', egeria_project_guid: null, egeria_project_qualified_name: '', delete_stop: null,
        rights: { can_change: false, words: 'Only its owner can change it.', can_set_owner: false, owner: 'owen' } });
    }
    return ok([]);
  };
  document.body.innerHTML = INDEX_HTML.match(/<body[^>]*>([\s\S]*)<\/body>/)[1].replace(/<script[\s\S]*?<\/script>/g, '');
  const api = await import('/static/re-api.js'); api.clearCache();
  const app = await import('/static/next/app.js');
  const inv = await import('/static/next/stages/investigation.js');
  app.state.stage = 'investigation'; app.state.me = { user_id: 'me', role: 'user' }; app.state.investigations = [];
  inv.openInvestigationDetail('c360');
  await inv.renderInvestigation(); await tick(60);
  const b = document.querySelector('[data-act="inv-check-changes"]');
  assert.equal(b.disabled, false, 'it reads only');
  b.click(); await tick(60);
  assert.deepEqual(posts, [{ investigation: 'c360' }]);
  assert.match(text(document.getElementById('inv-scope-note')), /^1 changed, 1 unchanged, 1 could not tell\./);
  assert.equal(document.querySelector('#inv-scope-note [data-check-open="crm"]').getAttribute('href'), '?type=db&resource=crm');
});

test('Automate: the check can be scheduled by name, and its schedule offers notify me', async () => {
  const { document } = dom();
  const posts = [];
  const sched = { entity_type: 'repo', entity_slug: 'crm', analysis_id: 'change_check', schedule: 'daily', enabled: 1, target_kind: 'analysis',
    last_run_status: 'ok', last_run_activity_id: 'a', last_run: '', next_run: '' };
  let subs = [];
  globalThis.fetch = async (url, opts = {}) => {
    const u = String(url);
    if (opts.method === 'POST') { posts.push([u, opts.body ? JSON.parse(opts.body) : null]); return ok({ id: 1 }); }
    if (u === '/api/schedules/') return ok([sched, { ...sched, analysis_id: 'lic' }]);
    if (u.startsWith('/api/analyses/repo')) return ok([{ id: 'lic', name: 'Licence' }]);
    if (u.startsWith('/api/automate/subscriptions')) return ok(subs);
    return ok([]);
  };
  const app = await import('/static/next/app.js');
  app.state.resourceType = 'repo'; app.state.selectedSlug = 'crm';
  const host = document.createElement('div');
  host.id = 'content';
  document.body.appendChild(host);
  const automate = await import(`/static/next/stages/automate.js?t=${Math.random()}`);
  await automate.renderAutomate();
  host.querySelector('[data-automate-tab="schedules"]').click();
  await tick(60);
  const opts = [...host.querySelectorAll('[data-sched-target] option')].map((o) => [o.value, text(o)]);
  assert.deepEqual(opts, [['lic', 'Licence'], ['change_check', 'Check for changes']]);
  assert.match(text(host.querySelector('[data-sched-row="repo|crm|change_check"]')), /Check for changes/);
  const watch = host.querySelectorAll('[data-watch-check]');
  assert.equal(watch.length, 1, 'only the check\'s own row');
  watch[0].click(); await tick(40);
  assert.deepEqual(posts, [['/api/automate/subscriptions', { entity_type: 'repo', entity_slug: 'crm', analysis_id: 'change_check', label: 'Check for changes' }]]);
  // One that was switched off is switched on again, not made twice.
  posts.length = 0; subs = [{ id: 7, active: false }];
  host.querySelector('[data-automate-tab="schedules"]').click(); await tick(60);
  host.querySelector('[data-watch-check]').click(); await tick(40);
  assert.deepEqual(posts.map((p) => p[0]), ['/api/automate/subscriptions/7/activate']);
});
