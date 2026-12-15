/** Behavior: the left pane collapses like the chat rail, and Home's card titles stand out (the project owner, 2026-12-14).
 *  The real app.js, start-view.js and index.html against a jsdom DOM. Pinned: the toggle flips `sidebar-closed` on
 *  #app-grid and persists it; a reload keeps it; with the pane closed a Home card still opens its resource and the
 *  toggle is still there to reopen it; the CSS scopes the collapse to wide layouts, hides the seam, and leaves
 *  --sidebar-w alone; a card's name is a step above a question title, in the accent ink, never a status colour. */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { makeDomEnvironment, ensureLoaderRegistered } from './dom-harness.mjs';

const HTML = readFileSync(new URL('../../resource_explorer/web/static/next/index.html', import.meta.url), 'utf8');

async function env(stored = null) {
  delete globalThis.localStorage;
  const { document, window } = makeDomEnvironment();
  Object.defineProperty(globalThis, 'localStorage', { value: window.localStorage, configurable: true, writable: true });
  if (stored !== null) window.localStorage.setItem('re-next.sidebarOpen', stored);
  ensureLoaderRegistered();
  globalThis.location = window.location; globalThis.history = window.history; globalThis.getComputedStyle = window.getComputedStyle.bind(window);
  window.history.replaceState(null, '', '/next/');
  window.matchMedia = window.matchMedia || (() => ({ matches: false, addEventListener() {}, removeEventListener() {} }));
  globalThis.fetch = async () => ({ ok: true, status: 200, json: async () => ({}), text: async () => '{}' });
  for (const [, id] of HTML.matchAll(/id="([a-z0-9-]+)"/g)) {
    if (document.getElementById(id)) continue;
    const e = document.createElement('div'); e.id = id; document.body.appendChild(e);
  }
  const app = await import('/static/next/app.js');
  Object.assign(app.state, { resourceType: 'db', databases: [{ slug: 'aw', display_name: 'AW' }], databasesLoaded: true, groups: [],
    selected: new Set(), selectedSlug: null, stage: 'scouting', investigations: [], investigation: '', workListSlug: null });
  app.renderIntentNav();
  return { document, window, app };
}

const grid = (d) => d.getElementById('app-grid');
const toggle = (d) => d.getElementById('sidebar-collapse');

test('the toggle closes and reopens the left pane, says which, and persists the choice', async () => {
  const { document, window } = await env();
  assert.ok(toggle(document), 'the toggle is in the nav row');
  assert.equal(toggle(document).getAttribute('aria-expanded'), 'true');
  assert.equal(toggle(document).getAttribute('aria-controls'), 'sidebar');
  assert.ok(!grid(document).classList.contains('sidebar-closed'));
  toggle(document).click();
  assert.ok(grid(document).classList.contains('sidebar-closed'));
  assert.equal(toggle(document).getAttribute('aria-expanded'), 'false');
  assert.equal(toggle(document).textContent.trim(), 'Resources');
  assert.equal(toggle(document).title, 'Show resources');
  assert.equal(toggle(document).getAttribute('aria-label'), 'Show resources');
  assert.equal(window.localStorage.getItem('re-next.sidebarOpen'), 'false');
  toggle(document).click();
  assert.ok(!grid(document).classList.contains('sidebar-closed'));
  assert.equal(toggle(document).textContent.trim(), 'Resources');
  assert.equal(toggle(document).title, 'Hide resources');
  assert.equal(toggle(document).getAttribute('aria-label'), 'Hide resources');
  assert.equal(window.localStorage.getItem('re-next.sidebarOpen'), 'true');
});

test('a reload keeps the pane closed, and the toggle is there to reopen it', async () => {
  const { document } = await env('false');
  assert.ok(grid(document).classList.contains('sidebar-closed'));
  assert.equal(toggle(document).getAttribute('aria-expanded'), 'false');
});

test('with the pane closed, a Home card still opens its resource, and the pane stays as it was', async () => {
  const { document, app } = await env('false');
  await app.openFromStart({ type: 'db', resource: 'aw' });
  assert.equal(app.state.selectedSlug, 'aw');
  assert.ok(grid(document).classList.contains('sidebar-closed'), 'opening a resource does not reopen the pane by itself');
  assert.ok(toggle(document), 'the toggle survives the nav redraw');
  toggle(document).click();
  assert.ok(!grid(document).classList.contains('sidebar-closed'));
});

test('the CSS: wide layouts only, the seam goes with the pane, content takes the width, the dragged width is kept', () => {
  const wide = HTML.slice(HTML.indexOf('@media (min-width: 781px) {'));
  assert.match(wide, /#app-grid\.sidebar-closed > \.pane-sidebar, #app-grid\.sidebar-closed #seam-sidebar \{ display: none; \}/);
  assert.match(wide, /#app-grid\.sidebar-closed\.rail-closed \{\s*grid-template-columns: minmax\(0, 1fr\);\s*grid-template-areas: "content";/);
  assert.match(wide, /#app-grid\.sidebar-closed:not\(\.rail-closed\) \{\s*grid-template-columns: minmax\(0, 1fr\) minmax\(0, var\(--rail-w\)\);/);
  assert.ok(!/sidebar-closed[^}]*--sidebar-w\s*:/.test(HTML), '--sidebar-w is never reset, so reopening restores it');
  assert.match(HTML, /@media \(max-width: 780px\) \{ #sidebar-collapse \{ display: none; \} \}/, 'the phone drawer keeps its own button');
});

test("a Home card's name is a step above a question title, in the accent ink, and wraps", async () => {
  await env();
  const sv = await import('/static/next/start-view.js');
  const { document } = makeDomEnvironment();
  const host = document.createElement('div');
  host.innerHTML = sv.cardHeadHtml({ kind: 'db', slug: 'aw', name: 'A very long resource name that has to wrap cleanly' });
  const name = host.querySelector('[data-start-name]');
  const cls = name.className.split(/\s+/);
  for (const c of ['text-card-title', 'text-accent-ink', 'font-bold', 'break-words']) assert.ok(cls.includes(c), c);
  assert.ok(!cls.some((c) => /state-|text-question|text-ink$/.test(c)), `no status colour, no old size: ${name.className}`);
  const cfg = readFileSync(new URL('../tailwind-next.config.js', import.meta.url), 'utf8');
  assert.match(cfg, /'card-title': \['1\.1875rem', '1\.25'\]/, '19px, a step above the 17px question title');
});

/** The symbol a toggle shows: its sprite id and whether it is mirrored. */
const symbolOf = (btn) => {
  const use = btn.querySelector('svg use');
  return use ? { href: use.getAttribute('href'), mirrored: use.getAttribute('data-mirrored') === 'true' } : null;
};

test('the left toggle uses the chat toggle\'s icon, mirrored, in the same open and closed states', async () => {
  const { document, app } = await env();
  const chat = () => document.getElementById('chat-toggle');
  for (const open of [true, false]) {
    app.setSidebarOpen(open, { persist: false });
    app.setRailOpen(open, { persist: false });
    const left = symbolOf(toggle(document));
    assert.ok(left, 'the left toggle shows an icon from the sprite, not text arrows');
    assert.equal(left.mirrored, true, 'mirrored for the left side');
    assert.equal(left.href, open ? '#i-panel-right-close' : '#i-panel-right-open', 'the open/closed state mirrors the chat');
    assert.ok(chat(), 'the chat toggle is in the nav row');
    const right = symbolOf(chat());
    assert.equal(right.href, left.href, 'the same icon source as #chat-toggle in the same state');
    assert.equal(right.mirrored, false);
    assert.equal(chat().title, open ? 'Hide chat' : 'Show chat', 'the hover text follows the same pattern');
    assert.equal(toggle(document).title, open ? 'Hide resources' : 'Show resources');
    assert.doesNotMatch(toggle(document).textContent, /[«»]/);
  }
});

