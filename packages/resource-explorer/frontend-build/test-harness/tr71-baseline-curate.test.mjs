/** Behavior: TR-71 T71-6 S0, the measuring stick for Curate (2026-12-12). Offline, fixtures only, no browser, no live RE.
 *
 *  The T71-0 baseline (tr71-baseline.test.mjs) counts the file-system Survey card. This extends it to Curate: for each kind
 *  (repository, database, file system) and each of its Curate tabs, the real app is mounted against a stub server with
 *  SYNTHETIC fixtures, Curate is opened, the tab is pressed, and what a person can see on that tab is counted twice:
 *    folded   as Curate opens it (sections closed or open as they start; a closed section shows its summary only);
 *    opened   with every section on the tab opened (a <details> section, and the scope section's own fold), and what
 *             opening it reads drawn, until nothing more opens. Rows are not expanded and menus are not opened.
 *  A control is anything a person can press, type into or choose: a button, a visible input (a checkbox and a radio
 *  included), a select, a textarea, a section's summary line, and a link. Hidden elements are not counted, and a row
 *  press shown only on hover or keyboard focus is counted apart, as on_hover (S5). Each count is
 *  given by type too, so a later slice can say which kind of control it removed.
 *
 *  The fixtures carry a few rows on purpose (on every kind two tags, two groups, one rating and one note; two repository
 *  components and one branch; three database schemas and one data-class match; three folder descriptions and one
 *  data-class proposal), so the counts include the per-row controls those rows draw; `rows` says how
 *  many rows each fixture has. The numbers are written to tr71-baseline-curate.json beside this file and asserted against it,
 *  so each T71-6 slice moves them deliberately or not at all. The gate (Dan, 2026-12-12): under 20 at first view (folded) on
 *  every tab for every kind. It is recorded here (`under_20_at_first_view`), not asserted: S0 measures, the slices change it.
 *  Record mode: run with TR71_RECORD=1 to rewrite the JSON.
 */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { readFileSync, writeFileSync, existsSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import { wait, TAB_OF, KINDS, REAL_ROWS, mount, curateTabs, panelOf } from './curate-kinds-kit.mjs';

/** The owner's gate (decision 4, 2026-12-12): fewer than this many controls at first view. */
const GATE = 20;
/** Tabs over the gate on the real shape, each with why, for the owner's review (2026-12-12: "we need to review").
 *  Nothing else may be over: a new tab over the gate fails this test. */
const KNOWN_OVER = {
  'database structure': 'the data-class review draws Confirm and Reject on each of its first 20 rows (40 controls); '
    + 'S5 moved per-row Accept/Reject behind hover or focus for the repository tree only',
};

const HERE = path.dirname(fileURLToPath(import.meta.url));
const OUT = path.join(HERE, 'tr71-baseline-curate.json');
/* ── what a person can see, and how many controls ────────────────────────────────────────────────────────────── */

const CONTROL = { button: 'button', input: 'input:not([type="hidden"])', select: 'select', textarea: 'textarea', summary: 'summary', link: 'a[href]' };

/** A copy of `panel` as a person sees it: a closed section keeps only its summary; anything hidden is gone. */
function visible(panel) {
  const root = panel.cloneNode(true);
  root.removeAttribute('hidden');
  root.querySelectorAll('[hidden]').forEach((el) => el.remove());
  root.querySelectorAll('details:not([open])').forEach((d) => [...d.children].filter((c) => c.tagName !== 'SUMMARY').forEach((c) => c.remove()));
  return root;
}

/** A control's name: its first data-* attribute (what the code calls it), else its tag and type. Words and dates are
 *  left out, so the list stays the same from run to run. */
function nameOf(el) {
  const data = [...el.attributes].map((a) => a.name).find((n) => n.startsWith('data-'));
  return data ? data.slice(5) : `${el.tagName.toLowerCase()}${el.type && el.tagName === 'INPUT' ? `:${el.type}` : ''}`;
}

function count(panel, { names = false } = {}) {
  const root = visible(panel);
  // T71-6 S5: a row's Accept/Reject that shows only on hover or keyboard focus (data-reveal="hover") is not in view at
  // first sight; it is counted on its own, as on_hover, and left out of `controls`.
  const onHover = root.querySelectorAll('[data-reveal="hover"]').length;
  root.querySelectorAll('[data-reveal="hover"]').forEach((el) => el.remove());
  const by = Object.fromEntries(Object.entries(CONTROL).map(([k, sel]) => [k, root.querySelectorAll(sel).length]));
  const out = { controls: Object.values(by).reduce((a, n) => a + n, 0), by_type: by, on_hover: onHover };
  if (names) out.names = [...root.querySelectorAll(Object.values(CONTROL).join(', '))].map(nameOf);
  return out;
}

async function openEverything(document, id) {
  for (let round = 0; round < 4; round += 1) {
    const panel = panelOf(document, id);
    const closed = [...panel.querySelectorAll('details:not([open])')].filter((d) => !d.closest('[hidden]'));
    // the scope section folds with its own press, not a <details> (curate-scope.js data-scope-collapse)
    const folds = [...panel.querySelectorAll('[data-scope-collapse][aria-expanded="false"]')].filter((b) => !b.closest('[hidden]'));
    if (!closed.length && !folds.length) return;
    for (const d of closed) { d.open = true; d.dispatchEvent(new d.ownerDocument.defaultView.Event('toggle')); }
    for (const b of folds) b.click();
    await wait(400);
  }
}

async function measure(kind, shape = 'small') {
  const out = {};
  // folded: each tab as Curate opens it, pressed in a fresh mount so one tab's opened sections never fold another's
  const tabs = curateTabs((await mount(kind, { shape })).app);
  for (const id of tabs) {
    const { document, app } = await mount(kind, { shape });
    if (app.state.subTab !== id) { document.querySelector(`[data-subtab="${id}"]`).click(); await wait(400); }
    assert.equal(app.state.subTab, id, `${kind}: the ${id} tab is open`);
    out[TAB_OF[id]] = { folded: count(panelOf(document, id), { names: true }) };
    await openEverything(document, id);
    out[TAB_OF[id]].opened = count(panelOf(document, id));
  }
  return { tabs: tabs.map((id) => TAB_OF[id]), rows: shape === 'real' ? REAL_ROWS[kind] : KINDS[kind].rows, by_tab: out };
}

/** The first-view count per kind and tab, and whether each is under the gate. */
const firstViewOf = (kinds) => Object.fromEntries(Object.entries(kinds).map(([k, m]) =>
  [k, Object.fromEntries(Object.entries(m.by_tab).map(([t, c]) => [t, c.folded.controls]))]));
const underOf = (firstView) => Object.fromEntries(Object.entries(firstView).map(([k, tabs]) =>
  [k, Object.fromEntries(Object.entries(tabs).map(([t, n]) => [t, n < GATE]))]));

test('T71-6 S0: Curate\'s controls per kind and tab, folded and opened', async () => {
  const kinds = {};
  for (const kind of Object.keys(KINDS)) kinds[kind] = await measure(kind);
  const firstView = firstViewOf(kinds);
  const real = {};
  for (const kind of Object.keys(KINDS)) real[kind] = await measure(kind, 'real');
  const realFirst = firstViewOf(real);
  const result = {
    note: 'T71-6 S0 baseline of Curate: per kind and tab, folded (as Curate opens it) and opened (every section open); '
      + 'controls = buttons, visible inputs, selects, textareas, section summaries and links; synthetic fixtures with the rows '
      + 'listed per kind; rewritten with TR71_RECORD=1',
    kinds,
    first_view: firstView,
    under_20_at_first_view: underOf(firstView),
    // The owner's gate (2026-12-12) is measured on the REAL shape: sizes like the resources Curate is used on.
    real: { note: 'the same counts on the real-shape fixtures (curate-kinds-kit.mjs REAL); the gate below is asserted on these',
      kinds: real, first_view: realFirst, under_20_at_first_view: underOf(realFirst) },
  };
  for (const [k, m] of [...Object.entries(kinds), ...Object.entries(real)]) {
    assert.ok(m.tabs.length >= 2, `${k}: Curate has its tabs (${m.tabs.join(', ')})`);
    for (const [t, c] of Object.entries(m.by_tab)) {
      assert.ok(c.folded.controls > 0, `${k} ${t}: something is drawn`);
      assert.ok(c.opened.controls >= c.folded.controls, `${k} ${t}: opening shows at least what was folded`);
    }
  }
  if (process.env.TR71_RECORD || !existsSync(OUT)) writeFileSync(OUT, JSON.stringify(result, null, 1) + '\n');
  assert.deepEqual(result, JSON.parse(readFileSync(OUT, 'utf8')));
  // The gate (owner decision 4, 2026-12-12): under 20 controls at first view, every tab, every kind, on the real shape.
  // A tab known to be over is named in KNOWN_OVER, for the owner's review; it must still be over (so a fix removes it).
  for (const [k, tabs] of Object.entries(realFirst)) {
    for (const [t, n] of Object.entries(tabs)) {
      const known = KNOWN_OVER[`${k} ${t}`];
      if (known) assert.ok(n >= GATE, `${k} ${t}: now ${n}, under ${GATE}: take it out of KNOWN_OVER`);
      else assert.ok(n < GATE, `${k} ${t}: ${n} controls at first view, not under ${GATE}`);
    }
  }
});
