/** Byte identity of the resource header against MAIN (BRIEF-RE-REACH-PROVENANCE-2026-11-30; the Architect's STOP-2
 *  ruling, item 3): with no reach field and no lab flag, a file system's, a database's and a repository's header is the
 *  exact string main 7f7b96c9 rendered. Unset reach and lab add zero characters.
 *
 *  Record mode is the absence of `reach-header-base-7f7b96c9.json` beside this file: run on the base, the test writes the
 *  recording to the system temp folder (never into the working tree) and skips, naming it; that file is then copied into
 *  the patch. With it present the test compares, string for string.
 *
 *  Real app.js against a jsdom DOM; only fetch is stubbed.
 */
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';
import { makeDomEnvironment, ensureLoaderRegistered } from './dom-harness.mjs';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const NAME = 'reach-header-base-7f7b96c9.json';
const EXPECTED = path.join(HERE, NAME);

function env() {
  const { document, window } = makeDomEnvironment();
  globalThis.fetch = async (url) => {
    const u = String(url);
    const ok = (b) => ({ ok: true, status: 200, json: async () => b });
    return ok(u.includes('/groups') || u.includes('/projects/') || u.includes('/databases/') || u.includes('/filesystems') ? [] : {});
  };
  ensureLoaderRegistered();
  globalThis.location = window.location;
  globalThis.getComputedStyle = window.getComputedStyle.bind(window);
  globalThis.history = window.history;
  window.matchMedia = window.matchMedia || (() => ({ matches: true, addEventListener() {}, removeEventListener() {} }));
  return { document, window };
}

async function headerHtml(resourceType, row) {
  env();
  const api = await import('/static/re-api.js');
  api.clearCache();
  const app = await import('/static/next/app.js');
  app.state.resourceType = resourceType;
  const list = { filesystem: 'filesystems', db: 'databases', repo: 'projects' }[resourceType];
  app.state[list] = [{ slug: 'r1', display_name: 'R1', disposition: 'undecided', ...row }];
  app.state.selectedSlug = 'r1';
  app.state.workingSet = new Set();
  app.state.me = { user_id: 'dan' };
  app.state.overview = null;
  return app.resourceHeaderHtml('r1');
}

/** The rows main knows how to draw: none carries a reach field or the lab flag. */
const CASES = {
  'filesystem.bare': ['filesystem', {}],
  'filesystem.described': ['filesystem', { description: 'a description' }],
  'filesystem.s3': ['filesystem', { protocol: 's3', bucket: 'lake', location: 's3://lake/' }],
  'filesystem.surveyed': ['filesystem', { last_surveyed_at: '2026-11-30T10:00:00Z', is_published: true }],
  'db.bare': ['db', {}],
  'db.described': ['db', { description: 'orders' }],
  'repo.bare': ['repo', {}],
};

const UNSET = { reach_mode: '', reach_host: '', mount_kind: '', copied_at: '', copy_source: '', lab_no_egeria: false };

async function render() {
  const out = {};
  for (const [key, [kind, row]] of Object.entries(CASES)) out[key] = await headerHtml(kind, row);
  return out;
}

/** "surveyed <n>d ago" moves with the clock; the comparison is about the markup, so the age words are pinned. */
const pinAge = (html) => html.replace(/<span class="tnum">[^<]*<\/span>/g, '<span class="tnum">AGE</span>');

test('unset reach and lab add zero characters to the header: the exact string main rendered', async (t) => {
  const now = await render();
  if (!fs.existsSync(EXPECTED)) {
    const recorded = path.join(os.tmpdir(), NAME);
    fs.writeFileSync(recorded, JSON.stringify(Object.fromEntries(Object.entries(now).map(([k, v]) => [k, pinAge(v)])), null, 1) + '\n');
    t.skip(`recorded ${recorded} (${Object.keys(now).length} headers): this is the base run`);
    return;
  }
  const expected = JSON.parse(fs.readFileSync(EXPECTED, 'utf8'));
  assert.deepEqual(Object.keys(now).sort(), Object.keys(expected).sort());
  for (const [key, [kind, row]] of Object.entries(CASES)) {
    assert.equal(pinAge(now[key]), expected[key], `${key}: as main drew it`);
    // the same row with every new field explicitly unset draws the same string
    assert.equal(pinAge(await headerHtml(kind, { ...row, ...UNSET })), expected[key], `${key}: fields explicitly unset`);
  }
});
