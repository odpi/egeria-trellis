/** Behavior: TR-107 S1 R3 (2026-11-29), the data-class match card lists only what is proposed.
 *
 *  Real fs-survey.js (classMatchHtml) and curate-bands.js against a jsdom DOM; only fetch is stubbed. Synthetic names only.
 *
 *  - classMatchHtml: matched and partial_match are the Proposals table; unmatched_patterned is in its own folded list
 *    ("Patterned, no data class"); no_match is only counted in the run's words, never listed;
 *  - PROPOSED_VERDICTS mirrors file_class_match.PROPOSED_VERDICTS;
 *  - Curate's band: "showing N of M matches" when the run cut matches; an old run's count is said as columns; one line
 *    counts the patterned columns.
 */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { makeDomEnvironment, ensureLoaderRegistered } from './dom-harness.mjs';

const text = (el) => el.textContent.replace(/\s+/g, ' ').trim();
const cells = (tr) => [...tr.querySelectorAll('td')].map(text).join(' ');

const M = (over) => ({ file_path: 'd/a.csv', column: 'c1', verdict: 'matched', established: true, confidence: 90,
  matched_display_name: 'S1 Class', detected_patterns: [], privacy_relevant: false, header_suspect: false,
  statement: 'synthetic statement', ...over });
const RUN = { profile_run: '2026-11-29T00:00:00', ran_at: '2026-11-29T00:05:00', columns: 5, files: 1,
  words: '5 columns of 1 profiled file examined · 2 columns match a data class · 1 column matched no class', stale: false,
  rule: 'every match is a proposal · a person confirms it; nothing is published to Egeria',
  matches: [M(), M({ column: 'c2', verdict: 'partial_match', matched_display_name: 'S1 Other' }),
    M({ column: 'c3', verdict: 'unmatched_patterned', established: true, matched_display_name: '', detected_patterns: ['uuid'], privacy_relevant: true }),
    M({ column: 'c4', verdict: 'unmatched_patterned', established: true, matched_display_name: '', detected_patterns: ['iban'] }),
    M({ column: 'c5', verdict: 'no_match', established: true, matched_display_name: '' })],
  name_signals: [], name_signal_files: 0, file_outcomes: { sampled: 1 } };

async function load() {
  const { document, window } = makeDomEnvironment();
  ensureLoaderRegistered();
  globalThis.fetch = async () => ({ ok: true, status: 200, json: async () => ({}) });
  globalThis.location = window.location;
  globalThis.getComputedStyle = window.getComputedStyle.bind(window);
  globalThis.history = window.history;
  const fs = await import('/static/next/fs-survey.js');
  const bands = await import('/static/next/stages/curate-bands.js');
  const host = document.createElement('div');
  document.body.appendChild(host);
  return { host, fs, bands };
}

test('classMatchHtml: matched and partial_match listed; unmatched_patterned folded apart; no_match only counted', async () => {
  const { host, fs } = await load();
  host.innerHTML = fs.classMatchHtml({ price: { priced: true, words: 'priced' }, run: RUN });
  const proposals = [...host.querySelectorAll('[data-fs-measure-table="class-match"] tbody tr')].map(cells);
  assert.equal(proposals.length, 2);
  assert.match(proposals[0], /d\/a\.csv c1 matches S1 Class/);
  assert.match(proposals[1], /d\/a\.csv c2 partly matches S1 Other/);
  const fold = host.querySelector('[data-fs-class-patterned]');
  assert.equal(fold.tagName, 'DETAILS', 'the patterned list is folded');
  assert.equal(fold.open, false);
  assert.match(text(fold.querySelector('summary')), /^Patterned, no data class · 2$/);
  const patterned = [...fold.querySelectorAll('[data-fs-measure-table="class-patterned"] tbody tr')].map(cells);
  assert.deepEqual(patterned.map((r) => r.split(' ')[1]), ['c3', 'c4']);
  assert.ok(!text(host).includes(' c5 '), 'no_match is never listed');
  assert.match(text(host.querySelector('[data-fs-class-words]')), /1 column matched no class/, 'no_match is a count in the words');
  assert.deepEqual([...fs.PROPOSED_VERDICTS].sort(), ['matched', 'partial_match']);
});

test('classMatchHtml: a run with no proposals and no patterned columns draws neither table', async () => {
  const { host, fs } = await load();
  host.innerHTML = fs.classMatchHtml({ price: { priced: true, words: 'priced' }, run: { ...RUN, matches: [M({ verdict: 'no_match', matched_display_name: '' })] } });
  assert.equal(host.querySelector('[data-fs-measure-table="class-match"]'), null);
  assert.equal(host.querySelector('[data-fs-class-patterned]'), null);
});

const SECTION = (over) => ({ kind: 'fs_data_class', run: 'm1', gone: [], not_kept: 0, proposed: 2, confirmed: 0, rejected: 0, to_review: 2,
  items: [{ key: 'd/a.csv::c1::DataClass::S1 Class', file: 'd/a.csv', column: 'c1', data_class: 'S1 Class', verdict: null },
    { key: 'd/a.csv::c2::DataClass::S1 Other', file: 'd/a.csv', column: 'c2', data_class: 'S1 Other', verdict: null }], ...over });
const REVIEW = (classes) => ({ folders: { kind: 'fs_folder_description', items: [], gone: [], not_kept: 0, proposed: 0, confirmed: 0, rejected: 0, to_review: 0 },
  classes, to_review: 2, confirmed: 0, proposed: 2, stays: 'stays' });
const SHOWN = { folders: { n: 25, g: 25 }, classes: { n: 25, g: 25 } };
const heading = (host) => text(host.querySelector('[data-review-list="classes"] .uppercase'));

test('Curate: the matches the run cut are said as "showing N of M matches"; none cut says nothing', async () => {
  const { host, bands } = await load();
  host.innerHTML = bands.filesystemReviewHtml(REVIEW(SECTION({ not_kept: 120, matched_not_kept: 20 })), SHOWN, true, true);
  assert.match(heading(host), /showing 2 of 22 matches; the rest were not kept by this run/);
  host.innerHTML = bands.filesystemReviewHtml(REVIEW(SECTION({ not_kept: 6, matched_not_kept: 0 })), SHOWN, true, true);
  assert.ok(!/not kept/.test(heading(host)), 'no match was cut: nothing about the columns the run left out');
});

test('Curate: an old run says its count as columns, never as matches', async () => {
  const { host, bands } = await load();
  host.innerHTML = bands.filesystemReviewHtml(REVIEW(SECTION({ not_kept: 7, matched_not_kept: null })), SHOWN, true, true);
  assert.match(heading(host), /7 columns not kept by the run/);
  assert.ok(!/of \d+ matches|more not kept/.test(heading(host)), 'never said as matches');
});

test('Curate: one line counts the patterned columns and links to their list on Analysis', async () => {
  const { host, bands } = await load();
  host.innerHTML = bands.filesystemReviewHtml(REVIEW(SECTION({ patterned: 105 })), SHOWN, true, true);
  const line = host.querySelector('[data-review-patterned]');
  assert.match(text(line), /^105 columns look patterned but match no data class · see the list on Analysis ›$/);
  assert.ok(line.querySelector('[data-review-patterned-link]'));
  host.innerHTML = bands.filesystemReviewHtml(REVIEW(SECTION({ patterned: 0 })), SHOWN, true, true);
  assert.equal(host.querySelector('[data-review-patterned]'), null);
});
