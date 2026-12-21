/** Behaviour: three of the RE findings from a live run of the file-system stage surveys (2026-12-07).
 *  - the "last survey" tile shows Egeria's Folder Survey once its report is read back, by kind, the newer one winning;
 *  - the CSV profiles wait says its date with the time, and how long Egeria has not answered once that is a day or more;
 *  - a stage survey's Check step carries its place in the survey, like every other step: since T71-1 the server runs the
 *    steps (tests/test_t71_1_server_chain_runs.py asserts the Check row's "(Scouting survey, step 1 of 2)"), so here the
 *    page only starts the one run and drives no step itself.
 *  Real modules; fetch is stubbed only where a module reads at import. */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { makeDomEnvironment, ensureLoaderRegistered } from './dom-harness.mjs';

const text = (el) => el.textContent.replace(/\s+/g, ' ').trim();

async function modules() {
  const { window } = makeDomEnvironment();
  globalThis.fetch = async () => ({ ok: true, status: 200, json: async () => ({}), text: async () => '' });
  ensureLoaderRegistered();
  globalThis.location = window.location;
  globalThis.history = window.history;
  globalThis.getComputedStyle = window.getComputedStyle.bind(window);
  const app = await import('/static/next/app.js');
  const fs = await import('/static/next/fs-survey.js');
  const stage = await import('/static/next/fs-stage-survey.js');
  return { app, fs, stage, document: window.document };
}

const DEFS = [{ qualified_name: 'SurveyDefinition::fs-inventory', display_name: 'Inventory' }];   // never run

test("the last survey tile shows Egeria's Folder Survey read back, where it said not yet run", async () => {
  const { app, document } = await modules();
  const egeria = { at: '2026-12-07T19:03:48Z', kind: 'egeria_folder_survey', report_guid: 'ee316a3e' };
  const host = document.createElement('div');
  host.innerHTML = app.surveyTilesHtml('loading_bay', DEFS, null, app.newerSurvey(undefined, egeria));
  const tile = host.querySelector('[data-tile-key="last_survey"]');
  assert.equal(tile.dataset.tileState, 'measured');
  assert.match(text(tile), /Egeria's Folder Survey/);
  assert.doesNotMatch(text(tile), /not yet run/);
  assert.equal(tile.getAttribute('title'), '2026-12-07T19:03:48Z');
  assert.equal(tile.dataset.tileOpens, 'fs_survey');
  host.innerHTML = app.surveyTilesHtml('loading_bay', DEFS, null, app.newerSurvey(undefined, undefined));
  assert.match(text(host.querySelector('[data-tile-key="last_survey"]')), /not yet run/, 'no survey at all: unchanged');
});

test("the newer of RE's walk and Egeria's Folder Survey is the tile's", async () => {
  const { app } = await modules();
  const walk = { at: '2026-12-01T10:00:00Z', kind: 're_walk', capped: true };
  const egeria = { at: '2026-12-07T19:03:48Z', kind: 'egeria_folder_survey' };
  assert.equal(app.newerSurvey(walk, egeria), egeria);
  assert.equal(app.newerSurvey({ ...walk, at: '2026-12-08T00:00:00Z' }, egeria).kind, 're_walk');
  assert.equal(app.newerSurvey(walk, undefined), walk);
  assert.equal(app.newerSurvey(null, null), null);
  const host = globalThis.document.createElement('div');
  host.innerHTML = app.surveyTilesHtml('x', DEFS, null, walk);
  assert.match(text(host.querySelector('[data-tile-key="last_survey"]')), /detailed by Resource Explorer · stopped at its limit/,
    "RE's own walk reads as before");
});

test('the profiles wait says its date with the time, and its age once it is a day or more', async () => {
  const { fs } = await modules();
  const W = fs.FOLDER_SURVEY_WORDS;
  const old = W.submitted({ submitted: 36 }, 'Nov 22, 1:13 PM', 0, 15);
  assert.equal(old, 'waiting for 36 reports from Egeria · since Nov 22, 1:13 PM · no answer for 15 days');
  assert.equal(W.submitted({ submitted: 1 }, 'Dec 7, 1:13 PM', 0, 0), 'waiting for 1 report from Egeria · since Dec 7, 1:13 PM');
  assert.equal(W.submitted({ submitted: 2 }, 'Dec 6, 9:00 AM', 3, 1),
    'waiting for 2 reports from Egeria · since Dec 6, 9:00 AM · no answer for 1 day · 3 could not be read');
});

test('the card draws the wait from the run with its date and age', async () => {
  const { fs, document } = await modules();
  const started = new Date(Date.now() - 15 * 86400000 - 60000).toISOString();
  const view = { slug: 'lb', state: 'none', reach: { state: 'egeria' }, leads: "Egeria's Folder Survey",
    file_profiles: { price: { words: '' }, run: { run_id: started, counts: { submitted: 36 } } } };
  const host = document.createElement('div');
  host.innerHTML = fs.fileProfilesHtml(view.file_profiles);
  const line = text(host.querySelector('[data-fp-egeria]'));
  assert.match(line, /waiting for 36 reports from Egeria · since [A-Z][a-z]{2} \d{1,2}, \d{1,2}:\d{2}( [AP]M)? · no answer for 15 days/);
});

test("a stage survey's steps, Check among them, are the server's: the page starts one run and drives none", async () => {
  const { stage } = await modules();
  const seen = [];
  globalThis.fetch = async (url) => {
    seen.push(String(url));
    return { ok: true, status: 200, json: async () => ({ id: 'act-c', status: 'ok',
      detail: JSON.stringify({ stage: 'finished', steps_run: 2, failed: [] }) }) };
  };
  const lines = [];
  const out = await stage.runStageSurvey({ stage: 'scouting', label: 'Scouting',
    steps: [{ id: 'check', kind: 'check', label: 'Check again' }, { id: 'walk', kind: 'press', press: 'survey', label: 'Survey' }] },
  { start: async () => { seen.push('start'); return { status: 'started', activity_id: 'act-c' }; }, onLine: (w) => lines.push(w) });
  assert.deepEqual(out, { failed: [] });
  assert.deepEqual(seen.filter((u) => u === 'start' || !/\/api\/activity\/act-c$/.test(u)), ['start'], 'nothing posted per step');
  assert.equal(lines.at(-1), '2 steps run');
});
