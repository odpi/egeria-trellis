/** A Run press on each open data question row whose check is built and wired: the price is read and shown before the
 *  press can be made; the scope check offers the profile first when it has not run, and runs the two in turn; each run is
 *  queued and watched, and the panel rereads the stored result when it ends. Real open-data-questions.js, a fake fetch. */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { ensureLoaderRegistered, makeDomEnvironment } from './dom-harness.mjs';

ensureLoaderRegistered();
const { document } = makeDomEnvironment();

const row = (id, analysis, run, extra = {}) => ({ id, kind: 'open_data', question: `Question ${id}`, stage: 'Discovery',
  state: 'unrun', answer: '', words: 'Not run on this dataset yet', analysis_ids: [analysis], ...(run ? { run } : {}), ...extra });

const QUESTIONS = {
  total: 3, answered: 0, partial: 0, stages: [{ stage: 'Discovery', total: 3, answered: 0, partial: 0 }], not_applicable: [],
  questions: [
    row('Q-0156', 'od_scope', { analysis_id: 'od_scope', label: 'Run', first: { analysis_id: 'external_data_profile',
      name: 'the profile', words: 'the scope check reads the profile, which has not run on this dataset' } }),
    row('Q-0154', 'od_cadence_kept', { analysis_id: 'od_cadence_kept', label: 'Run again', first: null }),
    row('Q-0153', 'od_future', null, { state: 'no_reader' }),
  ],
};
const PRICES = { od_scope: '1 dataset · no portal call', od_cadence_kept: '1 dataset · no portal call',
  external_data_profile: '1 dataset × 2 calls = 2 calls' };

/** A fake server: records every call; `runs` says how each queued run ends. */
function fakeServer({ priceFails = false, ends = {}, lost = false } = {}) {
  const calls = [];
  let reads = 0;
  globalThis.fetch = async (url, opts = {}) => {
    const u = String(url);
    const method = (opts.method || 'GET').toUpperCase();
    calls.push(`${method} ${u}`);
    const ok = (body) => ({ ok: true, status: 200, json: async () => body, text: async () => JSON.stringify(body) });
    let m;
    if ((m = u.match(/\/analyses\/([^/]+)\/price$/))) {
      if (priceFails) return { ok: false, status: 500, json: async () => ({ detail: 'price route down' }), text: async () => '' };
      return ok({ analysis_id: m[1], priced: true, calls: 0, line: PRICES[m[1]] });
    }
    if ((m = u.match(/\/analyses\/([^/]+)\/run/))) return ok({ status: 'started', analysis_id: m[1], activity_id: `act-${m[1]}`, run_id: 1 });
    if (lost && u.includes('/api/activity/')) return { ok: false, status: 404, json: async () => ({ detail: 'no such entry' }), text: async () => '' };
    if ((m = u.match(/\/api\/activity\/act-(.+)$/))) return ok({ id: `act-${m[1]}`, status: ends[m[1]] || 'ok', summary: `${m[1]} ended`, detail: '' });
    if (u.endsWith('/questions')) { reads += 1; return ok(QUESTIONS); }
    return ok({});
  };
  return { calls, reads: () => reads };
}

async function mount(server) {
  const mod = await import('/static/next/open-data-questions.js');
  const host = document.createElement('div');
  document.body.appendChild(host);
  await mod.mountQuestions(host, 'water');
  return { host, mod, server };
}
const settle = async () => { for (let i = 0; i < 20; i += 1) await new Promise((r) => setTimeout(r, 0)); };

test('a press only on rows whose check is built and wired; the label says Run or Run again', async () => {
  const { host } = await mount(fakeServer());
  assert.ok(host.querySelector('[data-od-question="Q-0156"] [data-od-run-press]'));
  assert.equal(host.querySelector('[data-od-question="Q-0154"] [data-od-run-press]').textContent.trim(), 'Run again');
  assert.equal(host.querySelector('[data-od-question="Q-0153"] [data-od-run]'), null, 'no reader yet: no press');
});

test('the price is shown before the press, and the press is off until it is', async () => {
  const mod = await import('/static/next/open-data-questions.js');
  const html = mod.runHtml(QUESTIONS.questions[1]);
  assert.match(html, /data-od-run-press[^>]*disabled/, 'drawn off: no price read yet');
  const { host } = await mount(fakeServer());
  const box = host.querySelector('[data-od-question="Q-0154"] [data-od-run]');
  assert.equal(box.querySelector('[data-od-run-price]').textContent, 'Price: 1 dataset · no portal call');
  assert.equal(box.querySelector('[data-od-run-press]').disabled, false);
});

test('a price that cannot be read leaves the press off, and says why', async () => {
  const { host } = await mount(fakeServer({ priceFails: true }));
  const box = host.querySelector('[data-od-question="Q-0154"] [data-od-run]');
  assert.equal(box.querySelector('[data-od-run-press]').disabled, true);
  assert.match(box.querySelector('[data-od-run-price]').textContent, /price could not be read, so this cannot be pressed/);
});

test('the scope check offers the profile first, priced, and names why', async () => {
  const { host } = await mount(fakeServer());
  const box = host.querySelector('[data-od-question="Q-0156"] [data-od-run]');
  assert.match(box.querySelector('[data-od-run-first]').textContent, /reads the profile, which has not run on this dataset/);
  assert.equal(box.querySelector('[data-od-run-press]').textContent.trim(), 'Run the profile, then this');
  assert.equal(box.querySelector('[data-od-run-price]').textContent,
    'Price: 1 dataset × 2 calls = 2 calls for the profile, then 1 dataset · no portal call');
});

test('the press runs the profile, then the check, in turn, and rereads the stored result', async () => {
  const server = fakeServer();
  const { host } = await mount(server);
  const before = server.reads();
  host.querySelector('[data-od-question="Q-0156"] [data-od-run-press]').click();
  await settle();
  const runs = server.calls.filter((c) => c.startsWith('POST ') && c.includes('/run'));
  assert.equal(runs.length, 2);
  assert.match(runs[0], /\/analyses\/external_data_profile\/run\?pressed_on=Questions$/);
  assert.match(runs[1], /\/analyses\/od_scope\/run/);
  assert.equal(server.reads(), before + 1, 'the panel reread once both ended');
});

test('a profile that ends in error stops there, in its own words; the check is not started', async () => {
  const server = fakeServer({ ends: { external_data_profile: 'error' } });
  const { host } = await mount(server);
  const box = host.querySelector('[data-od-question="Q-0156"] [data-od-run]');
  box.querySelector('[data-od-run-press]').click();
  await settle();
  assert.equal(server.calls.filter((c) => c.includes('/od_scope/run')).length, 0);
  assert.match(box.querySelector('[data-od-run-state]').textContent, /the profile ended error: external_data_profile ended; this check was not started/);
});

test('a check with nothing to run first queues only itself', async () => {
  const server = fakeServer();
  const { host } = await mount(server);
  host.querySelector('[data-od-question="Q-0154"] [data-od-run-press]').click();
  await settle();
  const runs = server.calls.filter((c) => c.startsWith('POST ') && c.includes('/run'));
  assert.deepEqual(runs.map((c) => c.match(/analyses\/([^/]+)\/run/)[1]), ['od_cadence_kept']);
});

test('a check that ends in error keeps its own words; the row is not redrawn as not run', async () => {
  const server = fakeServer({ ends: { od_cadence_kept: 'error' } });
  const { host } = await mount(server);
  const before = server.reads();
  const box = host.querySelector('[data-od-question="Q-0154"] [data-od-run]');
  box.querySelector('[data-od-run-press]').click();
  await settle();
  assert.equal(server.reads(), before, 'no reread: a failed run stores nothing');
  assert.match(box.querySelector('[data-od-run-state]').textContent, /ended error: od_cadence_kept ended; nothing was stored/);
  assert.equal(box.querySelector('[data-od-run-press]').disabled, false, 'it can be pressed again');
});

test('a run that was queued and then could not be followed is not said as not started', async () => {
  const server = fakeServer({ lost: true });
  const { host } = await mount(server);
  const box = host.querySelector('[data-od-question="Q-0154"] [data-od-run]');
  box.querySelector('[data-od-run-press]').click();
  await settle();
  const said = box.querySelector('[data-od-run-state]').textContent;
  assert.match(said, /queued, and then this page could not follow the run/);
  assert.doesNotMatch(said, /not started/);
});
