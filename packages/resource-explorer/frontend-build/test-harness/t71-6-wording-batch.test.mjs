/** Behavior: T71-6 wording batch (2026-12-13). What is pinned:
 *    (a) an Egeria survey row shows its plain `summary`, never the YAML's developer `description`;
 *    (b) the Files counts say "Subfolders" (the top folder is not one) and Walk measures say the top folder is counted;
 *    (f) on a file system, Survey & analyses keeps the folder survey card on top and puts Egeria's own surveys, the
 *        Survey Definitions and the analyses behind one fold, closed until opened, then remembered; a database's page
 *        is as it was.
 *  Real app.js, fs-survey.js and native-surveys.js against a jsdom DOM; only fetch is stubbed. */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { makeDomEnvironment, ensureLoaderRegistered } from './dom-harness.mjs';

const text = (el) => (el ? el.textContent.replace(/\s+/g, ' ').trim() : '');
const wait = (ms = 30) => new Promise((r) => setTimeout(r, ms));
const FOLDER_ROW = {
  qualified_name: 'FileSurvey::survey-folder', display_name: 'Survey Folder', kind: 'survey_existing', runnable: true,
  summary: 'Egeria counts the folder\'s files and subfolders.', description: 'Confirmed live 2026-08-24 via find_governance_definitions',
  cannot_run_reason: '', in_flight: false,
  run: { state: 'not_run', egeria_status: '', message: '', submitted_at: '', read_at: '', report_at: '', report_guid: '', engine_action_guid: '', annotation_count: null, error: '' },
};

async function surveyPane(kind) {
  const { document, window } = makeDomEnvironment();
  globalThis.fetch = async (url) => {
    const u = String(url);
    const ok = (body) => ({ ok: true, status: 200, statusText: 'OK', json: async () => body });
    if (u.includes('/api/native-surveys')) return ok({ surveys: [FOLDER_ROW] });
    if (u.includes('/candidates')) return ok({ candidates: [{ qualified_name: 'Fixture::candidate', display_name: 'Fixture candidate survey', survey_kind: 'scouting' }], egeria_native_processes: [] });
    return ok({});
  };
  ensureLoaderRegistered();
  globalThis.location = window.location;
  globalThis.history = window.history;
  window.matchMedia = window.matchMedia || (() => ({ matches: true, addEventListener() {}, removeEventListener() {} }));
  Object.defineProperty(globalThis, 'localStorage', { value: window.localStorage, configurable: true, writable: true });
  const app = await import('/static/next/app.js');
  Object.assign(app.state, { resourceType: kind, selectedSlug: kind === 'filesystem' ? 'lake' : 'adventureworks', stage: 'scouting',
    subTab: 'questions', investigations: [], investigation: '' });
  const content = document.createElement('div');
  content.id = 'content';
  document.body.appendChild(content);
  for (const id of ['rail-evidence', 'perspective-row', 'worklist-nav', 'app-grid']) {
    const d = document.createElement('div'); d.id = id; document.body.appendChild(d);
  }
  content.innerHTML = app.subTabsHtml();
  app.bindSubTabs();
  content.querySelector('[data-subtab="survey"]').click();
  for (let i = 0; i < 100 && !document.getElementById('native-surveys'); i++) await wait(10);
  await wait(80);
  return { document, content, window };
}

test('(a) an Egeria survey row shows its summary, never the developer description', async () => {
  makeDomEnvironment();
  ensureLoaderRegistered();
  const ns = await import('/static/next/stages/native-surveys.js');
  const said = text(Object.assign(globalThis.document.createElement('div'), { innerHTML: ns.nativeSurveyRowHtml(FOLDER_ROW) }));
  assert.match(said, /Egeria counts the folder's files and subfolders\./);
  assert.doesNotMatch(said, /find_governance_definitions|Confirmed live/);
});

test('(b) Subfolders, not Folders; the walk says the top folder is counted', async () => {
  makeDomEnvironment();
  ensureLoaderRegistered();
  const fs = await import('/static/next/fs-survey.js');
  const files = text(Object.assign(globalThis.document.createElement('div'), { innerHTML: fs.folderResultsHtml({ state: 'measured', surveyor: "Egeria's Folder Survey", results: { counts: { files: 9, subdirectories: 1669 } } }, { open: true }) }));
  assert.match(files, /Subfolders\s?1,669/);
  assert.doesNotMatch(files, /\bFolders\s?1,669/);
});

test('(f) a file system: the card on top, the rest behind one fold, closed until opened, then remembered', async () => {
  const { content, window } = await surveyPane('filesystem');
  const host = content.querySelector('[data-fs-folder-survey-host]');
  const fold = content.querySelector('[data-survey-more]');
  assert.ok(host && fold, 'the card host and the fold');
  assert.equal(host.closest('details'), null, 'the folder survey card is not folded');
  assert.ok(host.compareDocumentPosition(fold) & 4, 'the fold is under the card');
  assert.equal(fold.open, false, 'closed until opened');
  for (const sel of ['#native-surveys', '#analyses-index-section', '[data-def-row]']) {
    const el = content.querySelector(sel);
    if (el) assert.ok(fold.contains(el), `${sel} is behind the fold`);
  }
  assert.ok(fold.contains(content.querySelector('#native-surveys')), "Egeria's own surveys are behind it");
  assert.match(text(fold.querySelector('summary')), /^Egeria's own surveys, 1 Survey Definition and the analyses$/);
  fold.open = true; fold.dispatchEvent(new window.Event('toggle'));
  assert.equal(globalThis.localStorage.getItem('re-next.fsSurveyMore'), '1', 'remembered for this viewer');
});

test('(f) a repository page is as it was: no fold', async () => {
  const { content } = await surveyPane('repo');
  assert.equal(content.querySelector('[data-survey-more]'), null);
  assert.ok(content.querySelector('#analyses-index-section'));
});
