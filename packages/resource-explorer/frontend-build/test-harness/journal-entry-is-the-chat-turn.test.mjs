/** The journal entry IS the chat turn (owner 2026-10-22). Two ways in, one row out:
 *    - the chat answers "save this to the journal" with the journal tool's question and draws the entry it would add, with [Add] [Not now];
 *    - the pane's per-turn control shows the entry DERIVED from the turn, read-only, with [Add] [Not now] and one
 *      optional note kept apart from it.
 *  Real app.js, real chat.js. ONLY `fetch` is replaced. Writes are asserted from the requests the page sent
 *  and from the state on the element, not from the button press.
 */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { makeDomEnvironment, ensureLoaderRegistered } from './dom-harness.mjs';

const wait = (ms = 150) => new Promise((r) => setTimeout(r, ms));
const text = (el) => el.textContent.replace(/\s+/g, ' ').trim();
const SCOPED = 'docling_core';
const QUESTION_WORDS = 'Add this turn to the investigation journal? [Add] [Not now]';
const DERIVED = 'Per chat\n\nQuestion: Who are the main contributors?\n\nAnswer:\n\nalice 120\n\n- Scope: investigation study - resource docling_core\n- Evidence: contributor_stats';

function makeServer({ writeFails = false, already = false, closedElsewhere = false } = {}) {
  const s = { calls: [] };
  const enc = new TextEncoder();
  globalThis.fetch = async (url, opts = {}) => {
    const u = String(url); const method = opts.method || 'GET';
    const body = opts.body ? JSON.parse(opts.body) : undefined;
    s.calls.push({ method, url: u, body });
    const ok = (b) => ({ ok: true, status: 200, json: async () => b, text: async () => JSON.stringify(b) });
    if (u === '/api/journal/investigation/study/turn') {
      if (writeFails && body.confirm) return { ok: false, status: 500, json: async () => ({ detail: 'registry down' }), text: async () => 'registry down' };
      if (body.confirm) return ok(already ? { written: false, already: true, id: 'e1' } : { written: true, already: false, id: 'e1' });
      return ok({ written: false, already, body: DERIVED, turn: {} });
    }
    const pressed = u.match(/^\/api\/chat-proposals\/(\w+)\/(add|close)$/);
    if (pressed) {
      if (writeFails && pressed[2] === 'add') return { ok: false, status: 409, json: async () => ({ detail: 'Not added: why' }), text: async () => 'Not added: why' };
      if (closedElsewhere) return ok({ state: 'closed', written: false, result_id: '', words: 'Not now was chosen for this proposal.' });
      return ok({ state: pressed[2] === 'add' ? 'added' : 'closed', written: pressed[2] === 'add', result_id: 'e1', words: '' });
    }
    if (u === '/api/query/stream') {
      let frames;
      if (/journal|keep/.test(body.query)) {
        frames = [{ t: 'chunk', v: /keep/.test(body.query) ? 'Three fail.' : QUESTION_WORDS },
          { t: 'done', intent: '', hash: '', cached: false, compiled: null, proposals: [{ id: 'p1', kind: 'journal', state: 'open', cannot: '', made_at: '2026-12-24T15:02:00+00:00',
            investigation: 'study', investigation_name: 'Study', exchange_id: 41, body: DERIVED }], exchange_id: 43 }];
      } else if (/licence/.test(body.query)) {
        const rfa = { kind: 'rfa', state: 'open', cannot: '', made_at: '2026-12-24T15:02:00+00:00', resource_slug: SCOPED, entity_type: 'repo',
          entity_name: 'Docling <b>core</b>', summary: 'No licence <img src=x onerror=alert(1)>', detail: 'Add a LICENSE file.', analysis_name: 'licence' };
        frames = [{ t: 'chunk', v: 'There is no licence.' },
          { t: 'done', intent: 'lookup', hash: 'h', cached: false, exchange_id: 44, proposals: [{ ...rfa, id: 'r1' }, { ...rfa, id: 'r2', summary: 'Second' },
            { ...rfa, id: null, summary: 'Third', cannot: 'Sign in, then ask again, to add this.' }] }];
      } else {
        frames = [{ t: 'chunk', v: 'alice 120' },
          { t: 'done', intent: 'lookup', hash: 'h', cached: false, exchange_id: 41, compiled: { text: 't', manifest: { compile_id: 'abcdef1234567890', packed: [{ key: 'contributor_stats' }], gaps: [] } } }];
      }
      let sent = false;
      return { ok: true, status: 200, body: { getReader: () => ({ async read() {
        if (sent) return { done: true };
        sent = true;
        return { done: false, value: enc.encode(frames.map((f) => `data: ${JSON.stringify(f)}\n\n`).join('')) };
      } }) } };
    }
    return ok({});
  };
  return s;
}

async function setUp({ investigation = 'study', writeFails = false, already = false, closedElsewhere = false } = {}) {
  const { document, window } = makeDomEnvironment();
  window.localStorage.clear();
  const server = makeServer({ writeFails, already, closedElsewhere });
  ensureLoaderRegistered();
  globalThis.location = window.location; globalThis.history = window.history;
  globalThis.getComputedStyle = window.getComputedStyle.bind(window);
  window.matchMedia = window.matchMedia || (() => ({ matches: true, addEventListener() {}, removeEventListener() {} }));
  const app = await import('/static/next/app.js');
  const chat = await import('/static/next/chat.js');
  Object.assign(app.state, { resourceType: 'repo', selectedSlug: SCOPED, stage: 'scouting', subTab: 'questions', chat: [], promoted: null,
    projects: [{ slug: SCOPED, display_name: 'docling_core' }],
    databases: [], databasesLoaded: false, groups: [], investigations: [], investigation, workListSlug: null,
    workListIndex: false, perspectives: [], allPerspectives: [], workingSet: new Set(), me: { user_id: 'me' },
    activePerspectives: new Set(), whyOpen: new Set() });
  for (const id of ['content', 'intent-nav', 'perspective-row', 'app-grid', 'question-rows', 'rail', 'sidebar', 'rail-scope', 'scope-slug', 'investigation-name', 'whoami', 'activity-count', 'answered-count']) {
    const d = document.createElement('div'); d.id = id; document.body.appendChild(d);
  }
  const re = document.createElement('div'); re.id = 'rail-evidence'; document.getElementById('rail').appendChild(re);
  chat.renderRail();
  return { document, app, server };
}

async function ask(t, q) {
  t.document.getElementById('ask-input').value = q;
  t.document.getElementById('ask-submit').click();
  await wait(350);
}
const writes = (server) => server.calls.filter((c) => c.url === '/api/journal/investigation/study/turn' && c.body.confirm);
const previews = (server) => server.calls.filter((c) => c.url === '/api/journal/investigation/study/turn' && !c.body.confirm);

const presses = (server) => server.calls.filter((c) => c.url.startsWith('/api/chat-proposals/'));
const boxOf = (t, id) => t.document.querySelector(`[data-proposal="${id}"]`);

test('"save this to the journal": the chat shows the entry it would add, when it was proposed, and Add / Not now', async () => {
  const t = await setUp();
  await ask(t, 'save this to the journal');
  const stream = t.server.calls.find((c) => c.url === '/api/query/stream');
  assert.equal(stream.body.investigation, 'study', 'the tool is told which investigation is open');
  const box = boxOf(t, 'p1');
  assert.equal(text(box.querySelector('[data-proposal-ask]')), 'Add this turn to the investigation journal?');
  assert.match(text(box.querySelector('[data-proposal-made]')), /^Proposed .*2026/);
  assert.equal(box.querySelector('[data-proposal-text]').dataset.raw, DERIVED, 'the entry itself is on screen');
  assert.equal(text(box.querySelector('[data-proposal-add]')), 'Add');
  assert.equal(text(box.querySelector('[data-proposal-no]')), 'Not now');
  assert.ok(box.querySelector('[data-cue="human"]'), 'a visual cue, not only a sentence');
  assert.doesNotMatch(text(t.document.getElementById('promoted-body')), /\[Add\]|\[Not now\]/, 'the bracketed words become controls');
  assert.equal(presses(t.server).length + writes(t.server).length, 0, 'asking writes nothing');
  assert.ok(!/\$\{|undefined/.test(box.outerHTML));
});

test('Add names the proposal, sends no text, and shows it as done', async () => {
  const t = await setUp();
  await ask(t, 'save this to the journal');
  const add = t.document.querySelector('[data-proposal-add]');
  add.click(); add.click();
  await wait(200);
  assert.deepEqual(presses(t.server).map((c) => [c.method, c.url, c.body]), [['POST', '/api/chat-proposals/p1/add', {}]]);
  const box = boxOf(t, 'p1');
  assert.ok(box.querySelector('[data-cue="measured"]'));
  assert.match(text(box), /added to the journal/);
  assert.equal(box.querySelector('[data-proposal-add]'), null, 'no second press');
  assert.equal(t.document.activeElement, box.querySelector('[data-proposal-answer]'));
});

test('Not now closes it on the server and says so', async () => {
  const t = await setUp();
  await ask(t, 'save this to the journal');
  t.document.querySelector('[data-proposal-no]').click();
  await wait(100);
  assert.deepEqual(presses(t.server).map((c) => c.url), ['/api/chat-proposals/p1/close']);
  assert.ok(boxOf(t, 'p1').querySelector('[data-cue="optional"]'));
  assert.equal(boxOf(t, 'p1').querySelector('[data-proposal-add]'), null);
});

test('Add on one closed in another tab says it was closed, and offers no buttons', async () => {
  const t = await setUp({ closedElsewhere: true });
  await ask(t, 'save this to the journal');
  t.document.querySelector('[data-proposal-add]').click();
  await wait(200);
  const box = boxOf(t, 'p1');
  assert.match(text(box), /not added Not now was chosen/);
  assert.equal(box.querySelector('[data-proposal-add]'), null);
});

test('a refused press is a cue and the reason, and Add stays usable', async () => {
  const t = await setUp({ writeFails: true });
  await ask(t, 'save this to the journal');
  t.document.querySelector('[data-proposal-add]').click();
  await wait(200);
  const box = boxOf(t, 'p1');
  assert.ok(box.querySelector('[data-cue="error"]'));
  assert.match(text(box), /Not added: why/);
  assert.ok(box.querySelector('[data-proposal-add]'));
});

test('a request for action shows all it would file, as text, and each one is answered on its own', async () => {
  const t = await setUp();
  t.app.state.counts = { ...t.app.state.counts, rfas: 3 };
  t.document.body.insertAdjacentHTML('beforeend', '<span id="rfa-count">3</span>');
  await ask(t, 'is there a licence?');
  const box = boxOf(t, 'r1');
  assert.equal(text(box.querySelector('[data-proposal-ask]')), 'Add this request for action?');
  const shown = text(box.querySelector('[data-proposal-text]'));
  for (const part of ['repo', 'Docling <b>core</b>', SCOPED, 'licence', 'No licence <img src=x onerror=alert(1)>', 'Add a LICENSE file.']) assert.ok(shown.includes(part), part);
  assert.equal(box.querySelector('img, b'), null, 'text from the model is never markup');
  boxOf(t, 'r2').querySelector('[data-proposal-add]').click();
  await wait(200);
  assert.deepEqual(presses(t.server).map((c) => c.url), ['/api/chat-proposals/r2/add']);
  assert.match(text(boxOf(t, 'r2')), /request added/);
  assert.equal(t.document.getElementById('rfa-count').textContent, '4', 'the count in the header follows');
  assert.ok(boxOf(t, 'r1').querySelector('[data-proposal-add]'), 'the other still waits');
  const third = [...t.document.querySelectorAll('[data-proposal]')].at(-1);
  assert.match(text(third), /Third.*Sign in, then ask again/);
  assert.equal(third.querySelector('button'), null, 'one that was not stored has no button');
});

test('the pane control shows the DERIVED entry read-only with Add / Not now and an optional note; Add writes it', async () => {
  const t = await setUp();
  await ask(t, 'Who are the main contributors?');
  t.document.querySelector('[data-act="journal-turn"]').click();
  await wait(200);
  assert.equal(previews(t.server).length, 1);
  assert.deepEqual(Object.keys(previews(t.server)[0].body).sort(), ['confirm', 'exchange_id', 'note', 'session_id']);
  assert.equal(previews(t.server)[0].body.exchange_id, 41);
  const form = t.document.querySelector('[data-journal-form]');
  assert.equal(form.querySelector('textarea'), null, 'no editable text: the entry is the turn');
  assert.equal(form.querySelector('[data-journal-entry]').dataset.raw, DERIVED);
  assert.equal(text(form.querySelector('[data-journal-add]')), 'Add');
  assert.equal(text(form.querySelector('[data-journal-cancel]')), 'Not now');
  assert.equal(writes(t.server).length, 0, 'showing it writes nothing');
  form.querySelector('[data-journal-note-input]').value = 'check the bot account';
  form.querySelector('[data-journal-add]').click();
  await wait(200);
  const w = writes(t.server);
  assert.equal(w.length, 1);
  assert.equal(w[0].body.note, 'check the bot account');
  assert.equal(w[0].body.answer, undefined, 'the client sends no answer text');
  // state on the element: the cue replaces the form, and the trigger is no longer a button
  assert.ok(t.document.querySelector('[data-journal-saved] [data-cue="measured"]'));
  const trigger = t.document.querySelector('[data-act="journal-turn"]');
  assert.equal(trigger.dataset.journalState, 'saved');
  assert.equal(trigger.tagName, 'SPAN');
});

test('the pane control: Not now closes the entry and writes nothing', async () => {
  const t = await setUp();
  await ask(t, 'Who are the main contributors?');
  t.document.querySelector('[data-act="journal-turn"]').click();
  await wait(200);
  t.document.querySelector('[data-journal-cancel]').click();
  assert.equal(t.document.querySelector('[data-journal-entry]'), null);
  assert.equal(writes(t.server).length, 0);
});

test('no investigation open: the control is disabled with the words, and nothing is written', async () => {
  const t = await setUp({ investigation: '' });
  await ask(t, 'Who are the main contributors?');
  const btn = t.document.querySelector('[data-act="journal-turn"]');
  assert.equal(btn.disabled, true);
  assert.equal(text(t.document.querySelector('[data-journal-why]')), 'choose an investigation first', 'said on the page, not only on hover');
  btn.click();
  await wait(100);
  assert.equal(t.server.calls.filter((c) => c.url.includes('/api/journal/')).length, 0);
});

test('a turn already in the journal says so when the control is opened, with the saved cue and no Add', async () => {
  const t = await setUp({ already: true });
  await ask(t, 'Who are the main contributors?');
  t.document.querySelector('[data-act="journal-turn"]').click();
  await wait(200);
  assert.match(text(t.document.querySelector('[data-journal-saved]')), /already in the journal/);
  assert.equal(t.document.querySelector('[data-journal-add]'), null);
  assert.equal(t.document.querySelector('[data-act="journal-turn"]').dataset.journalState, 'saved');
  assert.equal(writes(t.server).length, 0);
});

test('the chat question turn has no per-turn journal control (it is not itself a turn to add)', async () => {
  const t = await setUp();
  await ask(t, 'save this to the journal');
  assert.equal(t.document.querySelector('[data-act="journal-turn"]'), null);
});

test('Add on the chat question marks the EARLIER turn it named as in the journal', async () => {
  const t = await setUp();
  await ask(t, 'Who are the main contributors?');
  await ask(t, 'save this to the journal');
  t.document.querySelector('[data-proposal-add]').click();
  await wait(200);
  const earlier = t.app.state.chat.find((x) => x.exchangeId === 41);
  assert.ok(earlier && earlier.journalSaved, 'the answered turn is marked saved');
});

test('an answer that also came with a journal proposal keeps its own journal control', async () => {
  const t = await setUp();
  await ask(t, 'which tests fail, and keep the last one');
  assert.ok(boxOf(t, 'p1'));
  assert.equal(t.document.querySelector('[data-act="journal-turn"]').disabled, false);
});

test('choosing an investigation makes the journal control of the open answer usable, and none disables it again', async () => {
  const t = await setUp({ investigation: '' });
  await ask(t, 'Who are the main contributors?');
  const control = () => t.document.querySelector('[data-act="journal-turn"]');
  assert.equal(control().disabled, true);
  await t.app.setInvestigation('study');
  assert.equal(control().disabled, false);
  assert.equal(t.document.querySelector('[data-journal-why]'), null);
  control().click();
  await wait(200);
  assert.ok(t.document.querySelector('[data-journal-entry]'));
  await t.app.setInvestigation('');
  assert.equal(control().disabled, true);
  assert.equal(t.document.querySelector('[data-journal-entry]'), null, 'the entry shown for the investigation before is put away');
});

test('"in the journal" is about the investigation it was added to, not the next one chosen', async () => {
  const t = await setUp();
  await ask(t, 'Who are the main contributors?');
  t.document.querySelector('[data-act="journal-turn"]').click();
  await wait(200);
  t.document.querySelector('[data-journal-add]').click();
  await wait(200);
  assert.equal(t.document.querySelector('[data-act="journal-turn"]').dataset.journalState, 'saved');
  await t.app.setInvestigation('other');
  assert.equal(t.document.querySelector('[data-act="journal-turn"]').tagName, 'BUTTON');
});

test('the chat column says a proposal is waiting, opens it, and then says how it ended', async () => {
  const t = await setUp();
  await ask(t, 'save this to the journal');
  const line = () => text(t.document.querySelector('#chat-log [data-turn-proposal]'));
  assert.match(line(), /asks you Add or Not now/);
  t.app.state.promoted = null;
  t.document.querySelector('[data-turn-to-box]').closest('[data-open-turn]').click();
  await wait(200);
  assert.equal(t.document.activeElement, boxOf(t, 'p1').querySelector('[data-proposal-add]'));
  boxOf(t, 'p1').querySelector('[data-proposal-add]').click();
  await wait(200);
  assert.match(line(), /added to the journal/);
});

test('Ask brings the entry box back into view; someone reading further up is not moved by an answer arriving', async () => {
  const t = await setUp();
  const rail = t.document.getElementById('rail');
  Object.defineProperty(rail, 'scrollHeight', { value: 2000, configurable: true });
  Object.defineProperty(rail, 'clientHeight', { value: 500, configurable: true });
  let top = 100;
  Object.defineProperty(rail, 'scrollTop', { get: () => top, set: (v) => { top = Math.min(v, 1500); }, configurable: true });
  t.document.getElementById('ask-input').value = 'Who are the main contributors?';
  t.document.getElementById('ask-submit').click();
  assert.equal(top, 1500);
  top = 200;
  await wait(350);
  assert.equal(top, 200);
});

test('an entry that arrives after another investigation was chosen is not shown', async () => {
  const t = await setUp();
  await ask(t, 'Who are the main contributors?');
  const answer = globalThis.fetch;
  let let_go;
  const held = new Promise((r) => { let_go = r; });
  globalThis.fetch = async (url, options) => { if (String(url).includes('/turn')) await held; return answer(url, options); };
  t.document.querySelector('[data-act="journal-turn"]').click();
  await wait(50);
  assert.match(text(t.document.querySelector('[data-journal-form]')), /reading/);
  await t.app.setInvestigation('other');
  let_go();
  await wait(200);
  assert.equal(previews(t.server).length, 1, 'the entry was asked for');
  assert.equal(text(t.document.querySelector('[data-journal-form]')), '');
  assert.equal(t.document.querySelector('[data-journal-add]'), null);
});
