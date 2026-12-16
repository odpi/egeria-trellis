/** Admin, Prefect: a cancel that is refused says why on the button. Real jsdom render of admin/prefect.js. */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { makeDomEnvironment, ensureLoaderRegistered } from './dom-harness.mjs';

const tick = () => new Promise((r) => setTimeout(r, 15));
const WHY = 'Only the person who asked for this run can cancel it';

test('a refused cancel says why on its button, which can be pressed again', async () => {
  const { document } = makeDomEnvironment();
  ensureLoaderRegistered();
  const posts = [];
  globalThis.fetch = async (url, opts = {}) => {
    const u = String(url);
    const reply = (status, body) => ({ ok: status < 400, status, statusText: '', json: async () => body, text: async () => JSON.stringify(body) });
    if (opts.method === 'POST') { posts.push(u); return reply(403, { detail: WHY }); }
    if (u.startsWith('/api/prefect/status')) return reply(200, { reachable: true, api_url: 'http://p/api', ui_url: 'http://p' });
    if (u.startsWith('/api/prefect/flow-runs')) return reply(200, { flow_runs: [{ id: 'f1', slug: 'demo', step: 'x', state: 'RUNNING' }] });
    throw new Error(`_UNSTUBBED_FETCH ${u}`);
  };
  const host = document.createElement('div');
  document.body.appendChild(host);
  const pane = await import('/static/next/admin/prefect.js');
  await pane.renderPrefect(host);
  await tick();
  const button = host.querySelector('[data-cancel="f1"]');
  button.click();
  await tick();
  document.querySelector('[data-confirm-yes]').click();
  await tick(); await tick();
  assert.deepEqual(posts, ['/api/prefect/flow-runs/f1/cancel']);
  assert.ok(button.textContent.startsWith('Not cancelled: ') && button.textContent.includes(WHY), button.textContent);
  assert.equal(button.disabled, false);
});
