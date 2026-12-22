/** Behaviour: the line that points to another repository in a repository's header and on its Home row, and what its one press does. */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { makeDomEnvironment, ensureLoaderRegistered } from './dom-harness.mjs';

const text = (el) => (el ? el.textContent.replace(/\s+/g, ' ').trim() : null);
const MOVED = { state: 'moved', to: 'lfn-cnti/certification', url: 'https://github.com/lfn-cnti/certification', slug: '', words: 'This project is archived. Its homepage is' };

async function dom() {
  const env = makeDomEnvironment(); ensureLoaderRegistered();
  const calls = [];
  globalThis.fetch = async (u, o = {}) => { calls.push([o.method || 'GET', String(u)]); return { ok: true, status: 200, json: async () => [] }; };
  globalThis.location = env.window.location; globalThis.history = env.window.history;
  env.window.matchMedia = env.window.matchMedia || (() => ({ matches: true, addEventListener() {}, removeEventListener() {} }));
  const host = document.createElement('div'); document.body.appendChild(host);
  return { host, calls, app: await import('/static/next/app.js') };
}

test('one line, a link and one press: add it, or open it when it is already here', async () => {
  const { host } = await dom();
  const { movedLineHtml } = await import('/static/next/project-moved.js');
  host.innerHTML = movedLineHtml(MOVED);
  assert.equal(text(host), 'This project is archived. Its homepage is lfn-cnti/certification · Add it');
  assert.equal(host.querySelector('a').getAttribute('href'), MOVED.url);
  host.innerHTML = movedLineHtml({ ...MOVED, slug: 'cert' });
  assert.equal(text(host.querySelector('button')), 'Open it');
  host.innerHTML = movedLineHtml({ state: 'archived', words: 'This project is archived' });
  assert.equal(text(host), 'This project is archived');
  assert.equal(host.querySelector('button'), null);
  assert.equal(movedLineHtml(null), '');
});

test('the header press opens the add form with the address filled in, and adds nothing', async () => {
  const { host, calls, app } = await dom();
  app.state.resourceType = 'repo'; app.state.selectedSlug = 'old';
  app.state.projects = [{ slug: 'old', display_name: 'Old', github_url: 'https://github.com/cncf/cnf-certification' }];
  app.state.overview = { slug: 'old', moved: MOVED };
  host.id = 'resource-header';
  host.innerHTML = app.resourceHeaderHtml('old'); app.bindResourceHeader();
  host.querySelector('[data-moved-add]').click();
  await new Promise((r) => setTimeout(r, 60));
  assert.equal(document.querySelector('[data-list-text]').value, MOVED.url);
  assert.deepEqual(calls.filter(([m]) => m !== 'GET'), [], 'nothing is loaded or added');
});

test('the Home row says it above the reason', async () => {
  const { host } = await dom();
  const sv = await import('/static/next/start-view.js');
  const card = { kind: 'repo', slug: 'old', numbers: [], status: [], needs_you: [], button: { state: 'up_to_date', words: 'Up to date', enabled: false }, moved: MOVED };
  host.innerHTML = sv.cardBodyHtml(card, {}, { layout: 'list' });
  assert.match(text(host), /^This project is archived. Its homepage is lfn-cnti\/certification · Add it/);
  host.innerHTML = sv.cardBodyHtml({ ...card, moved: undefined }, {}, { layout: 'list' });
  assert.equal(host.querySelector('[data-moved]'), null);
});
