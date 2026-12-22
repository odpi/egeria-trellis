/** A survey Resource Explorer does not run: the row keeps its last real run and says, in the server's words, that the
 *  newest press started nothing. A decision (⊘), never a failure (⚠) and never "ran". */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { makeDomEnvironment, loadAppModule } from './dom-harness.mjs';

const WHEN = new Date(Date.now() - 2 * 86400000).toISOString();
const NOT_RUN = { at: new Date().toISOString(), words: 'Not run: several links <b>lead</b> into one step.' };

async function app() {
  makeDomEnvironment();
  const m = await loadAppModule();
  return { ...m, line: (c) => m.lastRunHtml(c) + m.notRunHtml(c) };      // as the row draws them
}

test('never run, then refused: not yet run, and why', async () => {
  const out = (await app()).line({ last_not_run: NOT_RUN });
  assert.match(out, /not yet run/);
  assert.match(out, /data-not-run/);
  assert.ok(out.includes('⊘') && out.includes('several links &lt;b&gt;lead'), out);
  assert.ok(!out.includes('⚠'), out);
});

test('an earlier real run keeps its tick beside the refusal', async () => {
  const out = (await app()).line({ last_run_at: WHEN, last_run_status: 'ok', last_not_run: NOT_RUN });
  assert.ok(out.includes('✓') && /ran /.test(out) && out.includes('data-not-run'), out);
});

test('no refusal: nothing is added', async () => {
  assert.ok(!(await app()).line({ last_run_at: WHEN, last_run_status: 'ok' }).includes('data-not-run'));
});

test('the launch note reads the words from the persisted entry only', async () => {
  const { notRunWords } = await app();
  assert.equal(notRunWords({ status: 'cancelled', detail: JSON.stringify({ not_run: 'Not run: x' }) }), 'Not run: x');
  assert.equal(notRunWords({ status: 'cancelled', detail: '{"errors": []}' }), '');
  assert.equal(notRunWords({ detail: 'plain text' }), '');
  assert.equal(notRunWords(null), '');
});
