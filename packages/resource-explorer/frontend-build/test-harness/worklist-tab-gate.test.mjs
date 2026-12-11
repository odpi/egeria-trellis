/** Behavior: a work list's tab strip shows the same per-resource tabs a single resource's would, in that stage and for
 *  the kinds the list holds.
 *
 *  Found live on laz (5b7fc205), a Scouting work list holding one open-data dataset: the strip showed "Context" first,
 *  and Schema Inventory, Value profile and Table preview. Context has been gated to Enrichment since 2026-09-29, and
 *  the three database tabs to databases, but the work-list path (app.js -> worklist.js renderWorkListPane) was handed
 *  every tab and applied neither gate. The single-resource strip (subTabsHtml -> visibleSubTabs) was right.
 *
 *  Real app.js and worklist.js against a jsdom DOM; only fetch is stubbed. Names are SYNTHETIC.
 */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { makeDomEnvironment, ensureLoaderRegistered } from './dom-harness.mjs';

function stubServer() {
  globalThis.fetch = async (url) => {
    const u = String(url);
    const ok = (b) => ({ ok: true, status: 200, json: async () => b });
    if (u.includes('/questions')) return ok({ questions: [] });
    if (u.includes('/api/analyses')) return ok([]);
    return ok(u.includes('/filesystems') || u.includes('/projects') || u.includes('/databases') ? [] : {});
  };
}

async function setUp() {
  const { document, window } = makeDomEnvironment();
  stubServer();
  ensureLoaderRegistered();
  globalThis.location = window.location;
  globalThis.history = window.history;
  window.matchMedia = window.matchMedia || (() => ({ matches: false, addEventListener() {}, removeEventListener() {} }));
  const app = await import('/static/next/app.js');
  const wl = await import('/static/next/worklist.js');
  return { app, wl, document };
}

/** The strip's per-resource labels, as renderWorkListPane draws them for `stage` and a list of `members`. */
async function stripOf(stage, entityType, members) {
  const { app, wl, document } = await setUp();
  wl.grid.workList = { slug: 'trial_list', display_name: 'trial list', entity_type: entityType, members };
  const el = document.createElement('div');
  document.body.appendChild(el);
  await wl.renderWorkListPane({ el, stage, stageLabel: stage, subTabs: app.workListTabsFor(stage), perspectives: [], analyses: [], onExit() {} });
  const strip = el.firstElementChild;
  return [...strip.querySelectorAll('span[title]')].map((s) => s.textContent.trim());
}

const DB_TABS = ['Schema Inventory', 'Value profile', 'Table preview'];

test('a Scouting work list of one dataset shows no Context and no database-only tabs', async () => {
  const labels = await stripOf('scouting', 'open_data', [{ entity_slug: 'trial_ds', entity_type: 'open_data' }]);
  assert.deepEqual(labels, ['Questions', 'Survey & analyses', 'By analysis', 'Disposition']);
});

test('an Enrichment work list shows Context first, as a single resource does there', async () => {
  const labels = await stripOf('enrichment', 'repo', [{ entity_slug: 'trial_repo', entity_type: 'repo' }]);
  assert.equal(labels[0], 'Context');
  assert.ok(!DB_TABS.some((t) => labels.includes(t)), 'a repo list has no database tabs');
});

test('the database tabs show on a list that holds a database, and only then', async () => {
  const db = await stripOf('scouting', 'database', [{ entity_slug: 'trial_db', entity_type: 'database' }]);
  assert.deepEqual(db.filter((t) => DB_TABS.includes(t)), DB_TABS);
  assert.ok(!db.includes('Context'));
  const mixed = await stripOf('scouting', 'repo', [{ entity_slug: 'r1', entity_type: 'repo' }, { entity_slug: 'd1', entity_type: 'database' }]);
  assert.deepEqual(mixed.filter((t) => DB_TABS.includes(t)), DB_TABS, 'one database among the members is enough');
  const fs = await stripOf('scouting', 'filesystem', [{ entity_slug: 'f1' }]);
  assert.ok(!DB_TABS.some((t) => fs.includes(t)), "a member with no entity_type takes the list's kind");
});

test("the work list's tabs in each stage are the single-resource strip's, less the leading tabs", async () => {
  const { app } = await setUp();
  for (const stage of ['scouting', 'discovery', 'assessment', 'analysis', 'enrichment', 'understanding', 'curate', 'automate']) {
    const ids = app.workListTabsFor(stage).map((t) => t.id);
    assert.equal(ids.includes('context'), stage === 'enrichment', stage);
  }
});
