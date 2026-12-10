/** Behavior: Start counts a survey Egeria ran, shows it running while it runs, files a surveyed card that needs you under
 *  "Needs you", and never leaves a dead end when nothing matches the filters (W3 re-walk, 2026-12-10).
 *
 *  Real start-view.js and re-api.js against a jsdom DOM; only fetch is stubbed. The card and list row are the server's
 *  own (start-counts-egeria-survey.shapes.mjs, generated from start_summary over a real Egeria read-back). Names are
 *  SYNTHETIC.
 */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { makeDomEnvironment, ensureLoaderRegistered } from './dom-harness.mjs';
import { SHAPES } from './start-counts-egeria-survey.shapes.mjs';

const tick = (ms = 30) => new Promise((r) => setTimeout(r, ms));
const text = (el) => el.textContent.replace(/\s+/g, ' ').trim();
const SLUG = 'trial_counts';

function backend(which) {
  const { card, row } = SHAPES[which];
  globalThis.fetch = async (url, options = {}) => {
    const u = String(url);
    const method = (options.method || 'GET').toUpperCase();
    const ok = (b) => ({ ok: true, status: 200, json: async () => b });
    if (method === 'GET' && /\/api\/start(\?|$)/.test(u)) return ok({ cards: [row] });
    if (method === 'GET' && /\/api\/start\/filesystem\//.test(u)) return ok(card);
    return ok({});
  };
}

async function mount(which, filters) {
  delete globalThis.localStorage;
  const { document, window } = makeDomEnvironment();
  Object.defineProperty(globalThis, 'localStorage', { value: window.localStorage, configurable: true, writable: true });
  ensureLoaderRegistered();
  globalThis.location = window.location; globalThis.history = window.history; globalThis.getComputedStyle = window.getComputedStyle.bind(window);
  window.history.replaceState(null, '', '/next/');
  backend(which);
  const api = await import('/static/re-api.js');
  api.clearCache();
  const sv = await import('/static/next/start-view.js');
  const host = document.createElement('div');
  document.body.appendChild(host);
  const ctl = sv.mountStart(host, { onOpen: () => {}, onAdd: () => {}, flightMs: 0, listMs: 0, filters: filters || { ...sv.DEFAULT_FILTERS }, onFilters: () => {} });
  await ctl.ready;
  await tick(60);
  return { host, ctl, sv };
}
const cardEl = (host) => host.querySelector(`[data-start-card="filesystem/${SLUG}"]`);

test('an Egeria-surveyed file system that needs you is in "Needs you" in the default view, with its numbers', async () => {
  const { host } = await mount('done');
  const needs = host.querySelector('[data-start-section="needs"]');
  assert.ok(needs && needs.querySelector(`[data-start-card="filesystem/${SLUG}"]`), 'under Needs you, not "Not surveyed"');
  const t = text(cardEl(host));
  assert.match(t, /surveyed by Egeria's Folder Survey/);
  assert.match(t, /\b42\b/);
  assert.match(t, /not counted by Egeria's survey/, 'data files: absence, never 0');
  assert.doesNotMatch(t, /Get a quick overview/, 'the first press is not offered again');
});

test('while Egeria surveys, the card is in progress and says so, and its press is off', async () => {
  const { host, sv } = await mount('running', { ...(await import('/static/next/start-view.js')).DEFAULT_FILTERS, state: 'all' });
  assert.equal(sv.cardState(SHAPES.running.card), 'in_progress');
  assert.match(text(cardEl(host)), /Egeria is surveying this folder/);
  assert.equal(cardEl(host).querySelector('[data-start-button]').disabled, true);
});

test('nothing matching the filters offers "Show all", which brings every card back', async () => {
  const { host } = await mount('done', { state: 'needs', kind: 'all', q: 'no such resource' });
  const empty = host.querySelector('[data-start-empty]');
  assert.match(text(empty), /^Nothing here matches these filters\. Show all$/);
  empty.querySelector('[data-start-empty-all]').click();
  await tick(60);
  assert.ok(cardEl(host), 'the card is shown again');
  assert.equal(host.querySelector('[data-start-empty]'), null);
});
