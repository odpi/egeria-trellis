/** Behaviour: Admin > Observe > Analytic steps names each step package that did not load, with why, and still lists the
 *  ones that did. A left-out step is "Not available", never a result. Real module; only fetch is stubbed. */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { makeDomEnvironment, ensureLoaderRegistered } from './dom-harness.mjs';

const text = (el) => el.textContent.replace(/\s+/g, ' ').trim();
const ok = (body) => ({ ok: true, status: 200, json: async () => body });

async function draw(answer) {
  const { document, window } = makeDomEnvironment();
  globalThis.fetch = async (url) => (String(url).startsWith('/api/analyses/step-packages') ? answer : ok({}));
  ensureLoaderRegistered();
  globalThis.location = window.location;
  globalThis.history = window.history;
  (await import('/static/re-api.js')).clearCache();
  const pane = await import('/static/next/admin/step_packages.js');
  const host = document.createElement('div');
  document.body.appendChild(host);
  await pane.renderStepPackages(host);
  return host;
}

const GONE = { entry_point: 'bad_step', package: 'probe-bad', version: '1.0', why: "it needs the Python module 'x<y>', which is not installed here" };
const GOOD = { step: 'hub_tables', version: '0.1.0', resource_types: ['database'] };

test('a package that did not load is named with why, beside the steps that did', async () => {
  const host = await draw(ok({ steps: [GOOD], left_out: [GONE], refused: [] }));
  const gone = text(host.querySelector('[data-step-left-out]'));
  assert.match(gone, /^bad_step · probe-bad 1\.0 could not be loaded: it needs the Python module 'x<y>'/);
  assert.match(text(host), /Not available · 1/);
  assert.match(text(host.querySelector('[data-step-loaded]')), /^hub_tables · 0\.1\.0 · databases$/);
  assert.doesNotMatch(text(host), /not measured|nothing found|Every installed package loaded/i);
});

test('all good says so; a step Egeria is not offered says why', async () => {
  const host = await draw(ok({ steps: [GOOD], left_out: [], refused: [{ step: 'fs_x', entity_type: 'filesystem', why: 'emits Y' }] }));
  assert.ok(host.querySelector('[data-step-none-left-out]'));
  assert.match(text(host.querySelector('[data-step-refused]')), /^fs_x · file systems emits Y$/);
});

test('all broken says that none could be loaded, not that none are installed', async () => {
  const host = await draw(ok({ steps: [], left_out: [GONE], refused: [] }));
  assert.match(text(host), /No added step could be loaded/);
  assert.doesNotMatch(text(host), /No added steps are installed/);
});

test('a refused read says so, never an empty pane', async () => {
  const host = await draw({ ok: false, status: 403, json: async () => ({ detail: 'admin only' }), text: async () => 'admin only' });
  assert.match(text(host), /^Could not read the steps/);
});
