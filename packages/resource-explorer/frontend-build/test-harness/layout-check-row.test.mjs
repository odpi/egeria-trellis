/** The layout check's row, before Resource Explorer's own check has run: it says which check has not run, and where Compare with Egeria is. */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { ensureLoaderRegistered, makeDomEnvironment } from './dom-harness.mjs';

ensureLoaderRegistered();
makeDomEnvironment();

test('a stored comparison is not taken for this check, nor this check for the comparison', async () => {
  const m = await import('/static/next/fs-step-results.js');
  const step = { kind: 'analysis', analysis_id: 'fs_layout_conformance' };
  const fn = (s, v) => m.stepResult(v, s);
  const view = (chosen, profiles) => ({ derived: { steps: [{ analysis_id: 'fs_layout_conformance', installed: true, run: '' }] }, layout_profiles: { chosen }, layout_compare: { profiles } });
  assert.match(fn(step, view([], [])).words, /choose a layout first/);
  assert.match(fn(step, view(['cae-sweep'], [{ stored: false }])).words, /own check has not run · Compare with Egeria is under Layout profiles/);
  assert.match(fn(step, view(['cae-sweep'], [{ stored: true }])).words, /own check has not run · Compare with Egeria has a result, under Layout profiles/);
});
