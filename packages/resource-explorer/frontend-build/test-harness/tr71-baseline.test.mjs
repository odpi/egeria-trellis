/** Behavior: TR-71 T71-0, the measuring stick (2026-12-03). Offline, fixtures only, no browser, no live RE.
 *
 *  Renders the file system's Survey card from fixed SYNTHETIC views for each stage a new file system goes through
 *  (registered → reach checked → walked → profiled → classes matched → derived) and counts, per stage:
 *    controls   the buttons and toggles a person can see (a closed section shows its summary only);
 *    numbers    the digit groups in the visible words (a date counts once, a size is one number);
 *    offered    the presses the card offers at that stage, enabled.
 *  and, for the whole walk, the presses from "registered" to "derived results shown" and the controls visible before the
 *  first useful number. The measured values are written to tr71-baseline.json beside this file and asserted against it, so a
 *  later change moves them deliberately (rules C1-C3: no new numbers, no new controls) or not at all.
 *  Record mode: run with TR71_RECORD=1 to rewrite the JSON.
 */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { readFileSync, writeFileSync, existsSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import { makeDomEnvironment, ensureLoaderRegistered } from './dom-harness.mjs';

ensureLoaderRegistered();
const HERE = path.dirname(fileURLToPath(import.meta.url));
const OUT = path.join(HERE, 'tr71-baseline.json');
const text = (el) => el.textContent.replace(/\s+/g, ' ').trim();

const RE = { state: 're_only', sentence: 'only Resource Explorer can read this path · checked 2026-12-02', checked_date: '2026-12-02', surveyor: 'Resource Explorer', why: '', decided: true, path: '/x/tree' };
const UNCHECKED = { state: 'not_checked', sentence: 'not checked yet', surveyor: '', why: '', decided: false, path: '/x/tree' };
const WALK = { files: 120, subdirectories: 14, total_size_bytes: 4_200_000, file_types: 6, unclassified: 9 };
const base = (over = {}) => ({ state: 'none', reach: UNCHECKED, leads: '', surveyor: '', results: null, price: { priced: false, words: 'not priced' },
  extensions: { led_by: 're', rows: { kept: false, files: 0 } }, file_profiles: null, narrative_docs: null, class_match: null, derived: { steps: [] }, ...over });
const walked = (over = {}) => base({ state: 'measured', reach: RE, leads: RE.surveyor, surveyor: RE.surveyor, surveyed_at: '2026-12-02T10:00:00+00:00',
  report_sentence: 'surveyed by Resource Explorer', detail_lines: [], limits: null, results: { measured: true, counts: WALK, times: { last_modified: '2026-12-01' },
    file_types: [{ name: 'CSV Data File', count: 30 }], extensions: [{ name: 'csv', count: 30 }], inaccessible: { count: 0, listed: [], requested: false } },
  extensions: { led_by: 're', rows: { kept: true, files: 120 }, folders: { folders_with_files: 14, deepest_folder_depth: 3, largest_folders: [], depth_histogram: [] } },
  price: { priced: true, words: 'last walk: 120 files, 4.2 MB · about 1 s' }, ...over });
const FP_PRICE = { walk: true, words: '30 data files, 1.0 MB to read; RE will profile 30; about 1 s' };
const FP_RUN = { run_id: 'r', counts: { files: 30, profiled: 30, by_egeria: 0, by_re: 30, sampled: 0, not_read: 0, not_read_formats: [], not_permitted: 0, over_limit: 0, unreadable: 0, secret_name: 0, link_not_followed: 0, not_installed: 0, egeria_unchecked: 0, submit_failed: 0, submitted: 0, header_suspect: 0, submitted_names: [], submitted_more: 0 },
  words: '30 files profiled (0 by Egeria, 30 by RE), 0 sampled, 0 not read, 0 not permitted', files: [], files_not_shown: 0, publish: null };
const CM_PRICE = { priced: true, columns: 60, files: 30, words: 'matches 60 columns of 30 profiled files' };
const CM_RUN = { ran_at: '2026-12-02T10:30:00', words: '60 columns of 30 profiled files examined', matches: [], name_signals: [], name_signal_files: 0, stale: false, rule: 'every match is a proposal' };
const STEP = (id, ran) => ({ step: id, analysis_id: id, name: id, description: '', intent: 'discovery', installed: true, missing_reason: '', run: ran ? '2026-12-02T11:00:00' : '',
  results: ran ? [{ measure: 'm', state: 'measured', state_words: 'measured', summary: '21 modified within 7 days' }] : [] });
const steps = (ran) => ({ steps: [STEP('fs_activity', ran), STEP('fs_layout_signals', ran)] });
const walkedFp = () => walked({ file_profiles: { price: FP_PRICE, run: null } });
const profiled = () => walked({ file_profiles: { price: FP_PRICE, run: FP_RUN }, class_match: { price: CM_PRICE, run: null }, derived: steps(false) });
const matched = () => ({ ...profiled(), class_match: { price: CM_PRICE, run: CM_RUN } });
const derived = () => ({ ...matched(), derived: steps(true) });

// The stages in the order a new file system goes through them, and the press that moves from one to the next.
const STAGES = [
  ['registered', base(), 'check'],
  ['reach checked', base({ reach: RE, leads: RE.surveyor, surveyor: RE.surveyor }), 'survey'],
  ['walked', walkedFp(), 'profile'],
  ['profiled', profiled(), 'match-classes'],
  ['classes matched', matched(), 'derive'],
  ['derived results shown', derived(), null],
];

function visible(host) {
  const root = host.cloneNode(true);
  root.querySelectorAll('details:not([open])').forEach((d) => [...d.children].filter((c) => c.tagName !== 'SUMMARY').forEach((c) => c.remove()));
  return root;
}
const numbersIn = (s) => (s.match(/\d[\d,.]*/g) || []).length;

test('T71-0: the Survey card baseline, per stage and for the whole walk', async () => {
  const { document, window } = makeDomEnvironment();
  globalThis.fetch = async () => ({ ok: true, status: 200, headers: new Map(), json: async () => ({}), text: async () => '{}' });
  globalThis.location = window.location; globalThis.history = window.history;
  const fs = await import('/static/next/fs-survey.js');
  const stages = [];
  for (const [name, view, next] of STAGES) {
    const host = document.createElement('div');
    host.innerHTML = fs.folderSurveyCardHtml(view, { open: Object.fromEntries(fs.SECTION_KEYS.map((k) => [k, false])) });
    const root = visible(host);
    const buttons = [...root.querySelectorAll('button, input[type="checkbox"], summary')];
    const allOpen = document.createElement('div');          // the presses live in sections: offered = enabled, with every section open
    allOpen.innerHTML = fs.folderSurveyCardHtml(view, { open: Object.fromEntries(fs.SECTION_KEYS.map((k) => [k, true])) });
    const offered = [...new Set([...allOpen.querySelectorAll('button[data-fs-act]:not([disabled])')].map((b) => b.dataset.fsAct))];
    stages.push({ stage: name, controls: buttons.length, presses_offered: offered, numbers: numbersIn(text(root)), next_press: next });
    if (next) assert.ok(offered.includes(next), `${name}: the press "${next}" is offered (${offered.join(', ')})`);
  }
  const presses = stages.filter((s) => s.next_press).map((s) => s.next_press);
  const firstNumber = stages.findIndex((s) => s.numbers > 0);
  const result = {
    note: 'T71-0 baseline of the file-system Survey card, all sections collapsed, synthetic views; rewritten with TR71_RECORD=1',
    stages,
    presses_from_registered_to_derived: presses.length,
    press_order: presses,
    first_stage_with_a_number: stages[firstNumber].stage,
    controls_before_first_number: stages.slice(0, firstNumber + 1).reduce((a, s) => Math.max(a, s.controls), 0),
  };
  if (process.env.TR71_RECORD || !existsSync(OUT)) writeFileSync(OUT, JSON.stringify(result, null, 1) + '\n');
  assert.deepEqual(result, JSON.parse(readFileSync(OUT, 'utf8')));
});
