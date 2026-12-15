/** D0 decision trace: every write the screens make names where the person is working, so the server files the
 *  decision under that root instead of guessing it from membership. Real app.js (which registers the source from its
 *  state) and real re-api.js; only fetch is stubbed. The open work list wins over the open investigation; nothing
 *  open sends no header ("unfiled"); a read never carries it. */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { makeDomEnvironment, ensureLoaderRegistered } from './dom-harness.mjs';

test('writes carry X-RE-Root from the open work list or investigation; reads and nothing-open do not', async () => {
  const { window } = makeDomEnvironment();
  const calls = [];
  globalThis.fetch = async (url, options = {}) => {
    calls.push({ url: String(url), method: (options.method || 'GET').toUpperCase(), headers: { ...(options.headers || {}) } });
    return { ok: true, status: 200, json: async () => ({}) };
  };
  ensureLoaderRegistered();
  globalThis.location = window.location;
  globalThis.getComputedStyle = window.getComputedStyle.bind(window);
  globalThis.history = window.history;
  window.matchMedia = window.matchMedia || (() => ({ matches: true, addEventListener() {}, removeEventListener() {} }));
  const api = await import('/static/re-api.js');
  const { state } = await import('/static/next/app.js');

  const lastWrite = () => calls.filter((c) => c.method !== 'GET').at(-1);

  state.workListSlug = null;
  state.investigation = null;
  await api.setDisposition('https://github.com/x/crm', 'using');
  assert.equal(lastWrite().headers['X-RE-Root'], undefined, 'nothing open: unfiled, no header');

  state.investigation = 'customer-360';
  await api.setDisposition('https://github.com/x/crm', 'using');
  assert.equal(lastWrite().headers['X-RE-Root'], 'investigation:customer-360');
  assert.equal(lastWrite().headers['Content-Type'], 'application/json', 'the write keeps its own headers');

  state.workListSlug = 'candidates';
  await api.setEntityDisposition('database', 'sales', 'tracking');
  assert.equal(lastWrite().headers['X-RE-Root'], 'work_list:candidates', 'the open work list wins');

  calls.length = 0;
  await api.getEntityDisposition('database', 'sales');
  assert.ok(calls.length >= 1 && calls.every((c) => c.headers['X-RE-Root'] === undefined), 'a read carries no root');
});
