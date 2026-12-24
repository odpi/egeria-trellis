/** The stage bar never runs past the window's edge: it wraps, and on a narrow window it scrolls with a scroll bar that is
 *  always drawn and the current stage in view. jsdom has no layout, so the sizes here are given and the rules read. */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { makeDomEnvironment, ensureLoaderRegistered } from './dom-harness.mjs';

const html = readFileSync(new URL('../../resource_explorer/web/static/next/index.html', import.meta.url), 'utf8');

test('the bar wraps, keeps its hidden descriptions inside it, and never hides its scroll bar', () => {
  const classes = html.match(/<nav id="intent-nav"\s+class="([^"]*)"/)[1].split(/\s+/);
  assert.ok(classes.includes('flex-wrap') && classes.includes('relative'), classes.join(' '));
  assert.ok(!classes.includes('flex-nowrap') && !classes.some((c) => /scrollbar|overflow/.test(c)), classes.join(' '));
  assert.match(html, /#intent-nav::-webkit-scrollbar \{ height: 6px; \}/);
  assert.match(html, /#intent-nav \{ flex-wrap: nowrap; overflow-x: auto; \}/, 'one line that scrolls, in the narrow block only');
});

test('the current stage is brought into view when the stage or the width changes, and a scroll by hand is kept', async () => {
  delete globalThis.localStorage;
  const { document, window } = makeDomEnvironment();
  Object.defineProperty(globalThis, 'localStorage', { value: window.localStorage, configurable: true, writable: true });
  ensureLoaderRegistered();
  globalThis.location = window.location; globalThis.history = window.history;
  window.matchMedia = window.matchMedia || (() => ({ matches: true, addEventListener() {}, removeEventListener() {} }));
  const app = await import('/static/next/app.js');
  Object.assign(app.state, { stage: 'curate', workListSlug: null, workListIndex: false });
  for (const id of ['content', 'intent-nav', 'rail-evidence', 'perspective-row', 'app-grid']) {
    const d = document.createElement('div'); d.id = id; document.body.appendChild(d);
  }
  const nav = document.getElementById('intent-nav');
  Object.defineProperty(nav, 'clientWidth', { value: 300, configurable: true });
  const at = { scouting: 100, curate: 700 };
  Object.defineProperty(window.HTMLElement.prototype, 'offsetLeft', { configurable: true, get() { return at[this.dataset.stage] ?? 0; } });
  Object.defineProperty(window.HTMLElement.prototype, 'offsetWidth', { configurable: true, get() { return 100; } });
  app.renderIntentNav();
  assert.equal(nav.scrollLeft, 600, 'Curate is centred');
  nav.scrollLeft = 20;
  app.renderIntentNav();
  assert.equal(nav.scrollLeft, 20, 'drawn again on the same stage: left where the person put it');
  window.innerWidth = 500;
  window.dispatchEvent(new window.Event('resize'));
  assert.equal(nav.scrollLeft, 600, 'the window changed width');
  app.state.stage = 'scouting';
  app.renderIntentNav();
  assert.equal(nav.scrollLeft, 0 + at.scouting - 100, 'the stage changed');
});
