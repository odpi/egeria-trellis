/** Behavior: T71-6 S6, Start's "needs you" lines land on the exact Curate tab and section. Real app.js, its
 *  openFromStart, and the T71-6 kinds kit (small and real shapes), with the links start_summary.py makes
 *  (`_link`, DATA_CLASSES_TAB). What is pinned, per kind:
 *    - "N data classes to review" / "N confirmed data classes to publish" (database, file system) open Structure,
 *      where the review and its Send are, and land on that review, in view (never in a hidden tab panel);
 *    - "not published yet" opens Describe at the publish state;
 *    - "no description yet" opens Describe at its description for a repository; a database or file system has no
 *      description on a Curate tab, so it opens "Edit details…" with the description field focused. */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { wait, mount, KINDS } from './curate-kinds-kit.mjs';

const shown = (el) => { for (let p = el; p; p = p.parentElement) if (p.hidden) return false; return true; };
const SHELL = ['sidebar', 'rail', 'rail-scope', 'scope-slug', 'investigation-name', 'whoami', 'activity-count', 'answered-count', 'question-rows'];

/** The link as start_summary._link makes it: stage curate, a tab, a section. */
const link = (kind, section, tab) => ({ type: KINDS[kind].type, resource: KINDS[kind].slug, stage: 'curate', tab, section });

async function follow(kind, shape, l) {
  const { document, app } = await mount(kind, { shape });
  for (const id of SHELL) if (!document.getElementById(id)) { const d = document.createElement('div'); d.id = id; document.body.appendChild(d); }
  const { SECTION_SELECTORS } = await import('/static/next/start-view.js');
  await app.openFromStart(l);
  await wait(300);
  const target = [...document.querySelectorAll(SECTION_SELECTORS[l.section] || '[data-none]')].find(shown) || null;
  return { document, app, target };
}

const CASES = [
  ['database', 'data-classes', 'curate_structure', '[data-db-review]'],
  ['file_system', 'data-classes', 'curate_structure', '[data-review-list]'],
  ['repository', 'publish', 'curate_describe', '[data-publish-status]'],
  ['database', 'publish', 'curate_describe', '[data-publish-status]'],
  ['file_system', 'publish', 'curate_describe', '[data-publish-status]'],
  ['repository', 'description', 'curate_describe', '[data-curate-describe-head]'],
];
for (const shape of ['small', 'real']) {
  for (const [kind, section, tab, sel] of CASES) {
    test(`${shape} ${kind}: "${section}" opens ${tab} and lands on the section, in view`, async () => {
      const { app, target } = await follow(kind, shape, link(kind, section, tab));
      assert.equal(app.state.stage, 'curate');
      assert.equal(app.state.subTab, tab, 'the tab the work is on');
      assert.ok(target, 'the section is drawn and not in a hidden panel');
      assert.ok(target.matches(sel), `lands on ${sel}`);
      const panel = target.closest('[data-curate-tab-panel]');
      if (panel) assert.equal(panel.hidden, false, 'its tab panel is the one showing');
    });
  }
  for (const kind of ['database', 'file_system']) {
    test(`${shape} ${kind}: "no description yet" opens Edit details at the description`, async () => {
      const { document } = await follow(kind, shape, link(kind, 'description', 'curate_describe'));
      const field = document.querySelector('[data-edit-details] [data-ed="description"]');
      assert.ok(field, 'the Edit details dialog is open');
      assert.equal(document.activeElement, field, 'with the description field focused');
    });
  }
}
