/** Activity dialog: a GUID led by an Egeria type name ("FileFolder-<uuid>") is copied whole and labelled with
 *  its type name; a bare GUID renders exactly as before (the pinned strings below are what main rendered). */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { makeDomEnvironment, ensureLoaderRegistered } from './dom-harness.mjs';

ensureLoaderRegistered();

const U = '3f2a1b4c-5d6e-4f70-8a9b-0c1d2e3f4a5b';
const PREFIXED = `FileFolder-${U}`;

// Rendered by main before this change, for inputs with no type name (or none that may be taken as one).
const BARE_LINES = [U, `${U} at start`, `ends with ${U}`, `run-extract-${U}`, `x-FileFolder-${U}`, `9Bad-${U}`,
  `File_Folder-${U}`, `FileFolder--${U}`, `${U}-${U}`];
const MAIN_TEXT_DETAIL = "<div class=\"mt-s2 whitespace-pre-wrap text-provenance text-ink-muted\"><span class=\"cursor-pointer font-mono text-provenance text-ink-muted hover:text-ink\"\n      title=\"3f2a1b4c-5d6e-4f70-8a9b-0c1d2e3f4a5b — click to copy\" data-copy-guid=\"3f2a1b4c-5d6e-4f70-8a9b-0c1d2e3f4a5b\">3f2a1b4c…</span><br/><span class=\"cursor-pointer font-mono text-provenance text-ink-muted hover:text-ink\"\n      title=\"3f2a1b4c-5d6e-4f70-8a9b-0c1d2e3f4a5b — click to copy\" data-copy-guid=\"3f2a1b4c-5d6e-4f70-8a9b-0c1d2e3f4a5b\">3f2a1b4c…</span> at start<br/>ends with <span class=\"cursor-pointer font-mono text-provenance text-ink-muted hover:text-ink\"\n      title=\"3f2a1b4c-5d6e-4f70-8a9b-0c1d2e3f4a5b — click to copy\" data-copy-guid=\"3f2a1b4c-5d6e-4f70-8a9b-0c1d2e3f4a5b\">3f2a1b4c…</span><br/>run-extract-<span class=\"cursor-pointer font-mono text-provenance text-ink-muted hover:text-ink\"\n      title=\"3f2a1b4c-5d6e-4f70-8a9b-0c1d2e3f4a5b — click to copy\" data-copy-guid=\"3f2a1b4c-5d6e-4f70-8a9b-0c1d2e3f4a5b\">3f2a1b4c…</span><br/>x-FileFolder-<span class=\"cursor-pointer font-mono text-provenance text-ink-muted hover:text-ink\"\n      title=\"3f2a1b4c-5d6e-4f70-8a9b-0c1d2e3f4a5b — click to copy\" data-copy-guid=\"3f2a1b4c-5d6e-4f70-8a9b-0c1d2e3f4a5b\">3f2a1b4c…</span><br/>9Bad-<span class=\"cursor-pointer font-mono text-provenance text-ink-muted hover:text-ink\"\n      title=\"3f2a1b4c-5d6e-4f70-8a9b-0c1d2e3f4a5b — click to copy\" data-copy-guid=\"3f2a1b4c-5d6e-4f70-8a9b-0c1d2e3f4a5b\">3f2a1b4c…</span><br/>File_Folder-<span class=\"cursor-pointer font-mono text-provenance text-ink-muted hover:text-ink\"\n      title=\"3f2a1b4c-5d6e-4f70-8a9b-0c1d2e3f4a5b — click to copy\" data-copy-guid=\"3f2a1b4c-5d6e-4f70-8a9b-0c1d2e3f4a5b\">3f2a1b4c…</span><br/>FileFolder--<span class=\"cursor-pointer font-mono text-provenance text-ink-muted hover:text-ink\"\n      title=\"3f2a1b4c-5d6e-4f70-8a9b-0c1d2e3f4a5b — click to copy\" data-copy-guid=\"3f2a1b4c-5d6e-4f70-8a9b-0c1d2e3f4a5b\">3f2a1b4c…</span><br/><span class=\"cursor-pointer font-mono text-provenance text-ink-muted hover:text-ink\"\n      title=\"3f2a1b4c-5d6e-4f70-8a9b-0c1d2e3f4a5b — click to copy\" data-copy-guid=\"3f2a1b4c-5d6e-4f70-8a9b-0c1d2e3f4a5b\">3f2a1b4c…</span>-<span class=\"cursor-pointer font-mono text-provenance text-ink-muted hover:text-ink\"\n      title=\"3f2a1b4c-5d6e-4f70-8a9b-0c1d2e3f4a5b — click to copy\" data-copy-guid=\"3f2a1b4c-5d6e-4f70-8a9b-0c1d2e3f4a5b\">3f2a1b4c…</span></div>";
const MAIN_JSON_DETAIL = "<div class=\"mt-s2 text-provenance\">\n    <div data-activity-detail-summary class=\"text-ink\">guid: <span class=\"cursor-pointer font-mono text-provenance text-ink-muted hover:text-ink\"\n      title=\"3f2a1b4c-5d6e-4f70-8a9b-0c1d2e3f4a5b — click to copy\" data-copy-guid=\"3f2a1b4c-5d6e-4f70-8a9b-0c1d2e3f4a5b\">3f2a1b4c…</span> · note: run-extract-<span class=\"cursor-pointer font-mono text-provenance text-ink-muted hover:text-ink\"\n      title=\"3f2a1b4c-5d6e-4f70-8a9b-0c1d2e3f4a5b — click to copy\" data-copy-guid=\"3f2a1b4c-5d6e-4f70-8a9b-0c1d2e3f4a5b\">3f2a1b4c…</span></div>\n    <table class=\"mt-s1 w-full border-collapse\"><tbody class=\"divide-y divide-rule\"><tr data-activity-detail-row>\n    <td class=\"w-40 py-[2px] pr-2 align-top text-ink-muted\">guid</td>\n    <td class=\"py-[2px] font-mono text-ink\"><span class=\"cursor-pointer font-mono text-provenance text-ink-muted hover:text-ink\"\n      title=\"3f2a1b4c-5d6e-4f70-8a9b-0c1d2e3f4a5b — click to copy\" data-copy-guid=\"3f2a1b4c-5d6e-4f70-8a9b-0c1d2e3f4a5b\">3f2a1b4c…</span></td></tr><tr data-activity-detail-row>\n    <td class=\"w-40 py-[2px] pr-2 align-top text-ink-muted\">note</td>\n    <td class=\"py-[2px] font-mono text-ink\">run-extract-<span class=\"cursor-pointer font-mono text-provenance text-ink-muted hover:text-ink\"\n      title=\"3f2a1b4c-5d6e-4f70-8a9b-0c1d2e3f4a5b — click to copy\" data-copy-guid=\"3f2a1b4c-5d6e-4f70-8a9b-0c1d2e3f4a5b\">3f2a1b4c…</span></td></tr></tbody></table>\n    \n    <details data-activity-raw class=\"mt-s1\"><summary class=\"cursor-pointer text-accent-ink\">raw</summary>\n      <pre class=\"mt-[2px] max-h-48 overflow-auto whitespace-pre-wrap break-all font-mono text-ink-muted\">{\n  &quot;guid&quot;: &quot;3f2a1b4c-5d6e-4f70-8a9b-0c1d2e3f4a5b&quot;,\n  &quot;note&quot;: &quot;run-extract-3f2a1b4c-5d6e-4f70-8a9b-0c1d2e3f4a5b&quot;\n}</pre></details>\n  </div>";
const MAIN_ITEM_CELL = "<span class=\"cursor-pointer font-mono text-provenance text-ink-muted hover:text-ink\" title=\"3f2a1b4c-5d6e-4f70-8a9b-0c1d2e3f4a5b — click to copy\" data-copy-guid=\"3f2a1b4c-5d6e-4f70-8a9b-0c1d2e3f4a5b\">3f2a1b4c…</span>";

async function load(entries = []) {
  const { document, window } = makeDomEnvironment();
  delete globalThis.localStorage;
  globalThis.fetch = async () => ({ ok: true, status: 200, json: async () => entries });
  const mod = await import(`/static/next/stages/activity.js?t=${Math.random()}`);
  return { mod, document, window };
}
const catalogEntry = (guid) => ({ id: 'e1', operation: 'catalog', status: 'ok', summary: 'ran', ts: '2026-10-01T00:00:00Z',
  items: [{ kind: 'FileFolder', name: 'landing', guid }] });
const holder = (doc, html) => { const d = doc.createElement('div'); d.innerHTML = html; return d; };
const copies = (el) => [...el.querySelectorAll('[data-copy-guid]')];

test('bare GUIDs render byte for byte as before: plain-text detail', async () => {
  const { mod } = await load();
  assert.equal(mod.readableDetailHtml(BARE_LINES.join('\n')), MAIN_TEXT_DETAIL);
});

test('bare GUIDs render byte for byte as before: JSON summary and value table', async () => {
  const { mod } = await load();
  assert.equal(mod.readableDetailHtml(JSON.stringify({ guid: U, note: `run-extract-${U}` })), MAIN_JSON_DETAIL);
});

test('bare GUIDs render byte for byte as before: the item GUID column', async () => {
  const { mod, document } = await load([catalogEntry(U)]);
  await mod.openActivityPanel();
  const cell = [...document.querySelectorAll('[id^="activity-d-"] td')].find((td) => td.querySelector('[data-copy-guid]'));
  assert.equal(cell.innerHTML, MAIN_ITEM_CELL);
});

test('a type name joined to a hyphenated word is not taken: run-extract-<uuid> copies the bare GUID', async () => {
  const { mod, document } = await load();
  const el = holder(document, mod.readableDetailHtml(`run-extract-${U}`));
  const [c] = copies(el);
  assert.equal(copies(el).length, 1);
  assert.equal(c.dataset.copyGuid, U);
  assert.equal(c.textContent, '3f2a1b4c…');
  assert.match(el.textContent, /^run-extract-3f2a1b4c…$/);
});

test('a prefixed GUID in a plain-text line is copied whole and labelled with its type name', async () => {
  const { mod, document } = await load();
  const el = holder(document, mod.readableDetailHtml(`created (GUID: ${PREFIXED})`));
  const [c] = copies(el);
  assert.equal(copies(el).length, 1);
  assert.equal(c.dataset.copyGuid, PREFIXED);
  assert.equal(c.getAttribute('title'), `${PREFIXED} — click to copy`);
  assert.equal(c.textContent, 'FileFolder-3f2a1b4c…');
  assert.equal(el.textContent, 'created (GUID: FileFolder-3f2a1b4c…)');
});

test('a prefixed GUID in JSON detail is copied whole in the summary and in the value table', async () => {
  const { mod, document } = await load();
  const el = holder(document, mod.readableDetailHtml(JSON.stringify({ folder_guid: PREFIXED })));
  const inSummary = copies(el.querySelector('[data-activity-detail-summary]'));
  const inTable = el.querySelectorAll('[data-activity-detail-row] [data-copy-guid]');
  assert.equal(inSummary.length, 1);
  assert.equal(inTable.length, 1);
  for (const c of [...inSummary, ...inTable]) {
    assert.equal(c.dataset.copyGuid, PREFIXED);
    assert.equal(c.textContent, 'FileFolder-3f2a1b4c…');
  }
});

test('a prefixed GUID in the item GUID column is copied whole, and the click puts the whole value on the clipboard', async () => {
  const { mod, document, window } = await load([catalogEntry(PREFIXED)]);
  const written = [];
  Object.defineProperty(window.navigator, 'clipboard', { configurable: true,
    value: { writeText: async (t) => { written.push(t); } } });
  await mod.openActivityPanel();
  const c = document.querySelector('[id^="activity-d-"] td [data-copy-guid]');
  assert.equal(c.dataset.copyGuid, PREFIXED);
  assert.equal(c.textContent, 'FileFolder-3f2a1b4c…');
  c.click();
  assert.deepEqual(written, [PREFIXED]);
});

test('the type name is matched in any case, and an upper-case GUID keeps its case', async () => {
  const { mod, document } = await load();
  const lower = copies(holder(document, mod.readableDetailHtml(`filefolder-${U}`)));
  assert.equal(lower[0].dataset.copyGuid, `filefolder-${U}`);
  assert.equal(lower[0].textContent, 'filefolder-3f2a1b4c…');
  const upper = copies(holder(document, mod.readableDetailHtml(`FileFolder-${U.toUpperCase()}`)));
  assert.equal(upper[0].dataset.copyGuid, `FileFolder-${U.toUpperCase()}`);
  assert.equal(upper[0].textContent, 'FileFolder-3F2A1B4C…');
});

test('a type name after a quote in escaped text is taken; one after a space-separated word is taken on its own', async () => {
  const { mod, document } = await load();
  const quoted = copies(holder(document, mod.readableDetailHtml(`"${PREFIXED}"`)));
  assert.equal(quoted[0].dataset.copyGuid, PREFIXED);
  // Documented behaviour: in free text "File Folder-<uuid>" the space ends the word, so "Folder-<uuid>" is copied.
  const spaced = copies(holder(document, mod.readableDetailHtml(`File Folder-${U}`)));
  assert.equal(spaced.length, 1);
  assert.equal(spaced[0].dataset.copyGuid, `Folder-${U}`);
  assert.equal(spaced[0].textContent, 'Folder-3f2a1b4c…');
});
