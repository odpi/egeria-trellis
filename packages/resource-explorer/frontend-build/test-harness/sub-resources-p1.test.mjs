/** Behavior: P1, "Make it a resource" (SYNTHETIC data only). The real fs-stage-survey.js, fs-survey.js, start-view.js and
 *  app.js against a jsdom DOM. Pinned: the press is on a suggested folder, never on a group; the confirm offers name and
 *  investigation (the parent's first, others, new) and says a refusal instead; a private parent offers private
 *  investigations only; the press sends what the fields say, and a refusal from the server is said in the form;
 *  made children are listed, one gone from the walk says so; Start's parent card says "Resources inside it: N" and opens
 *  each, a child says "Part of"; removing a file system with parts asks keep (the default) or remove. */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { makeDomEnvironment, ensureLoaderRegistered } from './dom-harness.mjs';

const text = (el) => (el ? el.textContent.replace(/\s+/g, ' ').trim() : '');
const tick = (ms = 0) => new Promise((r) => setTimeout(r, ms));
let calls = [];

async function load(answer = () => ({})) {
  const { document, window } = makeDomEnvironment();
  calls = [];
  globalThis.fetch = async (url, init = {}) => {
    const call = { url: String(url), method: init.method || 'GET', body: init.body ? JSON.parse(init.body) : null };
    calls.push(call);
    const { status = 200, body = {} } = answer(call) || {};
    return { ok: status < 400, status, statusText: 'x', headers: new Map(), json: async () => body, text: async () => JSON.stringify(body) };
  };
  globalThis.location = window.location; globalThis.history = window.history;
  ensureLoaderRegistered();
  return { document, window, st: await import('/static/next/fs-stage-survey.js'), fs: await import('/static/next/fs-survey.js') };
}

const SECTION = {
  heading: 'Suggested as resources of their own', state: 'listed', words: '1 folder · 1 group of look-alikes', count: 1, note: '', more: [],
  lines: [{ locator: 'pipe', words: 'pipe: holds 40% of the bytes (12.0 GB) · looks like a kedro project (pyproject.toml)', signals: ['marker', 'size'], bytes: 12e9 }],
  groups: [{ words: '3 sub-folders look like code repositories (pyproject.toml): not offered one by one', count: 3, pattern: '', examples: ['tools/a', 'tools/b', 'vendor/c'], signal: 'marker' }],
  children: [
    { slug: 'cae_docs', name: 'docs', locator: 'docs', found: true, words: 'docs: docs' },
    { slug: 'cae_old', name: 'old', locator: 'old', found: false, words: "old: old · folder not found in CAE's newest file detail" },
  ],
};
const OPTIONS = (over = {}) => ({
  name: 'pipe', locator: 'pipe', default: 'study-a', private: false, refusal: '', parent: { slug: 'cae', name: 'CAE' },
  investigations: [
    { slug: 'study-a', name: 'Study A', private: false, parents: true, writable: true },
    { slug: 'study-ro', name: 'Read only', private: false, parents: true, writable: false },
    { slug: 'mine-p', name: 'Mine private', private: true, parents: false, writable: true },
    { slug: 'other', name: 'Other', private: false, parents: false, writable: true },
  ],
  ...over,
});

test('the press is on a suggested folder, never on a group, and the made ones are listed, a gone one in warning words', async () => {
  const { document, st } = await load();
  const host = document.createElement('div');
  host.innerHTML = st.subResourcesHtml(SECTION);
  const presses = [...host.querySelectorAll('[data-fs-sub-promote]')];
  assert.deepEqual(presses.map((b) => b.dataset.fsSubPromote), ['pipe']);
  assert.equal(text(presses[0]), 'Make it a resource');
  const made = [...host.querySelectorAll('[data-fs-sub-child]')];
  assert.deepEqual(made.map((k) => k.dataset.fsSubFound), ['yes', 'no']);
  assert.match(text(made[1]), /folder not found in CAE's newest file detail/);
  assert.ok(made[1].className.includes('text-state-warn'));
});

test("the confirm offers the parent's investigations first, then others, then new; a refusal replaces it", async () => {
  const { document, st } = await load();
  const host = document.createElement('div');
  host.innerHTML = st.promoteFormHtml(OPTIONS());
  const sel = host.querySelector('[data-fs-sub-investigation]');
  assert.deepEqual([...sel.querySelectorAll('optgroup')].map((g) => g.label), ["this file system's", 'others you can change']);
  assert.deepEqual([...sel.options].map((o) => o.value), ['study-a', 'mine-p', 'other', 'new'], 'one the caller cannot change is not offered');
  assert.equal(sel.value, 'study-a');
  assert.equal(host.querySelector('[data-fs-sub-name]').value, 'pipe');
  assert.ok(host.querySelector('[data-fs-sub-new-row]').hidden);
  host.innerHTML = st.promoteFormHtml(OPTIONS({ refusal: 'Only the owner ...' }));
  assert.equal(host.querySelector('form'), null);
  assert.equal(text(host.querySelector('[data-fs-sub-promote-refused]')), 'Only the owner ...');
});

test('a private parent offers private investigations only, and says the part stays private', async () => {
  const { document, st } = await load();
  const host = document.createElement('div');
  host.innerHTML = st.promoteFormHtml(OPTIONS({ private: true, default: 'new' }));
  assert.deepEqual([...host.querySelector('[data-fs-sub-investigation]').options].map((o) => o.value), ['mine-p', 'new']);
  assert.ok(host.querySelector('[data-fs-sub-private]'));
  assert.ok(!host.querySelector('[data-fs-sub-new-row]').hidden, 'new is the default, so its name field shows');
});

test('the press sends what the fields say, and a refusal from the server is said in the form', async () => {
  const { document, window, st, fs } = await load((c) => (c.method === 'POST'
    ? { status: 403, body: { detail: 'Only the owner of an investigation that holds this file system ...' } }
    : { body: OPTIONS() }));
  const host = document.createElement('div');
  host.innerHTML = st.subResourcesHtml(SECTION);
  document.body.appendChild(host);
  await fs.openPromote(host, 'cae', 'pipe', async () => { throw new Error('not reached'); });
  assert.match(calls[0].url, /\/api\/filesystems\/cae\/sub-resources\/options\?locator=pipe/);
  const form = host.querySelector('form[data-fs-sub-promote-confirm]');
  form.querySelector('[data-fs-sub-name]').value = 'Pipeline';
  const sel = form.querySelector('[data-fs-sub-investigation]');
  sel.value = 'new';
  sel.dispatchEvent(new window.Event('change'));
  assert.ok(!form.querySelector('[data-fs-sub-new-row]').hidden);
  form.querySelector('[data-fs-sub-new-name]').value = 'Pipeline study';
  form.dispatchEvent(new window.Event('submit', { cancelable: true }));
  await tick(20);
  const post = calls.find((c) => c.method === 'POST');
  assert.match(post.url, /\/api\/filesystems\/cae\/sub-resources$/);
  assert.deepEqual(post.body, { locator: 'pipe', name: 'Pipeline', investigation: { mode: 'new', name: 'Pipeline study' } });
  assert.match(text(host.querySelector('[data-fs-sub-promote-error]')), /Only the owner of an investigation/);
  assert.equal(host.querySelector('[data-fs-sub-name]').value, 'Pipeline', 'the typed name is kept');
});

test('Start: a parent card says "Resources inside it: 20" and opens each; a child card says "Part of"', async () => {
  await load();
  const sv = await import('/static/next/start-view.js');
  const kids = Array.from({ length: 20 }, (_, i) => ({ slug: `cae_run_${i}`, name: `run_${i}`, locator: `runs/run_${i}` }));
  const { document } = makeDomEnvironment();
  const host = document.createElement('div');
  host.innerHTML = sv.cardShellHtml({ kind: 'filesystem', slug: 'cae', name: 'CAE', children: kids });
  assert.equal(text(host.querySelector('[data-start-parts] summary')), 'Resources inside it: 20');
  assert.equal(host.querySelectorAll('[data-start-open-related]').length, 20);
  host.innerHTML = sv.cardShellHtml({ kind: 'filesystem', slug: 'cae_run_0', name: 'run_0', parent: { slug: 'cae', name: 'CAE' } });
  assert.equal(text(host.querySelector('[data-start-part-of]')), 'Part of CAE');
  assert.equal(host.querySelector('[data-start-open-related]').dataset.startOpenRelated, 'cae');
  host.innerHTML = sv.cardShellHtml({ kind: 'filesystem', slug: 'plain', name: 'Plain' });
  assert.equal(host.querySelector('[data-start-part-of], [data-start-parts]'), null);
});

test('removing a file system with parts asks keep (the default) or remove', async () => {
  await load();
  const app = await import('/static/next/app.js');
  const { document } = makeDomEnvironment();
  const host = document.createElement('div');
  host.innerHTML = app.removeChildrenHtml([{ slug: 'cae_docs', name: 'docs' }, { slug: 'cae_pipe', name: 'pipe' }]);
  const radios = [...host.querySelectorAll('input[name="remove-children"]')];
  assert.deepEqual(radios.map((r) => [r.value, r.checked]), [['keep', true], ['remove', false]]);
  assert.match(text(host), /2 resources inside: docs, pipe Keep them as resources of their own Remove them too/);
  assert.equal(app.removeChildrenHtml([]), '');
});
