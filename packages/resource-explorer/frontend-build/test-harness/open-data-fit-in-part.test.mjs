/** The shortlist's compare table: "in part" has its own mark, and its row reads as open, not as passed or dropped. */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { ensureLoaderRegistered, makeDomEnvironment } from './dom-harness.mjs';

ensureLoaderRegistered();
const { document } = makeDomEnvironment();

test('a period that fits in part shows its own mark and words, and the row is open', async () => {
  const { winnowHtml } = await import('/static/next/open-data-shortlist.js');
  const cell = (status, words) => ({ status, words });
  const fits = cell('fits', 'ok');
  const host = document.createElement('div');
  host.innerHTML = winnowHtml({ passes: 0, open: 1, dropped: 0, could_not_check: 0, summary: 'none dropped', rows: [{
    title: 'Deaths', verdict: 'open', overlap: { words: '' },
    cells: { license: fits, format: fits, size: fits, place: fits, period: cell('fits_in_part', 'in part, 2015 to 2018 (covers 2011-2018)') } }] });
  const marks = [...host.querySelectorAll('.font-glyph')].map((m) => m.textContent);
  assert.deepEqual(marks, ['✓', '✓', '✓', '◐', '✓']);
  assert.match(host.textContent, /in part, 2015 to 2018/);
  assert.match(host.querySelector('[data-od-fit]').textContent, /open: nothing stated drops it/);
});
