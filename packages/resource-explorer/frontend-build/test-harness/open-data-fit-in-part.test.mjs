/** The shortlist's compare table: "in part" has its own mark, and its row says so. The verdicts and the line above them say why, in the same words. */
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
  assert.equal(host.querySelector('[data-od-fit]').getAttribute('data-od-fit'), 'open', "the server's status is unchanged");
  assert.match(host.querySelector('[data-od-fit]').textContent, /fits in part: period/);
  assert.equal(host.querySelector('[data-od-winnow-summary]').textContent, '1 dataset · 1 fits in part');
});

const row = (title, verdict, cells) => ({ title, verdict, overlap: { words: '' }, cells: Object.fromEntries(
  ['license', 'format', 'size', 'period', 'place'].map((k) => [k, cells[k] || { status: 'not_stated', words: `${k} not stated` }])) });
const c = (status, words = '') => ({ status, words });

test('the verdict says why, by dimension', async () => {
  const { verdictWords } = await import('/static/next/open-data-shortlist.js');
  const said = (cells) => verdictWords(row('x', 'open', cells));
  assert.equal(said({ place: c('does_not_fit', 'states Germany, not France'), format: c('does_not_fit', 'offers PDF, not CSV'), period: c('fits') }),
    "doesn't fit: format, offers PDF, not CSV; place, states Germany, not France");
  assert.equal(said({ place: c('fits'), period: c('fits') }), 'fits what you stated');
  assert.equal(said({ period: c('fits_in_part'), place: c('could_not_check') }), 'fits in part: period; could not check: place');
  assert.equal(said({}), 'no need stated to compare with');
});

test('the summary counts each dataset once and names what did not fit', async () => {
  const { winnowSummary } = await import('/static/next/open-data-shortlist.js');
  const rows = [row('A', 'open', { place: c('fits') }), row('B', 'open', { place: c('fits') }), row('C', 'dropped', { place: c('does_not_fit') }),
    row('D', 'open', { place: c('could_not_check') })];
  assert.equal(winnowSummary(rows), "4 datasets · 2 fit what you stated · 1 could not be fully checked · 1 doesn't fit (place: C)");
  assert.doesNotMatch(winnowSummary(rows), /pass|drop/);
  assert.equal(winnowSummary([row('A', 'open', {})]), '1 dataset · no need stated to compare with');
});
