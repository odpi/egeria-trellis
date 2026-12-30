/* The file system's folder survey card (Files step 2).
 *
 * One card, on the file system's survey pane:
 *
 *   - the probe's ONE sentence and its date ("Egeria can read <container path> · checked <date>" or "only Resource
 *     Explorer can read this path · checked <date>"), read from the stored probe rows, and who leads. "Not checked yet"
 *     and "could not tell" are their own states and are never drawn as either outcome;
 *   - the press: "Survey" runs the probe first, then the lead's survey. Egeria's Folder Survey is submitted (minutes; the
 *     native-survey row below follows its run); Resource Explorer's walk runs here and is stored;
 *   - the results, ONE shape for both leads: file types, counts, the inaccessible files, and (Resource Explorer's walk)
 *     the declared limits with "capped" said plainly. The surveyor is named on the results and on the report.
 *   - the price line BEFORE the press (Files F12): the last walk's files, bytes and time on this machine, capped or not,
 *     what was not walked and where the bulk sits; "not priced" until a walk has measured the tree;
 *   - "Derived from the walk" (Files build step 6): the Analytic Library steps over the kept per-file rows, each with its
 *     stored state and its own words; "not run yet" until one has run, "not installed" naming the package;
 *   - "Narrative files, read in full" (Files build step 7, F11's long form): the price before the press (the files the
 *     walk found, their bytes), then the run's counts; every passage is a proposal stated by its file;
 *   - "Personal or sensitive data" (Files build step 8, F7): data_class_match over the file profiles, what the press reads
 *     before it, then the run's counts and the proposals by file and column, with the names that suggest personal data.
 *
 * The five long result sections (Files, Walk measures, Data-file profiles, Personal or sensitive data, Derived from the
 * walk) are native <details> (sections.js): the summary is the heading plus its one-line answer, collapsed above 8 rows
 * or with a table, the person's choice remembered per resource; a press that fills a section opens it once. Every press
 * carries a title saying what it does, what it reads and what it leaves behind (hover help, slice 1).
 *
 * Every status here comes from a stored row the server read (the probe row, the run row, the walk's own limits), never
 * from which button was pressed. A number the survey did not carry is "–", never 0.
 */
import { esc, state } from '/static/next/app.js';
import { shortGuid } from '/static/next/guid-label.js';
import { getFolderSurvey, attachFilesystemRoot, runFolderSurvey, checkFilesystemReach, runWalkExtensions,
  runFileProfiles, readFileProfilesFromEgeria, publishFileProfiles, runFilesystemAnalysis, runNarrativeDocs, runClassMatch,
  pollActivity, activityFailure, failureText, getFilesystemLayoutProfiles, getFilesystemLayoutDrift, getFilesystemLayoutUnits, putFilesystemLayoutProfiles,
  getFilesystemFolderLinks, getFilesystemFolderLinksPlan, linkFilesystemFolders,
  getFilesystemLayoutPublish, publishFilesystemLayout, withdrawFilesystemLayout, getFilesystemLayoutCompare, compareFilesystemLayout,
  queueFilesystemPress, listActivity, runFilesystemStageSurvey, runFilesystemDerive, runFilesystemWithPrerequisites,
  getHashBeyondLimits, startHashBeyondLimits, cancelHashBeyondLimits, getFilesystemStoredKey } from '/static/re-api.js';
import { QUEUE_WORDS, pressIdOf, pressLineOf, pressLineHtml, followPress, followChain, findRunningPress, chainRunOf, CHAIN_PRESSES } from '/static/next/fs-press-queue.js';
import { STAGE_SURVEY_WORDS, stageSurveyHtml, stagePlanOf, aloneOf, shortLabel, asksFirst, askMessage, lastRunWords, runStageSurvey, promoteFormHtml, promoteBody } from '/static/next/fs-stage-survey.js';
import { getSubResourceOptions, makeSubResource } from '/static/re-api.js';
import { stepResult, derivedStepOf, storedTime } from '/static/next/fs-step-results.js';
import { inPageConfirm } from '/static/next/confirm-dialog.js';
import { LAYOUT_STEP, LAYOUT_WORDS, COMPARE_WORDS, SUGGEST_STEP, layoutStepOf, suggestStepOf, layoutAnswer, layoutRows, layoutBodyHtml, folderLinksHtml, wireLayoutPicks, UNITS_SHOWN } from '/static/next/fs-layout-profiles.js';
import { enhanceTable } from '/static/trellis-ui/colresize.js';
import { fmtBytesDecimal as fmtBytes } from '/static/next/stages/native-report.js';
import { whenMs, localTime, daysSince, plainWords } from '/static/next/format.js';
import { readSectionPref, writeSectionPref, sectionStartsOpen, detailsKey } from '/static/next/sections.js';
import { typeKeyForm, typeKeyPressHtml } from '/static/next/fs-type-key.js';
export { detailsKey };

/** Placeholder words, in one table, for the designer. */
export const FOLDER_SURVEY_WORDS = {
  // S8e: another stage's sections, one line each, folded; the link opens the stage that owns it.
  fromOtherStages: 'From other stages…',
  onStage: (label) => `on ${label}`,
  heading: 'Folder survey',
  // T71-8d: Discovery's "what is in here?", from the walk's names only.
  contentsPress: 'Kinds of content and layouts',
  contentsReading: 'Looking…',
  contentsHelp: "Reads the names and sizes kept when every file was last detailed: kinds of content, heaviest folders, and layouts per sub-folder. Opens no file.",
  // W2b part 5 item 9 (K-2): Resource Explorer's own pass over the files has ONE name wherever it is pressed, "Detail
  // every file". Where Egeria leads, Scouting's press submits Egeria's survey, a different action, so it says that.
  press: 'Detail every file',
  pressing: 'Detailing every file…',
  pressEgeria: "Run Egeria's folder survey",
  pressingEgeriaStart: "Starting Egeria's folder survey…",
  pressEgeriaHelp: "Asks Egeria to run its Folder Survey of this folder; it takes minutes, and the result shows here when Egeria's report arrives.",
  // The one line under the press, by who leads, before its cost.
  leadRe: "this is the folder survey: Resource Explorer leads here and lists every file's name, size and time",
  leadEgeria: "adds to Egeria's survey: a row for each file, owners and README heads · content hashes are their own step, on Assessment",
  stageHeading: (label) => `${label} steps`,
  // W2c D5: the presses that are not a step of the list (attach, publish, read back).
  alsoHere: 'Also here',
  contentsFirst: 'detail every file first (Scouting)',
  // W2b part 3: an override offer drawn on Assessment's capped steps leaves this pointer on the file detail.
  overrideElsewhere: 'a pass beyond the limits is offered on Assessment, on its content-hash step',
  check: 'Check again',
  checkHelp: 'Reads whether the surveyor can still reach the folder path. Opens no file; writes a reachability row here.',
  checking: 'Checking…',
  pressHelp: "Lists every file's name, size and time and keeps them in Resource Explorer. Opens no file. Publishing is a separate step.",
  pressOffHelp: 'Off: no one can be named to lead the survey yet. Check again reads whether the path can be reached.',
  // D11: the reason a primary press is off, on one line beside the action that resolves it (the tooltip keeps the long form).
  pressNoAssetWhy: "Run Egeria's folder survey is off: Egeria has no asset for this folder yet · attach the root folder first",
  pressNoLeadWhy: 'Detail every file is off: no one can be named to lead yet · Check again',
  // TR-70: a run in flight, from the newest native row (Egeria leads), and the run's submit time.
  pressingEgeria: (since) => `Egeria's folder survey is running${since ? ` (since ${since})` : ''}`,
  // D10: "Check again" changed nothing because a settled survey already proved the path; the date is that survey's.
  keptLine: (date) => `still verified by the ${date || 'earlier'} survey · a path check doesn't replace it`,
  attach: 'Attach root folder to Egeria',
  attaching: 'Attaching…',
  attachHelp: "Creates the root folder's asset in Egeria as you; Egeria's Folder Survey acts on that asset.",
  pressNoAssetHelp: 'Off: Egeria has no asset for this folder yet, so its Folder Survey has nothing to act on. Attach the root folder to Egeria first, then run it.',
  publish: 'Publish on Curate ›',
  publishHelp: "Opens Curate, where this file system's one Publish sends the stored survey and every result you have not kept here.",
  publishing: 'Publishing…',
  led: (who) => `led by ${who}`,
  noLead: 'no one can be named to lead yet',
  noSurvey: 'no folder survey yet',
  surveyedBy: (who, date) => `surveyed by ${who}${date ? ` · ${date}` : ''}`,
  capped: (why) => `capped${why ? ` (${why})` : ''} · not the whole tree`,
  complete: 'reached the end of every folder it entered',
  published: (guid, landed) => `published${landed ? ` · ${landed}` : ''}${guid ? ` · report ${shortGuid(guid)}` : ''}`,
  notPublished: 'kept here · not published to Egeria',
  detailKept: 'the per-file detail stays in Resource Explorer · measures can be chosen for Egeria on Curate',
  notPublishedWhy: (why) => `not published · ${why}`,
  pathChecked: (p) => `path checked: ${p}`,
  brokenLinks: (n) => `${n} broken link${n === 1 ? '' : 's'} (target gone) · counted, not followed`,
  egeriaList: "the names are in Egeria's own file · not read here",
  // Walk measures (Files build step 1): what Egeria's Folder Survey does not keep.
  measureBeside: 'Detail every file',
  measureBesideHelp: "Reads what Egeria's survey does not keep: a row for each file, owners and README heads; no content hash. Stores them here; publishes nothing.",
  measuringBeside: 'Detailing every file…',
  // C3: goes with the next Publish (Curate's table), not on the report yet: said on the published line, never as a list (the table has the rows).
  measuresPending: (n) => `${n} result${n === 1 ? '' : 's'} not on the report yet`,
  measuresHeading: 'File detail',
  measuresBy: (date, led) => `measured by Resource Explorer${date ? ` · ${date}` : ''}${led === 'egeria' ? " · beside Egeria's Folder Survey" : ''}`,
  noMeasures: 'not measured yet',
  rowsKept: (n, runs) => `per-file rows kept · ${num(n)} files${runs > 1 ? ` · ${num(runs)} runs held` : ''}`,
  rowsNotKept: (why) => `per-file rows not kept${why ? ` · ${why}` : ''}`,
  hashesOff: 'hashing off · no content hash taken',
  // The newest walk did not hash: the hashes shown are an earlier walk's.
  hashesFrom: (when) => `from the hash pass of ${when}; the walk after it did not hash`,
  // S8g C2: one hash pass past the caps, for one run only
  overridePress: 'Go beyond the limits…',
  overrideHelp: 'One run only: hashes the files the last pass did not, up to the administrator\'s ceiling. Says its cost first.',
  overrideTitle: 'Go beyond the hashing limits for one run?',
  overrideYes: 'Run it once',
  overrideCancel: 'Cancel it',
  overrideStarted: 'started: it runs in the background, and Resource Explorer Home shows its progress',
  overrideNotYours: (why) => `Going beyond the limits: ${why}`,
  overrideRunning: (words) => `Going beyond the limits: ${words || 'queued'}`,
  hashed: (n, limit) => `${num(n)} files hashed (SHA-256) · files over ${fmtBytes(limit)} are not hashed`,
  notHashed: (over, secret, linked, unreadable) => [
    over ? `${num(over)} over the size limit` : '', secret ? `${num(secret)} with a secret-looking name` : '',
    linked ? `${num(linked)} linked` : '', unreadable ? `${num(unreadable)} unreadable` : ''].filter(Boolean).join(' · '),
  noNarratives: 'no README-type file found',
  headsNotRead: 'README-type files not read by this walk',
  narrativeLine: (file, when) => `described by ${file}${when ? ` · modified ${when}` : ''}`,
  proposal: 'a proposal · confirm it on Curate',
  // Data-file profiles (Files build step 5).
  profilesHeading: 'Data-file profiles',
  profilePress: 'Profile data files',
  profilePressHelp: "Profiles the data files that were found; CSV files go to Egeria's CSV Survey Service. Reads each data file; stores the profiles here; publishes nothing.",
  profiling: 'Profiling…',
  readEgeria: "Read Egeria's reports",
  readEgeriaHelp: "Reads back the profiles Egeria's CSV Survey Service has written. Writes nothing to Egeria; the profiles below update.",
  reading: 'Reading…',
  publishProfiles: 'Publish these profiles to Egeria',
  publishProfilesHelp: 'Sends the stored profiles to Egeria as a survey report. Reads nothing new.',
  noProfiles: 'not profiled yet',
  profiledAt: (date) => `profiled${date ? ` · ${date}` : ''}`,
  sampled: 'sampled',
  // TR-70 + D8: one line for the CSV profiles Egeria has not answered yet: the count and the time while nothing has come
  // back, the files by name (at most three) once some have; `failed` is the last read-back's own count. `since` carries
  // the date with the time, and a wait of a day or more says how long, so a stale wait reads as one (laz run of #1188).
  submitted: (c, since, failed, days = null) => [
    (c.submitted_names || []).length
      ? `no report from Egeria yet: ${c.submitted_names.join(', ')}${c.submitted_more ? ` (+${num(c.submitted_more)} more)` : ''}`
      : `waiting for ${num(c.submitted)} report${c.submitted === 1 ? '' : 's'} from Egeria`,
    since ? `since ${since}` : '', typeof days === 'number' && days >= 1 ? `no answer for ${num(days)} day${days === 1 ? '' : 's'}` : '',
    failed ? `${num(failed)} could not be read` : ''].filter(Boolean).join(' · '),
  notInstalled: (n) => `not installed · Egeria's CSV Survey Service is not installed where its engine host runs · ${num(n)} CSV file${n === 1 ? '' : 's'} not profiled`,
  egeriaUnchecked: (n) => `could not check whether Egeria's CSV Survey Service is installed · ${num(n)} CSV file${n === 1 ? '' : 's'} not profiled`,
  submitFailed: (n) => `${num(n)} CSV file${n === 1 ? '' : 's'} refused by Egeria`,
  fsNameUnknown: (n) => `the name Egeria uses for this file system could not be established · ${num(n)} CSV file${n === 1 ? '' : 's'} not read or created in Egeria`,
  otherStates: (c) => [c.over_limit ? `${num(c.over_limit)} over the limit in a format read only whole` : '',
    c.unreadable ? `${num(c.unreadable)} could not be parsed` : '',
    c.secret_name ? `${num(c.secret_name)} with a secret-looking name · not opened` : '',
    c.link_not_followed ? `${num(c.link_not_followed)} linked · not followed` : '',
    c.no_columns ? `${num(c.no_columns)} read back from Egeria with no column profile` : '',
    c.not_reachable ? `${num(c.not_reachable)} not reachable from here · the mount point could not be reached` : '',
    c.header_suspect ? `${num(c.header_suspect)} with a header that looks like data · those names not published` : ''].filter(Boolean).join(' · '),
  // Files build step 6: the derived steps, and F12's price line.
  derivedHeading: 'Derived from the file detail',
  derivePress: 'Run the follow-on steps',
  deriveHelp: "Works out activity, duplicates, permissions and more from the newest file detail. Opens no file, calls nothing outside. Publishes nothing.",
  deriving: 'Running the follow-on steps…',
  notRun: 'not yet run',
  derivedAt: (date) => `derived${date ? ` · ${date}` : ''}`,
  notPriced: 'not priced',
  derivedKept: "kept here · sent to Egeria in Resource Explorer's own survey report when that is published",
  derivedPublished: (guid) => `in Egeria · report ${shortGuid(guid || '')}`,
  // Files build step 7: the narrative files read in full (F11's long form).
  narrativeHeading: 'Narrative files, read in full',
  narrativePress: 'Read narrative files',
  narrativePressHelp: "Reads the README and markdown files that were found in full into Resource Explorer's search index. Opens those files; publishes nothing.",
  narrativeReading: 'Reading…',
  narrativeNotRead: 'not read yet',
  narrativeReadAt: (date) => `read${date ? ` · ${date}` : ''}`,
  narrativeStale: 'newer file detail found these files · read them again to bring the index up to date',
  // Files build step 8: data_class_match over the file profiles (F7).
  classHeading: 'Personal or sensitive data',
  classPress: 'Match data classes',
  classPressHelp: "Matches the profiled columns to Egeria's data classes. Reads the stored profiles; stores the matches here as proposals; publishes nothing.",
  classMatching: 'Matching…',
  termsPress: 'Suggest glossary terms',
  termsPressHelp: "Compares the profiled columns with Egeria's glossary terms. Opens no file; keeps the suggestions here for Curate; publishes nothing.",
  termsSuggesting: 'Comparing…',
  classNotRun: 'not matched yet',
  classAt: (date) => `matched${date ? ` · ${date}` : ''}`,
  classStale: 'newer profiles exist · match again to bring this up to date',
  classNames: (n) => `${num(n)} file${n === 1 ? '' : 's'} whose name suggests personal data · on the name only`,
  // Collapsed result sections: the heading the summary carries where the section had none of its own.
  filesHeading: 'Files',
};

const dash = '–';
/** The states of a native run that still has read-back work to do: `native_survey_run.IN_FLIGHT_STATES`. */
export const IN_FLIGHT_STATES = ['submitted', 'running', 'unreadable', 'awaiting_report', 'report_incomplete'];
/** "HH:MM" in the reader's own time, '' when the stamp cannot be read. */
export const clock = (iso) => {
  const ms = whenMs(iso);
  return Number.isNaN(ms) ? '' : new Date(ms).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
};
/** Whole days since a stored time, or null when it cannot be read. */
const wholeDays = (iso) => { const d = daysSince(iso); return d == null ? null : Math.floor(d); };
const num = (n) => (typeof n === 'number' && Number.isFinite(n) ? n.toLocaleString('en-US') : dash);
const MONTHS = { Jan: '01', Feb: '02', Mar: '03', Apr: '04', May: '05', Jun: '06', Jul: '07', Aug: '08', Sep: '09', Oct: '10', Nov: '11', Dec: '12' };
/** The date part of a stored time: ISO ("2026-10-19T08:00:00") or Egeria's Java `Date.toString()` ("Mon Oct 19 08:00:00 UTC 2026"). */
export const day = (value) => {
  const text = String(value || '').trim();
  const java = /^[A-Za-z]{3} ([A-Za-z]{3}) (\d{1,2}) \d{1,2}:\d{2}:\d{2} \S+ (\d{4})$/.exec(text);
  if (java && MONTHS[java[1]]) return `${java[3]}-${MONTHS[java[1]]}-${java[2].padStart(2, '0')}`;
  return text.slice(0, 10);
};

/** The probe line: the sentence exactly as stored, a cue glyph for the state, and who leads. */
export function reachLineHtml(reach, keptNote = '') {
  const r = reach || {};
  const glyph = { egeria: '✓', expected: '◔', mounts_unknown: '?', re_only: '✓', egeria_cannot: '⚠', nobody: '⚠', connection_broken: '⚠',
    undecided: '?', not_checked: '◔' }[r.state] || '◔';
  const lead = r.surveyor ? FOLDER_SURVEY_WORDS.led(r.surveyor) : FOLDER_SURVEY_WORDS.noLead;
  return `<div data-fs-reach data-reach-state="${esc(r.state || 'not_checked')}" class="text-caveat text-ink">
    <span class="font-glyph" aria-hidden="true">${glyph}</span> ${esc(r.sentence || 'not checked yet')}
    <span class="text-ink-muted" ${keptNote ? 'data-fs-reach-kept' : ''}> · ${esc(keptNote || lead)}</span>
    ${r.path ? `<div class="text-provenance text-ink-muted" data-fs-reach-path>${esc(FOLDER_SURVEY_WORDS.pathChecked(r.path))}</div>` : ''}
    ${r.why ? `<div class="text-provenance text-ink-muted" data-fs-reach-why>${esc(r.why)}</div>` : ''}
  </div>`;
}

/** A result section as a native <details>: the summary is the heading plus its one-line answer (`answer`, words), so
 *  it answers while collapsed. `attrs` are the section's own data attributes, kept on the <details>. `space` is the gap
 *  above it: 'loose' (mt-s3), 'tight' (mt-s2) or 'none' (its wrapper spaces it); literal branches, so the CSS build
 *  and test_tailwind_next_class_coverage see each class. */
function sectionHtml(key, open, heading, answer, attrs, body, space = 'loose') {
  // W2c D5: inside a step's row, which is the fold and gives the answer: the heading and the body, drawn open.
  if (open === 'flat') return `<div data-fs-section="${esc(key)}" ${attrs} class="mt-s2"><div class="text-caps uppercase tracking-caps text-ink-muted">${esc(heading)}</div>${body}</div>`;
  return `<details data-fs-section="${esc(key)}" ${attrs} class="${space === 'tight' ? 'mt-s2' : space === 'none' ? '' : 'mt-s3'}"${open ? ' open' : ''}>
    <summary class="cursor-pointer" data-fs-section-summary><span class="text-caps uppercase tracking-caps text-ink-muted">${esc(heading)}</span>${
  answer ? `<span class="text-caveat text-ink-muted" data-fs-section-answer> · ${esc(answer)}</span>` : ''}</summary>
    <div data-fs-section-body class="ml-s2 border-l border-rule pl-s3">${body}</div>
  </details>`;
}
const words = (...parts) => parts.filter(Boolean).join(' · ');

/** A value with its "as seen through <kind>: …" label when the file system's recorded reach labels this signal
 *  (`view.fidelity`, reach_provenance.FIDELITY); the value alone otherwise. */
export const seenThrough = (value, fidelity, signal) =>
  (fidelity && fidelity[signal] ? `${value} · ${fidelity[signal]}` : value);

const LAB_PRESS_HELP = 'Lab: RE-led only; nothing is sent to Egeria';

const statRow = (label, value) =>
  `<div class="flex gap-s2 text-caveat"><span class="w-[16ch] shrink-0 text-ink-muted">${esc(label)}</span><span class="text-ink">${esc(value)}</span></div>`;

/** "12 directories not walked: .git, node_modules, .venv" (the names met and skipped), or "no directories skipped". */
export function notWalkedWords(limits) {
  const n = Number(limits.not_walked_directories || 0);
  const names = (limits.not_walked_names_found || []).join(', ');
  const linked = limits.symlinked_directories_not_followed
    ? `, ${num(limits.symlinked_directories_not_followed)} linked folders not followed` : '';
  if (!n) return `no directories skipped${linked}`;
  return `${num(n)} director${n === 1 ? 'y' : 'ies'} not entered${names ? `: ${names}` : ''}${linked}`;
}

function limitsHtml(limits) {
  if (!limits) return '';
  const cap = limits.capped
    ? `<div data-fs-capped class="text-caveat text-state-warn"><span class="font-glyph" aria-hidden="true">⚠</span> ${esc(FOLDER_SURVEY_WORDS.capped((limits.capped_reasons || []).join(', ')))}</div>`
    : `<div data-fs-not-capped class="text-provenance text-ink-muted">${esc(FOLDER_SURVEY_WORDS.complete)}</div>`;
  return `<div class="mt-s2" data-fs-limits>
    ${cap}
    <div class="text-provenance text-ink-muted">limits: depth ${num(limits.max_depth)}, entries ${num(limits.max_entries)}
      · examined ${num(limits.entries_examined)}, deepest level ${num(limits.deepest_level_reached)}</div>
    <div class="text-provenance text-ink-muted" data-fs-not-walked>${esc(notWalkedWords(limits))}</div>
    ${limits.broken_symlink_count ? `<div class="text-provenance text-ink-muted" data-fs-broken-links>${esc(FOLDER_SURVEY_WORDS.brokenLinks(limits.broken_symlink_count))}</div>` : ''}
  </div>`;
}

function inaccessibleHtml(inacc) {
  if (!inacc || inacc.count == null) return statRow('Inaccessible', dash);
  const list = Array.isArray(inacc.listed) ? inacc.listed : null;
  return `<div data-fs-inaccessible>${statRow('Inaccessible', num(inacc.count))}${
    inacc.count && list
      ? `<div class="ml-[16ch] text-provenance text-ink-muted">${list.slice(0, 20).map(esc).join('<br>')}${
        list.length > 20 ? `<br>and ${num(list.length - 20)} more` : ''}</div>`
      : inacc.count ? `<div class="ml-[16ch] text-provenance text-ink-muted">${esc(FOLDER_SURVEY_WORDS.egeriaList)}</div>` : ''}</div>`;
}

const typeRows = (title, rows) => (rows && rows.length
  ? `<div class="mt-s2" data-fs-profile="${esc(title)}"><div class="text-caps uppercase tracking-caps text-ink-muted">${esc(title)}</div>
      ${rows.slice(0, 12).map((r) => `<div class="flex gap-s2 text-caveat"><span class="w-[28ch] shrink-0 truncate text-ink" title="${esc(r.name)}">${esc(r.name)}</span><span class="text-ink-muted">${num(r.count)}</span></div>`).join('')}
      ${rows.length > 12 ? `<div class="text-provenance text-ink-muted">and ${num(rows.length - 12)} more</div>` : ''}</div>`
  : '');

/** A publish read back before the latest Egeria reset (the server's `pre_reset` {at, words}): the ◌ lane with the
 *  server's words "published before the <date> reset · not in Egeria now", never "published" (fix round 1). */
function preResetHtml(claim) {
  return `<span data-fs-pre-reset class="font-glyph" aria-hidden="true" title="${esc(`Egeria reset ${claim.at || ''}`)}">◌</span> ${esc(claim.words || 'not in Egeria now')}`;
}

/** Published means what landed, read back: "published · N of M annotations in Egeria", else "not published · why". An
 *  Egeria-led survey is Egeria's own report. Returns HTML (escaped here). */
function publishWords(v, note = '') {
  const W = FOLDER_SURVEY_WORDS;
  const pre = v.pre_reset || (v.publish && v.publish.pre_reset);
  if (pre) return preResetHtml(pre);
  if (v.surveyor === "Egeria's Folder Survey") return esc(W.published(v.report_guid, ''));
  return esc(pendingWords(note || publishWordsRe(v), v.measures_pending));
}

/** The published line, and what Curate chose that the report does not hold yet (one tail, C3). */
const pendingWords = (line, n) => (Number(n) > 0 ? `${line} · ${FOLDER_SURVEY_WORDS.measuresPending(Number(n))}` : line);

function publishWordsRe(v) {
  const W = FOLDER_SURVEY_WORDS;
  const p = v.publish;
  if (!p) return W.detailKept;
  return p.published ? W.published(v.report_guid, p.landed_words) : W.notPublishedWhy(p.not_published_why || 'unknown');
}

/** The stored report sentence, minus what the line already says (W19): "surveyed by Egeria's Folder Survey · <date>" is
 *  not followed by "surveyed by Egeria's Folder Survey" again. Returns '' when the sentence adds nothing. */
export function sentenceBeyond(line, sentence) {
  const said = new Set(String(line || '').split(' · ').map((p) => p.trim()));
  return String(sentence || '').split(' · ').map((p) => p.trim()).filter((p) => p && !said.has(p)).join(' · ');
}

const tailHtml = (line, sentence) => {
  const more = sentenceBeyond(line, sentence);
  return more ? `<span class="text-ink-muted"> · ${esc(more)}</span>` : '';
};

/** W47: an RE-led walk applies no Egeria file-type reference data, so its file-type count is 0 while it knows the
 *  deployed implementation types from its own data. Never "0 types" then: the words name what is known and what was not
 *  applied. Null when the count stands as it is. */
export function typesKnownOtherwise(v, c) {
  const n = Number(c && c.deployed_types);
  if (!(v && v.surveyor === 'Resource Explorer' && c && c.file_types === 0 && n > 0)) return null;
  const known = `${num(n)} deployed type${n === 1 ? '' : 's'} known`;
  return { header: `types: ${known} · Egeria file-type reference data not applied (Resource Explorer leads)`,
    tile: `${known} · file-type reference data not applied`,
    // T71-6 wording (c): not "unclassified", which read as if nothing were known: the deployed types ARE known; what is
    // missing is Egeria's own file type, because its reference data was not applied on this walk.
    unclassifiedLabel: 'No Egeria file type',
    unclassified: `${num(c.unclassified)} files · Egeria's file-type reference data was not applied here; their deployed types are known` };
}

/** The results, one shape for both leads. With `fold` ({open}) the measured results are the Files section, collapsed or
 *  open; without it (Understanding) they draw as before. */
export function folderResultsHtml(view, fold = null, note = '') {
  const v = view || {};
  if (v.state !== 'measured') {
    return `<div data-fs-results data-fs-state="none" class="mt-s2 text-caveat text-ink-muted">${esc(FOLDER_SURVEY_WORDS.noSurvey)}</div>`;
  }
  const r = v.results || {};
  const c = r.counts || {};
  const t = r.times || {};
  const attrs = `data-fs-results data-fs-state="measured" data-fs-surveyor="${esc(v.surveyor)}"`;
  const otherwise = typesKnownOtherwise(v, c);
  const body = `<div data-fs-surveyed-by class="text-caveat text-ink">${esc(FOLDER_SURVEY_WORDS.surveyedBy(v.surveyor, day(v.surveyed_at)))}${
  tailHtml(FOLDER_SURVEY_WORDS.surveyedBy(v.surveyor, day(v.surveyed_at)), v.report_sentence)}</div>
    <div class="text-provenance text-ink-muted" data-fs-published>${publishWords(v, note)}</div>
    ${(v.detail_lines || []).map((l) => `<div class="text-provenance text-ink-muted" data-fs-detail>${esc(l)}</div>`).join('')}
    ${limitsHtml(v.limits)}
    ${(v.broken_symlinks || []).length ? `<div class="text-provenance text-ink-muted" data-fs-broken-list>${
      v.broken_symlinks.slice(0, 20).map(esc).join('<br>')}${v.broken_symlinks.length > 20 ? `<br>and ${num(v.broken_symlinks.length - 20)} more` : ''}</div>` : ''}
    <div class="mt-s2">
      ${statRow('Files', num(c.files))}
      ${statRow('Subfolders', num(c.subdirectories))}
      ${statRow('Total size', c.total_size_bytes == null ? dash : fmtBytes(c.total_size_bytes))}
      ${statRow('File types', otherwise ? otherwise.tile : num(c.file_types))}
      ${otherwise && c.unclassified != null ? statRow(otherwise.unclassifiedLabel, otherwise.unclassified) : statRow('Unclassified', num(c.unclassified))}
      ${statRow('Last modified', t.last_modified ? day(t.last_modified) : dash)}
      ${inaccessibleHtml(r.inaccessible)}
    </div>
    ${typeRows('File types', r.file_types)}
    ${otherwise ? typeRows('Deployed implementation types', r.deployed_types) : ''}
    ${typeRows('File extensions', r.extensions)}`;
  if (fold) {
    const answer = words(c.files == null ? '' : `${num(c.files)} files`, c.total_size_bytes == null ? '' : fmtBytes(c.total_size_bytes),
      otherwise ? otherwise.header : c.file_types == null ? '' : `${num(c.file_types)} types`,
      FOLDER_SURVEY_WORDS.surveyedBy(v.surveyor, day(v.surveyed_at)));
    return sectionHtml('files', fold.open, FOLDER_SURVEY_WORDS.filesHeading, answer, attrs, body, 'tight');
  }
  return `<div ${attrs} class="mt-s2">
    ${body}
  </div>`;
}

/** The Files section's rows: the type and extension lists and the inaccessible and broken-link names it shows. */
function filesRows(view) {
  const r = (view && view.results) || {};
  const listed = (r.inaccessible && Array.isArray(r.inaccessible.listed)) ? Math.min(r.inaccessible.listed.length, 21) : 0;
  return { rows: Math.min((r.file_types || []).length, 13) + Math.min((r.extensions || []).length, 13) + listed
    + Math.min(((view && view.broken_symlinks) || []).length, 21), hasTable: false };
}

const th = (t) => `<th scope="col" class="px-2 py-[2px] text-left font-normal text-ink-muted">${esc(t)}</th>`;
const tdText = (t) => `<td class="max-w-[48ch] truncate px-2 py-[2px] text-ink" title="${esc(t)}">${esc(t)}</td>`;
const tdNum = (t) => `<td class="px-2 py-[2px] text-right text-ink">${esc(t)}</td>`;

/** A small data table: a real `<table>` with a header row, so its columns resize (colresize.js) and a long cell scrolls or
 *  truncates inside its own box rather than overrunning at the largest text. */
export function measureTableHtml(id, title, headers, rows) {
  return `<div class="mt-s2" data-fs-measure-table="${esc(id)}">
    <div class="text-caps uppercase tracking-caps text-ink-muted">${esc(title)}</div>
    <div class="max-w-full overflow-x-auto">
      <table data-rc-id="fs-measure-${esc(id)}" class="w-full border-collapse text-caveat">
        <thead><tr>${headers.map(th).join('')}</tr></thead>
        <tbody>${rows.map((r) => `<tr>${r.map((c, i) => (i === 0 ? tdText(c) : tdNum(c))).join('')}</tr>`).join('')}</tbody>
      </table>
    </div>
  </div>`;
}

/** The walk's extensions (Files build step 1): bulk and depth per folder, owner and mode, hashes, noise directories, and each
 *  folder's own narrative as a proposal. What it says about the rows and about publishing comes from the view's stored proof. */
/** S8g C2: the override's line under a capped hash pass: its press (who may), the refusal (who may not, or above the
 *  ceiling: the cap stays visible), the pass running now with its Cancel, or a failed read said as one. */
function overrideHtml(o) {
  const W = FOLDER_SURVEY_WORDS;
  if (!o) return '';
  if (o.elsewhere) return `<div data-fs-hash-override="elsewhere" class="text-caveat text-ink-muted">${esc(W.overrideElsewhere)}</div>`;
  if (o.error) return `<div data-fs-hash-override="error" class="text-caveat text-state-warn">${esc(`could not read whether a pass beyond the limits can run: ${o.error}`)}</div>`;
  const offer = o.offer || {};
  if (o.line) return `<div data-fs-hash-override="line" class="text-caveat text-ink">${esc(o.line)}</div>`;
  if (offer.running) {
    return `<div data-fs-hash-override="running" class="flex flex-wrap items-baseline gap-s2 text-caveat text-ink">${esc(W.overrideRunning(offer.running.words))}
      <button type="button" data-fs-hash-override-act="cancel" class="rounded-sm border border-rule px-s2 py-[1px] text-caveat hover:border-rule-strong">${esc(W.overrideCancel)}</button></div>`;
  }
  if (!offer.offered) return '';
  if (!offer.can_press) return `<div data-fs-hash-override="refused" class="text-caveat text-ink-muted">${esc(W.overrideNotYours(offer.refusal || ''))}</div>`;
  return `<div data-fs-hash-override="offered" class="flex flex-wrap items-baseline gap-s2 text-caveat text-ink-muted">${esc(offer.what || '')} · ${esc(offer.estimate || '')}
    <button type="button" data-fs-hash-override-act="start" title="${esc(W.overrideHelp)}" class="rounded-sm border border-rule px-s2 py-[1px] text-caveat text-ink hover:border-rule-strong">${esc(W.overridePress)}</button></div>`;
}

/** What the newest hash pass covered, and what it left out. */
function hashDetailHtml(h) {
  const W = FOLDER_SURVEY_WORDS;
  const notHashed = W.notHashed(h.over_limit_files, h.secret_named_files, h.symlink_files, h.unreadable_files);
  return `${h.budget_words ? `<div data-fs-measures-hash-budget class="text-caveat text-state-warn"><span class="font-glyph" aria-hidden="true">⚠</span> ${esc(h.budget_words)}</div>` : ''}
    <div class="text-provenance text-ink-muted" data-fs-measures-hash>${esc(h.off ? W.hashesOff : W.hashed(h.hashed_files, h.limit_bytes))}${h.from_walk ? ` · <span data-fs-hash-from>${esc(W.hashesFrom(storedTime(h.from_walk)))}</span>` : ''}${notHashed ? ` · ${esc(notHashed)}` : ''}</div>
    ${!h.off && h.coverage ? `<div class="text-provenance ${h.coverage.state === 'capped' ? 'text-state-warn' : 'text-ink-muted'}" data-fs-measures-hash-coverage="${esc(h.coverage.state)}">${esc(h.coverage.words)}</div>` : ''}`;
}

/** The folders that describe themselves: each narrative file's own words, as a proposal. */
function narrativesHtml(narr, notShown = 0, ns = {}) {
  const W = FOLDER_SURVEY_WORDS;
  return `<div class="mt-s2" data-fs-narratives>
      <div class="text-caps uppercase tracking-caps text-ink-muted">Folders that describe themselves</div>
      ${narr.length ? narr.map((n) => `<div class="mb-[2px] text-caveat" data-fs-narrative>
        <span class="break-words text-ink">${esc(n.folder || '(root)')}</span>
        <span class="text-ink-muted" title="${esc(n.file || '')}"> · ${esc(W.narrativeLine(n.stated_by, day(n.modified_at)))}${n.licence ? ` · license ${esc(n.licence)}` : ''}</span>
        <div class="break-words text-provenance text-ink-muted">${esc(n.title || '')}${n.description ? ` · ${esc(n.description)}` : ''} · ${esc(W.proposal)}</div></div>`).join('')
      : `<div class="text-provenance text-ink-muted">${esc(ns.heads_read === false ? W.headsNotRead : W.noNarratives)}</div>`}
      ${notShown ? `<div class="text-provenance text-ink-muted">and ${num(notShown)} more</div>` : ''}
      ${ns.stopped_at_read_cap ? `<div class="text-provenance text-state-warn">stopped after ${num(ns.read_cap)} files read · not every folder was looked at</div>` : ''}
    </div>`;
}

export function walkMeasuresHtml(ext, fold = null, note = '', fidelity = null, override = null) {
  const W = FOLDER_SURVEY_WORDS;
  if (!ext) return `<div data-fs-measures data-fs-measures-state="none" class="mt-s3 text-caveat text-ink-muted">${esc(W.measuresHeading)} · ${esc(W.noMeasures)}</div>`;
  const f = ext.folders || {};
  const h = ext.hashing || {};
  const o = ext.owners || {};
  const own = ext.ownership || null;             // D2/D7: not measured on an SMB or NFS mount, or the caveat beside the counts
  const rows = ext.rows || {};
  const capped = ext.capped_words
    ? `<div data-fs-measures-capped class="text-caveat text-state-warn"><span class="font-glyph" aria-hidden="true">⚠</span> ${esc(ext.capped_words)} · not the whole tree</div>`
    : `<div data-fs-measures-not-capped class="text-provenance text-ink-muted">${esc(W.complete)}</div>`;
  const pub = ext.publish && ext.publish.pre_reset
    ? preResetHtml(ext.publish.pre_reset)
    : esc(pendingWords(note || (ext.publish
      ? (ext.publish.published ? W.published(ext.report_guid, ext.publish.landed_words) : W.notPublishedWhy(ext.publish.not_published_why || 'unknown'))
      : W.detailKept), ext.published ? ext.measures_pending : 0));
  const notWalked = Object.entries(ext.not_walked_by_name || {}).map(([n, c]) => `${n} ×${num(c)}`).join(', ');
  const modes = Object.entries(ext.modes || {}).slice(0, 8).map(([m, c]) => `${m} ×${num(c)}`).join(', ');
  const narr = ext.narratives || [];
  const ns = ext.narratives_summary || {};
  const attrs = `data-fs-measures data-fs-measures-state="measured" data-fs-measures-led="${esc(ext.led_by)}"`;
  // S8g A follow-up, D8: the walk's folders as the server says them (folder_pair), the same words as Curate's Publish table.
  const pair = ext.folder_pair || null;
  const answer = words(pair && pair.with_files != null ? `${num(pair.with_files)} folders with files`
    : (f.folders_with_files == null ? '' : `${num(f.folders_with_files)} folders holding files`),
    f.deepest_folder_depth == null ? '' : `deepest level ${num(f.deepest_folder_depth)}`, ext.capped_words ? 'capped' : '',
    `measured${day(ext.surveyed_at) ? ` · ${day(ext.surveyed_at)}` : ''}`);
  return sectionHtml('measures', !fold || fold.open, W.measuresHeading, answer, attrs, `
    <div class="text-caveat text-ink" data-fs-measures-by>${esc(W.measuresBy(day(ext.surveyed_at), ext.led_by))}${
  tailHtml(W.measuresBy(day(ext.surveyed_at), ext.led_by), ext.report_sentence)}</div>
    ${capped}
    <div class="text-provenance ${rows.kept ? 'text-ink-muted' : 'text-state-warn'}" data-fs-measures-rows data-fs-rows-kept="${rows.kept ? 'yes' : 'no'}">${esc(rows.kept ? W.rowsKept(rows.files, rows.runs_kept) : W.rowsNotKept(rows.error))}</div>
    <div class="text-provenance text-ink-muted" data-fs-measures-published>${pub}</div>
    <div class="mt-s2">
      ${statRow('Deepest level', num(f.deepest_folder_depth))}
      ${pair && pair.words ? `<div data-fs-measures-folders>${statRow('Folders', pair.words)}</div>`
    : statRow('Folders holding files', f.folders_with_files == null ? dash : `${num(f.folders_with_files)} · the top folder included; empty folders are not`)}
      ${own && !own.measured ? `<div data-fs-measures-ownership="not-measured">${statRow('Owners and modes', own.words)}</div>` : `
      ${statRow('Owners', seenThrough(num(o.distinct_owners), fidelity, 'owner'))}
      ${statRow('Groups', seenThrough(num(o.distinct_groups), fidelity, 'group'))}
      ${statRow('World-readable', num(o.world_readable_files))}
      ${statRow('Modes', modes || dash)}
      ${own && own.words ? `<div data-fs-measures-ownership="caveat" class="text-caveat text-ink-muted">${esc(`owners and modes: ${own.words}`)}</div>` : ''}`}
      ${statRow('Not entered', notWalked || 'none')}
    </div>
    ${hashDetailHtml(h)}
    ${!h.off && h.coverage && h.coverage.state === 'capped' ? overrideHtml(override) : ''}
    ${(f.largest_folders || []).length ? measureTableHtml('largest', 'Heaviest folders', ['Folder', 'Depth', 'Files', 'Size'],
      f.largest_folders.map((x) => [x.path, num(x.depth), num(x.files), fmtBytes(x.bytes)])) : ''}
    ${(f.depth_histogram || []).length ? measureTableHtml('depths', 'By depth', ['Depth', 'Folders', 'Files', 'Size'],
      f.depth_histogram.map((x) => [String(x.depth), num(x.folders), num(x.files), fmtBytes(x.bytes)])) : ''}
    ${narrativesHtml(narr, ext.narratives_not_shown, ns)}`);
}

/** Walk measures' rows: its narratives; a table (heaviest folders, by depth) collapses it whatever the count. */
function measuresRows(ext) {
  const f = (ext && ext.folders) || {};
  return { rows: ((ext && ext.narratives) || []).length,
    hasTable: !!((f.largest_folders || []).length || (f.depth_histogram || []).length) };
}

const STATE_WORDS = {
  measured: 'profiled', sampled: 'profiled · sampled', not_applicable: 'not read · format', not_permitted: 'not permitted',
  over_limit: 'over the limit · not read', unreadable: 'could not be parsed', secret_name: 'secret-looking name · not opened',
  link_not_followed: 'linked · not followed', not_installed: 'not installed', egeria_unchecked: 'could not check Egeria',
  submit_failed: 'refused by Egeria', submitted: "submitted to Egeria", no_columns: 'no column profile in Egeria\'s report',
  not_reachable: 'not reachable from here', header_suspect: 'profiled · header looks like data',
  file_system_name_unknown: "file system's name in Egeria not known",
};
const sourceWords = (s) => (String(s || '').startsWith('egeria:') ? `Egeria · report ${String(s).slice(7, 15)}` : s === 'resource-explorer' ? 'RE' : '');

/** The data-file profiles (Files build step 5): the cost line BEFORE the press, then the run's counts, each from stored rows. */
export function fileProfilesHtml(fp, fold = null, read = null) {
  const W = FOLDER_SURVEY_WORDS;
  if (!fp) return '';
  if (fp.error) return `<div data-fp data-fp-state="error" class="mt-s3 text-provenance text-state-warn">${esc(fp.error)}</div>`;
  const price = fp.price || {};
  const run = fp.run;
  // W51: after an Egeria-led survey with no walk of RE's own, the prerequisite is Measure beside: the price says so and
  // points at the press (the same action as the card's own button).
  const pointer = price.needs === 'measure_beside'
    ? ` <button type="button" data-fs-act="measure" data-fp-measure-pointer title="${esc(W.measureBesideHelp)}"
        class="cursor-pointer bg-transparent p-0 text-caveat text-accent-ink underline">${esc(W.measureBeside)} →</button>` : '';
  const head = `<div class="text-caps uppercase tracking-caps text-ink-muted">${esc(W.profilesHeading)}</div>
    <div data-fp-price class="text-caveat text-ink">${esc(price.words || '')}${pointer}</div>`;
  if (!run) return `<div data-fp data-fp-state="none" class="mt-s3">${head}<div class="text-provenance text-ink-muted">${esc(W.noProfiles)}</div></div>`;
  const c = run.counts || {};
  const egeriaLines = [c.submitted ? W.submitted(c, localTime(run.run_id), read && read.failed, wholeDays(run.run_id)) : '', c.not_installed ? W.notInstalled(c.not_installed) : '',
    c.egeria_unchecked ? W.egeriaUnchecked(c.egeria_unchecked) : '', c.submit_failed ? W.submitFailed(c.submit_failed) : '',
    c.file_system_name_unknown ? W.fsNameUnknown(c.file_system_name_unknown) : '']
    .filter(Boolean);
  const other = W.otherStates(c);
  const pub = run.publish && run.publish.pre_reset
    ? preResetHtml(run.publish.pre_reset)
    : esc(run.publish
      ? W.published(run.publish.report_guid, run.publish.annotations_in_egeria != null ? `${num(run.publish.annotations_in_egeria)} of ${num(run.publish.annotation_count)} annotations in Egeria` : '')
      : W.notPublished);
  const rows = (run.files || []).map((f) => [f.file_path, STATE_WORDS[f.state] ? `${STATE_WORDS[f.state]}${f.state === 'not_applicable' ? ` ${f.format || '(none)'}` : ''}` : f.state,
    sourceWords(f.stats_source), f.columns ? num(f.columns) : dash,
    f.sample_ratio != null && f.sample_ratio < 1 ? `${W.sampled} ${(f.sample_ratio * 100).toFixed(1)}%` : '']);
  // W53: Egeria's per-file refusals, each in its own words beside the file; the GUIDs a refusal names (two cataloguers
  // of one path) sit behind "the numbers behind this", never in the sentence.
  const refusals = (run.files || []).filter((f) => f.egeria_error).map((f) => `<div data-fp-refusal="${esc(f.file_path)}" class="text-provenance text-state-warn">
      <span class="font-glyph" aria-hidden="true">⚠</span> ${esc(f.file_path)} · <span data-fp-refusal-words>${esc(f.egeria_error)}</span>${
  (f.egeria_holders || []).length ? ` <details data-fp-refusal-holders class="inline"><summary class="inline cursor-pointer text-accent-ink underline">the numbers behind this ›</summary>
        <ul class="m-0 list-none p-0 text-ink-muted">${f.egeria_holders.map((h) => `<li data-fp-holder="${esc(h.guid)}"><span class="tnum">${esc(h.guid)}</span>${
  h.created_by ? ` · created by ${esc(h.created_by)}` : ''}${h.qualified_name ? ` · ${esc(h.qualified_name)}` : ''}</li>`).join('')}</ul></details>` : ''}</div>`).join('');
  // The price (before the next press) and Egeria's refusals stay outside the fold: they are answers, not evidence.
  const body = `<div data-fp-run class="text-caveat text-ink">${esc(W.profiledAt(day(run.run_id)))} · <span data-fp-words>${esc(run.words || '')}</span></div>
    ${other ? `<div data-fp-other class="text-provenance text-ink-muted">${esc(other)}</div>` : ''}
    <div data-fp-published class="text-provenance text-ink-muted">${pub}</div>
    ${rows.length ? measureTableHtml('profiles', 'Files', ['File', 'State', 'Source', 'Columns', 'Sampled'], rows) : ''}
    ${run.files_not_shown ? `<div class="text-provenance text-ink-muted">and ${num(run.files_not_shown)} more</div>` : ''}`;
  const answer = words(W.profiledAt(day(run.run_id)), run.words || '');
  return `<div data-fp data-fp-state="profiled" class="mt-s3">
    ${sectionHtml('profiles', !fold || fold.open, W.profilesHeading, answer, 'data-fp-section', body, 'none')}
    <div data-fp-price class="text-caveat text-ink">${esc(price.words || '')}</div>
    ${egeriaLines.map((l) => `<div data-fp-egeria class="text-provenance text-state-warn"><span class="font-glyph" aria-hidden="true">⚠</span> ${esc(l)}</div>`).join('')}
    ${refusals}
  </div>`;
}

/** Data-file profiles' rows: the files in its table. */
function profilesRows(fp) {
  const n = fp && fp.run ? (fp.run.files || []).length : 0;
  return { rows: n, hasTable: n > 0 };
}

/** F12: the price line, shown before the Survey press. The server's words, from the stored walk; never a guessed number. */
export function priceLineHtml(price, lead = '') {
  if (!price) return '';
  return `<div data-fs-price data-fs-priced="${price.priced ? 'yes' : 'no'}" class="mt-[2px] text-caveat text-ink-muted">${esc(words(lead, price.words || FOLDER_SURVEY_WORDS.notPriced))}</div>`;
}

const STEP_GLYPH = { measured: '●', nothing_found: '○', not_established: '◌', not_applicable: '–' };

/** One derived step: its results in its own words, or that it has not run or is not installed. */
/** `said`: what the step's own closed line already says; a result in the same words is not said again under it. */
function derivedStepHtml(s, said = '') {
  const W = FOLDER_SURVEY_WORDS;
  const head = `<span class="font-medium text-ink">${esc(s.name)}</span>`;
  if (!s.installed) {
    return `<li data-fs-step="${esc(s.step)}" data-fs-step-state="not_installed" class="text-provenance">${head} · <span class="text-state-warn">${esc(s.missing_reason)}</span></li>`;
  }
  if (!s.run) {
    return `<li data-fs-step="${esc(s.step)}" data-fs-step-state="not_run" class="text-provenance">${head} · <span class="text-ink-muted">${esc(W.notRun)}</span></li>`;
  }
  // W2b G-5: a step whose measures answer in the same words is said once (two "not established · no content hashes"
  // read as the step listed twice).
  const seen = new Set();
  const told = (x) => !!said && said.includes(plainWords(x || ''));
  const results = (s.results || []).filter((r) => r.published || !told(r.summary || r.reason) || !told(r.reason)).filter((r) => {
    const k = [r.state, r.state_words, r.summary, r.reason, r.published ? 1 : 0].join('\u0001');
    if (seen.has(k)) return false;
    seen.add(k); return true;
  }).map((r) => {
    const absent = r.state === 'not_established' || r.state === 'not_applicable';
    return `<div data-fs-result="${esc(r.measure)}" data-fs-result-state="${esc(r.state || 'no_envelope')}">
      <span class="font-glyph" aria-hidden="true">${STEP_GLYPH[r.state] || '?'}</span> ${esc(r.state_words || '')} · ${esc(plainWords(r.summary))}${r.published ? ` <span data-fs-result-published class="text-ink-muted">· ${esc(W.derivedPublished(r.published.report_guid))}</span>` : ''}
      ${absent && r.reason && !String(r.summary || '').includes(r.reason) ? `<div class="ml-s3 text-ink-muted">${esc(plainWords(r.reason))}</div>` : ''}</div>`;
  }).join('');
  return `<li data-fs-step="${esc(s.step)}" data-fs-step-state="run" class="text-provenance">${head} · <span class="text-ink-muted">${esc(W.derivedAt(day(s.run)))}</span>${
    results ? `<div data-fs-step-body class="ml-s2 border-l border-rule pl-s3">${results}</div>` : ''}</li>`;
}

/** Files build step 6: the derived steps' stored results, each in the step's own words (state words, summary, and the
 *  reason when it could not measure). A step never run is "not run yet"; an uninstalled one names its package. */
export function derivedHtml(derived, fold = null) {
  const W = FOLDER_SURVEY_WORDS;
  if (!derived) return '';
  if (derived.error) return `<div data-fs-derived data-fs-derived-state="error" class="mt-s3 text-provenance text-state-warn">${esc(derived.error)}</div>`;
  const steps = derived.steps || [];
  if (!steps.length) return '';
  const rows = steps.map((s) => derivedStepHtml(s)).join('');
  return sectionHtml('derived', !fold || fold.open, W.derivedHeading, derivedAnswer(steps), 'data-fs-derived', `
    <div class="text-provenance text-ink-muted">${esc(W.derivedKept)}</div>
    <ul class="m-0 list-none p-0">${rows}</ul>`);
}

/** "5 steps · 4 measured · 1 not established · derived · 2026-11-01": the results by their state words, the steps not run
 *  or not installed said as such, never folded into a count of nothing. */
function derivedAnswer(steps) {
  // W2b G-5/F-7: counted by STEP, so the counts add up to the steps ("5 steps · 1 measured · 1 nothing found · 6 not
  // established" counted results). A step that ran is said by its most informative result (stepState).
  const ran = steps.filter((s) => s.installed && s.run).map(stepState);
  const by = (st) => ran.filter((x) => x === st).length;
  const notRun = steps.filter((s) => s.installed && !s.run).length;
  const notInstalled = steps.filter((s) => !s.installed).length;
  const last = steps.map((s) => s.run || '').filter(Boolean).sort().pop();
  return words(`${num(steps.length)} step${steps.length === 1 ? '' : 's'}`, by('measured') ? `${num(by('measured'))} measured` : '',
    by('nothing_found') ? `${num(by('nothing_found'))} nothing found` : '',
    by('not_established') ? `${num(by('not_established'))} not established` : '',
    by('not_applicable') ? `${num(by('not_applicable'))} not applicable` : '',
    notRun ? `${num(notRun)} ${FOLDER_SURVEY_WORDS.notRun}` : '', notInstalled ? `${num(notInstalled)} not installed` : '',
    last ? FOLDER_SURVEY_WORDS.derivedAt(day(last)) : '');
}

/** A run step's one state: measured if any measure measured, else nothing found, else not applicable when every result
 *  says so, else not established (a step with no results stored is not established). */
export function stepState(s) {
  const st = new Set((s.results || []).map((r) => r.state));
  if (st.has('measured')) return 'measured';
  if (st.has('nothing_found')) return 'nothing_found';
  if (st.size && [...st].every((x) => x === 'not_applicable')) return 'not_applicable';
  return 'not_established';
}

/** Derived from the walk's rows: one per step and one per result line. */
const derivedRows = (derived) => ({ rows: ((derived && derived.steps) || []).reduce((n, s) => n + 1 + ((s.run && s.results) || []).length, 0),
  hasTable: false });

/** Files build step 7: the narrative files read in full. The price BEFORE the press, then the stored run's own words. */
export function narrativeDocsHtml(nd) {
  const W = FOLDER_SURVEY_WORDS;
  if (!nd) return '';
  if (nd.error) return `<div data-fs-narr data-fs-narr-state="error" class="mt-s3 text-provenance text-state-warn">${esc(nd.error)}</div>`;
  const price = nd.price || {};
  const head = `<div class="text-caps uppercase tracking-caps text-ink-muted">${esc(W.narrativeHeading)}</div>
    <div data-fs-narr-price data-fs-narr-priced="${price.priced ? 'yes' : 'no'}" class="text-caveat text-ink">${esc(price.words || W.notPriced)}</div>`;
  const run = nd.run;
  if (!run) return `<div data-fs-narr data-fs-narr-state="none" class="mt-s3">${head}<div class="text-provenance text-ink-muted">${esc(W.narrativeNotRead)}</div></div>`;
  return `<div data-fs-narr data-fs-narr-state="read" class="mt-s3">${head}
    <div data-fs-narr-run class="text-caveat text-ink">${esc(W.narrativeReadAt(day(run.ran_at)))} · <span data-fs-narr-words>${esc(run.words || '')}</span></div>
    ${run.stale ? `<div data-fs-narr-stale class="text-provenance text-state-warn"><span class="font-glyph" aria-hidden="true">⚠</span> ${esc(W.narrativeStale)}</div>` : ''}
    <div class="text-provenance text-ink-muted">${esc(run.stated || '')}</div>
    <div class="text-provenance text-ink-muted">${esc(nd.kept || '')}</div>
  </div>`;
}

/** TR-107 R1: the verdicts that make a column a data-class proposal. Mirrors file_class_match.PROPOSED_VERDICTS
 *  (Python); change both together. */
export const PROPOSED_VERDICTS = new Set(['matched', 'partial_match']);

const VERDICT_WORDS = { matched: 'matches', partial_match: 'partly matches', unmatched_patterned: 'a pattern no class has · proposal',
  no_match: 'no class matched', inconclusive: 'inconclusive', not_sampled: 'not sampled', no_candidates: 'not compared',
  not_applicable: 'not applicable' };

/** Files build step 8: the data-class match over the file profiles. What the press reads BEFORE it, then the stored run's
 *  words, the proposals worth a person's look (privacy-relevant, established, or a pattern no class has), and the names. */
export function classMatchHtml(cm, fold = null) {
  const W = FOLDER_SURVEY_WORDS;
  if (!cm) return '';
  if (cm.error) return `<div data-fs-class data-fs-class-state="error" class="mt-s3 text-provenance text-state-warn">${esc(cm.error)}</div>`;
  const price = cm.price || {};
  const head = `<div class="text-caps uppercase tracking-caps text-ink-muted">${esc(W.classHeading)}</div>
    <div data-fs-class-price data-fs-class-priced="${price.priced ? 'yes' : 'no'}" class="text-caveat text-ink">${esc(price.words || W.notPriced)}</div>`;
  const run = cm.run;
  if (!run) return `<div data-fs-class data-fs-class-state="none" class="mt-s3">${head}<div class="text-provenance text-ink-muted">${esc(W.classNotRun)}</div></div>`;
  // TR-107 R3: the Proposals table lists the data-class matches only; a pattern no class has is in its own folded list;
  // no_match is a count in the run's words, never listed.
  const shown = (run.matches || []).filter((m) => PROPOSED_VERDICTS.has(m.verdict));
  const patterned = (run.matches || []).filter((m) => m.verdict === 'unmatched_patterned');
  const rows = shown.map((m) => [m.file_path, m.header_suspect ? '(header looks like data)' : m.column,
    VERDICT_WORDS[m.verdict] || m.verdict, m.matched_display_name || (m.detected_patterns || []).join(', ') || dash,
    m.privacy_relevant ? 'yes' : '', m.statement]);
  const pRows = patterned.map((m) => [m.file_path, m.header_suspect ? '(header looks like data)' : m.column,
    (m.detected_patterns || []).join(', ') || dash, m.privacy_relevant ? 'yes' : '', m.statement]);
  const names = (run.name_signals || []).map((n) => [n.file_path, (n.words || []).join(', ')]);
  const notOpened = (run.file_outcomes || {}).egeria_profiled;
  const readForMatching = (run.file_outcomes || {}).egeria_profiled_sampled;
  const body = `<div data-fs-class-run class="text-caveat text-ink">${esc(W.classAt(day(run.ran_at)))} · <span data-fs-class-words>${esc(run.words || '')}</span></div>
    ${readForMatching ? `<div data-fs-class-egeria-read class="text-provenance text-ink-muted">${esc(`${num(readForMatching)} file${readForMatching === 1 ? '' : 's'} profiled by Egeria · values read by Resource Explorer for matching only`)}</div>` : ''}
    ${notOpened ? `<div data-fs-class-egeria class="text-provenance text-ink-muted">${esc(`${num(notOpened)} file${notOpened === 1 ? '' : 's'} profiled by Egeria · could not be read here, so not sampled`)}</div>` : ''}
    <div class="text-provenance text-ink-muted">${esc(run.rule || '')}</div>
    ${rows.length ? measureTableHtml('class-match', 'Proposals', ['File', 'Column', 'Verdict', 'Class or pattern', 'Privacy', 'Statement'], rows) : ''}
    ${pRows.length ? `<details data-fs-class-patterned class="mt-s2"><summary class="cursor-pointer text-caveat text-ink">${esc(`Patterned, no data class · ${num(pRows.length)}`)}</summary>
      ${measureTableHtml('class-patterned', 'Patterned, no data class', ['File', 'Column', 'Pattern', 'Privacy', 'Statement'], pRows)}</details>` : ''}
    ${names.length ? `<div data-fs-class-names class="text-provenance text-ink">${esc(W.classNames(run.name_signal_files))}</div>
      ${measureTableHtml('class-names', 'Names', ['File', 'Words'], names)}` : ''}`;
  // The price and the stale warning stay outside the fold.
  return `<div data-fs-class data-fs-class-state="matched" class="mt-s3">
    ${sectionHtml('classes', !fold || fold.open, W.classHeading, words(W.classAt(day(run.ran_at)), run.words || ''), 'data-fs-class-section', body, 'none')}
    <div data-fs-class-price data-fs-class-priced="${price.priced ? 'yes' : 'no'}" class="text-caveat text-ink">${esc(price.words || W.notPriced)}</div>
    ${run.stale ? `<div data-fs-class-stale class="text-provenance text-state-warn"><span class="font-glyph" aria-hidden="true">⚠</span> ${esc(W.classStale)}</div>` : ''}
  </div>`;
}

/** Personal or sensitive data's rows: the proposals and names in its tables. */
function classRows(cm) {
  const run = cm && cm.run;
  const n = run ? (run.matches || []).filter((m) => PROPOSED_VERDICTS.has(m.verdict) || m.verdict === 'unmatched_patterned').length
    + (run.name_signals || []).length : 0;
  return { rows: n, hasTable: n > 0 };
}

/** Each section's {rows, hasTable}, for whether it starts open. */
export function sectionRows(view) {
  const v = view || {};
  return { files: filesRows(v), measures: measuresRows(v.extensions), profiles: profilesRows(v.file_profiles),
    classes: classRows(v.class_match), derived: derivedRows(v.derived),
    layout: layoutRows(v.layout_profiles, layoutStepOf(v.derived)) };
}
export const SECTION_KEYS = ['files', 'measures', 'profiles', 'classes', 'layout', 'derived'];
/** The section a press fills, opened once for the paint after it (no preference written). */
export const PRESS_FILLS = { survey: 'files', measure: 'measures', profile: 'profiles', 'read-egeria': 'profiles',
  'match-classes': 'classes', derive: 'derived', 'layout-save': 'layout', 'layout-check': 'layout', 'layout-suggest': 'layout',
  'layout-choose': 'layout', 'layout-publish': 'layout', 'layout-withdraw': 'layout', 'layout-compare': 'layout' };

/** The whole card. `busy` is 'survey' | 'check' | 'publish' | 'measure' | 'publish-measures' | 'profile' | 'read-egeria' |
 *  'publish-profiles' | 'derive' | 'read-narratives' | 'match-classes' | ''. */
/** T71-8c: the card's presses that belong to each stage (filesystem_stage_surveys.STEPS, plus each step's own publish or
 *  read-back). A stage page shows its own; every other press is under "Run one step…". Derive runs the derived steps of
 *  Assessment and Analysis both, so it is on both. */
export const STAGE_ACTS = {
  scouting: ['check', 'type-key', 'attach', 'survey', 'publish'],
  discovery: ['measure', 'publish-measures', 'discovery-contents'],
  assessment: ['derive'],
  analysis: ['profile', 'read-egeria', 'publish-profiles', 'read-narratives', 'match-classes', 'suggest-terms', 'derive'],
};

/** S8e: each result section's home stage (BRIEF-T71-3's stage surveys: Scouting walks; Discovery reads narrative heads;
 *  Assessment checks layout conformance, permissions, duplicates and activity; Analysis profiles, matches classes, reads
 *  narrative files in full, and reads Layout Signals and Change). "Narrative files, read in full" is the Analysis step's
 *  result (its press, read-narratives, is Analysis's); the heads the walk found stay in Walk measures. A stage page draws its own sections in full and folds the others to one line each.
 *  Layouts have one home (W2b part 3, F-3): Assessment, where conformance is checked; Discovery keeps a one-line pointer
 *  under "From other stages…" (it was drawn on both, word for word).
 *  The derived steps split by stage: `DERIVED_ANALYSIS` on Analysis, the rest on Assessment. */
export const SECTION_HOME = { files: ['scouting'], measures: ['scouting'], narrative: ['analysis'], layout: ['assessment'],
  'derived-assessment': ['assessment'], profiles: ['analysis'], classes: ['analysis'], 'derived-analysis': ['analysis'] };
export const DERIVED_ANALYSIS = new Set(['fs_layout_signals', 'fs_change_rates']);
export const STAGE_LABEL = { scouting: 'Scouting', discovery: 'Discovery', assessment: 'Assessment', analysis: 'Analysis' };

/** The derived steps of one stage (`analysis` or else Assessment's); null when that leaves none. */
function derivedOf(derived, stage) {
  if (!derived || derived.error) return stage === 'assessment' ? derived : null;
  const steps = (derived.steps || []).filter((s) => DERIVED_ANALYSIS.has(s.analysis_id) === (stage === 'analysis'));
  return steps.length ? { ...derived, steps } : null;
}

/** One folded line for a section drawn on another stage: its heading and its one-line answer, from its own markup (the
 *  text there is escaped already). '' when the section draws nothing. */
export function foldedLine(html, names = '') {
  if (!html || !html.trim()) return '';
  const head = (html.match(/text-caps uppercase tracking-caps text-ink-muted">([^<]*)</) || [])[1] || '';
  const answer = (html.match(/data-fs-section-answer> · ([^<]*)</) || html.match(/data-fs-narr-words>([^<]*)</)
    || html.match(/data-fs-narr-priced="[a-z]+" class="[^"]*">([^<]*)</) || [])[1] || '';
  return head ? `${head}${names ? ` · ${esc(names)}` : ''}${answer ? ` · ${answer}` : ''}` : '';
}

/** The derived steps by name ("File activity, Duplicate files and Permissions"): a count alone never says where one is. */
function derivedNames(derived) {
  const names = ((derived && derived.steps) || []).map((s) => s.name).filter(Boolean);
  return names.length < 2 ? names.join('') : `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`;
}

export function folderSurveyCardHtml(view, { busy = '', error = '', open = null, keptNote = '', read = null, publishNote = '', layout = null, queuedLine = '', stage = '', stageUi = null, keyNote = '' } = {}) {
  const W = FOLDER_SURVEY_WORDS;
  const reach = (view && view.reach) || {};
  const canSurvey = !!reach.surveyor;     // a state that names who leads (Egeria expected or verified; RE-led)
  // Egeria leads and holds no folder asset: its Folder Survey would be refused, so Survey is drawn off, with the reason.
  const needsAsset = reach.surveyor === "Egeria's Folder Survey" && !!view && view.egeria_asset === false;
  const egeriaLeads = reach.surveyor === "Egeria's Folder Survey";
  const surveyHelp = needsAsset ? W.pressNoAssetHelp : egeriaLeads ? W.pressEgeriaHelp : canSurvey ? W.pressHelp : W.pressOffHelp;
  // An Egeria-led run is in flight (the view's `egeria_run_state`): the press says so and is off until it settles.
  const inFlight = !!view && IN_FLIGHT_STATES.includes(view.egeria_run_state);
  const surveyOn = !busy && canSurvey && !needsAsset && !inFlight;
  // D11: why the primary press is off, on one line (only while it is off for a reason a person can act on).
  const surveyWhy = busy || inFlight || surveyOn ? '' : needsAsset ? W.pressNoAssetWhy : W.pressNoLeadWhy;
  const surveyLabel = busy === 'survey' ? (egeriaLeads ? W.pressingEgeriaStart : W.pressing)
    : inFlight ? W.pressingEgeria(clock(view.egeria_run_since)) : egeriaLeads ? W.pressEgeria : W.press;
  // C3: the Publish also comes back while a chosen measure is not on the walk's report yet.
  const pendingRe = !!(view && view.published && Number(view.measures_pending) > 0);
  const needsPublish = view && view.state === 'measured' && view.surveyor && (!view.published || pendingRe)
    && view.surveyor !== "Egeria's Folder Survey" && reach.surveyor === 'Resource Explorer';
  // Egeria's Folder Survey leads: Resource Explorer's own walk measures what that survey does not keep, beside it.
  const besideEgeria = egeriaLeads;
  const ext = view && view.extensions;
  const needsPublishMeasures = !!(ext && ext.led_by === 'egeria' && (!ext.published || Number(ext.measures_pending) > 0)
    && ext.rows && ext.rows.kept);
  const fp = view && view.file_profiles;
  const fpRun = fp && fp.run;
  // `open` says which sections start open; without it each starts by its own rows (more than 8, or a table: collapsed).
  const rowsBy = sectionRows(view);
  const fold = (key) => ({ open: open && key in open ? !!open[key] : sectionStartsOpen(rowsBy[key]) });
  // A lab file system (lab_mode): every press that would send to Egeria is drawn off with the lab words. The server
  // refuses them anyway; this only says so before the press.
  const lab = !!(view && view.lab_no_egeria);
  const sends = new Set(['attach', 'publish', 'publish-measures', 'publish-profiles']);
  const btn = (act, label, on, help) => `<button type="button" data-fs-act="${act}" ${on ? '' : 'disabled'} title="${esc(help)}"
    class="shrink-0 cursor-pointer rounded-sm border ${on ? 'border-accent text-accent-ink' : 'border-rule-strong text-ink-muted'} bg-transparent px-2 py-[2px] text-caveat disabled:cursor-default">${esc(label)}</button>`;
  // A press that sends to Egeria is drawn off on a lab file system (the card says why on one line, below the presses).
  const sendOn = (act) => !(lab && sends.has(act));
  // The stage's own survey first (summary, cost, one press); the card's single presses below stay pressable on their own.
  // W2b part 3 (G-3): the offer to hash beyond the limits sits on the steps the cap limits: Assessment's content hashes
  // and Duplicate files (which compares those hashes). Scouting's walk measures keep a one-line pointer.
  const capped = !!(view && (((view.extensions || {}).hashing || {}).coverage || {}).state === 'capped' && !((view.extensions || {}).hashing || {}).off);
  const hashFrom = ((((view && view.extensions) || {}).hashing) || {}).from_walk;
  const fromWords = hashFrom ? ` · ${W.hashesFrom(storedTime(hashFrom))}` : '';
  const override = capped && (view.hash_override || view.hash_override_error || view.hash_override_line)
    ? overrideHtml({ offer: view.hash_override, error: view.hash_override_error, line: view.hash_override_line }) : '';
  const own = stage && STAGE_ACTS[stage] ? STAGE_ACTS[stage] : null;
  const plan = own ? stagePlanOf(view && view.stage_surveys, stage) : null;
  const steps = (plan && plan.steps) || [];
  // W2c D5: each step once, with its last result, its detail and its press. The rest of the card is what no step covers.
  const rows = Object.fromEntries(steps.map((s) => [s.id, { r: stepResult(view, s, plan), detail: stepDetailHtml(view, s, plan, { said: stepResult(view, s, plan).words, publishNote, read, layout, keptNote, lead: reach.surveyor === 'Resource Explorer' ? W.leadRe : '' }),
    open: open && `step:${s.id}` in open ? !!open[`step:${s.id}`] : false,
    // The offer to hash beyond the limits sits on the steps the cap limits (G-3); Duplicate files says what was hashed too.
    extra: !capped ? '' : isHashStep(s) ? override
      // With nothing hashed, its line already says to run Content hashes first: the limit is said there, on that step.
      : s.id === 'duplicates' && view.extensions.hashing.hashed_files !== 0 ? `<div data-fs-step-coverage class="text-provenance text-state-warn">${esc((view.extensions.hashing.coverage.words || '') + fromWords)}</div>${override}` : '',
    off: s.id === 'walk' && !surveyOn && !busy ? surveyWhy || surveyLabel
      : s.id === 'contents' && view && view.discovery_contents && !view.discovery_contents.ready ? W.contentsFirst : '' }]));
  const stageUiAll = { ...(stageUi || {}), busy: !!busy, rows };
  const covered = new Set(steps.flatMap((s) => (s.kind === 'check' ? ['check'] : s.kind === 'press' ? [s.press] : [])));
  const derivedCovered = steps.length && ((derivedOf(view && view.derived, stage === 'analysis' ? 'analysis' : 'assessment') || {}).steps || [])
    .every((d) => steps.some((s) => s.analysis_id === d.analysis_id));
  if (derivedCovered) covered.add('derive');
  // W2b G-1: does this stage have a survey block to hold the rest? (stageSurveyHtml draws nothing without a plan)
  const hasStageBlock = !!plan;
  // Every press the card can offer now, in its usual order; a stage page shows its own and folds the rest (T71-8c).
  const presses = [
    ['check', btn('check', busy === 'check' ? W.checking : W.check, !busy, W.checkHelp)],
    view && view.stored_key && ['type-key', typeKeyPressHtml(view.stored_key, !!busy)],
    needsAsset && ['attach', btn('attach', busy === 'attach' ? W.attaching : W.attach, !busy && sendOn('attach'), W.attachHelp)],
    ['survey', btn('survey', surveyLabel, surveyOn, surveyHelp)],
    needsPublish && ['publish', btn('publish', W.publish, !busy && sendOn('publish'), W.publishHelp)],
    besideEgeria && ['measure', btn('measure', busy === 'measure' ? W.measuringBeside : W.measureBeside, !busy, W.measureBesideHelp)],
    needsPublishMeasures && ['publish-measures', btn('publish-measures', W.publish, !busy && sendOn('publish-measures'), W.publishHelp)],
    fp && fp.price && fp.price.walk && ['profile', btn('profile', busy === 'profile' ? W.profiling : W.profilePress, !busy, W.profilePressHelp)],
    fpRun && fpRun.counts && fpRun.counts.submitted && ['read-egeria', btn('read-egeria', busy === 'read-egeria' ? W.reading : W.readEgeria, !busy, W.readEgeriaHelp)],
    fpRun && !(fpRun.publish && fpRun.publish.complete) && fpRun.counts && fpRun.counts.by_re && ['publish-profiles', btn('publish-profiles', busy === 'publish-profiles' ? W.publishing : W.publishProfiles, !busy && sendOn('publish-profiles'), W.publishProfilesHelp)],
    derivable(view).length && ['derive', btn('derive', busy === 'derive' ? W.deriving : W.derivePress, !busy, W.deriveHelp)],
    view && view.narrative_docs && view.narrative_docs.price && view.narrative_docs.price.files && ['read-narratives', btn('read-narratives', busy === 'read-narratives' ? W.narrativeReading : W.narrativePress, !busy, W.narrativePressHelp)],
    view && view.class_match && view.class_match.price && view.class_match.price.columns && ['match-classes', btn('match-classes', busy === 'match-classes' ? W.classMatching : W.classPress, !busy, W.classPressHelp)],
    view && view.class_match && view.class_match.price && view.class_match.price.columns && ['suggest-terms', btn('suggest-terms', busy === 'suggest-terms' ? W.termsSuggesting : W.termsPress, !busy, W.termsPressHelp)],
    view && view.discovery_contents && view.discovery_contents.ready && ['discovery-contents', btn('discovery-contents', busy === 'discovery-contents' ? W.contentsReading : W.contentsPress, !busy, W.contentsHelp)],
  ].filter(Boolean).map(([act, html]) => ({ act, html }));
  const mine = own ? presses.filter((p) => own.includes(p.act) && !covered.has(p.act)) : presses;
  const drawn = (act) => mine.some((p) => p.act === act);     // the line under a press goes where the press is
  const rest = own ? presses.filter((p) => !own.includes(p.act)) : [];
  // W2b part 3 (F-2): another stage's presses are not drawn here: each is one line under "From other stages…", with a
  // link to the stage that owns it (its first home in STAGE_ACTS).
  const homeOf = (act) => Object.keys(STAGE_ACTS).find((k) => STAGE_ACTS[k].includes(act)) || 'scouting';
  const otherPresses = rest.map((p) => ({ home: homeOf(p.act), act: p.act, line: (p.html.match(/>([^<]*)<\/button>/) || [])[1] || p.act }));
  const label = own ? (plan && plan.label) || stage[0].toUpperCase() + stage.slice(1) : '';
  const checkRow = covered.has('check');
  const rowUsed = mine.length || !checkRow;
  const lead = `${rowUsed ? `
    ${steps.length && !mine.length ? '' : `<div class="${hasStageBlock ? 'mt-s3 ' : ''}text-caps uppercase tracking-caps text-ink-muted">${esc(steps.length ? W.alsoHere : own ? W.stageHeading(label) : W.heading)}</div>`}
    <div class="mt-[2px] flex flex-wrap items-baseline gap-s2" data-fs-stage-steps-row="${esc(stage)}">
      ${checkRow ? '' : reachLineHtml(reach, keptNote)}
      ${mine.map((p) => p.html).join('')}
    </div>` : ''}
    ${view && view.stored_key ? '<div data-fs-key-slot></div>' : ''}${keyNote ? `<div data-fs-key-note class="mt-[2px] text-provenance text-ink">${esc(keyNote)}</div>` : ''}
    ${pressLineHtml(queuedLine, esc)}
    ${surveyWhy && (!steps.length || (steps.some((s) => s.press === 'survey') && !steps.some((s) => s.id === 'walk'))) ? `<div data-fs-survey-why class="mt-[2px] text-provenance text-ink-muted">${esc(surveyWhy)}</div>` : ''}${lab ? `<div data-fs-lab class="mt-[2px] text-provenance text-accent-ink">${esc(LAB_PRESS_HELP)} · publishing is off</div>` : ''}
    ${steps.length ? '' : priceLineHtml(view && view.price, reach.surveyor === 'Resource Explorer' && drawn('survey') ? W.leadRe : '')}
    ${besideEgeria && view && drawn('measure') ? `<div data-fs-measure-price class="mt-[2px] text-caveat text-ink-muted">${esc(words(W.leadEgeria, (view.measure_price || {}).words || W.notPriced))}</div>` : ''}
    ${error ? `<div data-fs-error class="mt-[2px] text-provenance text-state-warn">${esc(error)}</div>` : ''}`;
  const inner = resultSectionsHtml(view, { stage: own ? stage : '', fold, publishNote, read, layout, otherPresses, steps });
  // W2b G-1: on a stage page the survey block CONTAINS the stage's steps, presses and results (they were its peers).
  return `<div id="fs-folder-survey" class="mt-s3 mb-s3" data-fs-card>
    ${hasStageBlock ? stageSurveyHtml(view && view.stage_surveys, stage, { ...stageUiAll, lead, inner })
    : `${own ? stageSurveyHtml(view && view.stage_surveys, stage, stageUiAll) : ''}${lead}${inner}`}
  </div>`;
}

const isHashStep = (s) => s.id === 'hashes' || s.id === 'hashes-beside';
/** What a step's row opens to: the result sections that are its own, drawn open; '' when there is nothing to show yet. */
function stepDetailHtml(view, s, plan, { said = '', publishNote, read, layout, keptNote, lead }) {
  const W = FOLDER_SURVEY_WORDS;
  if (!view) return '';
  const flat = { open: 'flat' };
  const ext = view.extensions;
  if (s.kind === 'check') return reachLineHtml(view.reach || {}, keptNote);
  if (s.kind === 'analysis') {
    const d = derivedStepOf(view, s.analysis_id);
    if (s.id === 'layout') return layoutSectionHtml(view, flat, { ...(layout || {}), said, suggestHasRow: ((plan && plan.steps) || []).some((x) => x.id === 'suggest') });
    if (!d || !(d.run || !d.installed)) return '';
    const one = derivedStepHtml(d, said);
    // Nothing left to add to the closed line: no fold that opens to the same sentence.
    return d.run && !/data-fs-result=/.test(one) ? '' : `<ul class="m-0 list-none p-0">${one}</ul>`;
  }
  if (s.id === 'walk') {
    return `${priceLineHtml(view.price, lead)}${view.state === 'measured' ? folderResultsHtml(view, flat, publishNote) : ''}${
      ext ? walkMeasuresHtml(ext, flat, publishNote, view.fidelity, { elsewhere: true }) : ''}`;
  }
  if (s.id === 'heads' || s.id === 'measure') {
    const h = view.narrative_heads;
    return `${s.id === 'measure' ? `<div data-fs-measure-price class="text-caveat text-ink-muted">${esc(words(W.leadEgeria, (view.measure_price || {}).words || W.notPriced))}</div>` : ''}${
      h && h.files_read ? narrativesHtml(h.entries || [], h.not_shown) : ''}`;
  }
  if (s.id === 'contents') {
    return (view.discovery_contents || {}).at && (plan.contents || []).length
      ? `<ul data-fs-stage-contents class="m-0 list-none p-0 text-ink">${plan.contents.map((l) => `<li>${esc(l)}</li>`).join('')}</ul>` : '';
  }
  if (isHashStep(s)) return ext && ext.hashing && !ext.hashing.off ? hashDetailHtml(ext.hashing) : '';
  if (s.id === 'profile') return fileProfilesHtml(view.file_profiles, flat, read);
  if (s.id === 'match') return classMatchHtml(view.class_match, flat);
  if (s.id === 'narratives') return narrativeDocsHtml(view.narrative_docs);
  return '';
}

/** The result sections a stage's steps already hold in their rows, by step id. */
const SECTION_IN_ROW = { walk: ['files', 'measures'], narratives: ['narrative'], profile: ['profiles'], match: ['classes'], layout: ['layout'] };

/** The result sections. With no stage, all of them as before. On a stage page (S8e), that stage's own sections in full and
 *  every other stage's under one folded "From other stages…", one line each with a link to the stage that owns it. */
function resultSectionsHtml(view, { stage, fold, publishNote, read, layout, otherPresses = [], steps = [] }) {
  const W = FOLDER_SURVEY_WORDS;
  const d = view && view.derived;
  const parts = [
    ['files', () => folderResultsHtml(view, fold('files'), publishNote)],
    ['measures', () => walkMeasuresHtml(view && view.extensions, fold('measures'), publishNote, view && view.fidelity,
      stage ? { elsewhere: true }
        : view && (view.hash_override || view.hash_override_error || view.hash_override_line)
          ? { offer: view.hash_override, error: view.hash_override_error, line: view.hash_override_line } : null)],
    ['narrative', () => narrativeDocsHtml(view && view.narrative_docs)],
    ['profiles', () => fileProfilesHtml(view && view.file_profiles, fold('profiles'), read)],
    ['classes', () => classMatchHtml(view && view.class_match, fold('classes'))],
    ['layout', () => layoutSectionHtml(view, fold('layout'), layout)],
    ['derived-assessment', () => derivedHtml(stage ? derivedOf(d, 'assessment') : d, fold('derived'))],
    ['derived-analysis', () => (stage ? derivedHtml(derivedOf(d, 'analysis'), fold('derived')) : '')],
  ];
  if (!stage) return parts.filter(([k]) => k !== 'derived-analysis').map(([, f]) => f()).join('\n    ');
  // W2c D5: what a step's row holds is not drawn again; a derived step the plan does not name keeps its own section.
  const held = new Set(steps.flatMap((s) => SECTION_IN_ROW[s.id] || []));
  const left = (which) => {
    const x = derivedOf(d, which);
    if (!x || x.error) return steps.some((s) => s.kind === 'analysis') ? null : x;
    const more = x.steps.filter((y) => !steps.some((s) => s.analysis_id === y.analysis_id));
    return more.length ? { ...x, steps: more } : null;
  };
  const mine = parts.filter(([k]) => SECTION_HOME[k].includes(stage) && !held.has(k))
    .map(([k, f]) => [k, k.startsWith('derived-') && steps.length ? () => derivedHtml(left(k.slice(8)), fold('derived')) : f]).map(([, f]) => f()).join('\n    ');
  const others = parts.filter(([k]) => !SECTION_HOME[k].includes(stage))
    .map(([k, f]) => ({ home: SECTION_HOME[k][0], line: foldedLine(f(), k.startsWith('derived-') ? derivedNames(derivedOf(d, k.slice(8))) : '') })).filter((o) => o.line)
    .concat(otherPresses.map((o) => ({ home: o.home, line: esc(o.line), act: o.act })));
  const fromOthers = others.length ? `
    <details data-fs-other-stages class="mt-s3"><summary class="cursor-pointer text-provenance text-ink-muted">${esc(W.fromOtherStages)}</summary>
      <ul class="mt-[2px] text-provenance">${others.map((o) => `<li data-fs-other-line="${esc(o.home)}"${o.act ? ` data-fs-other-press="${esc(o.act)}"` : ''}>${o.line} · <button type="button" data-fs-go-stage="${esc(o.home)}" class="cursor-pointer bg-transparent p-0 text-caveat text-accent-ink underline">${esc(W.onStage(STAGE_LABEL[o.home]))}</button></li>`).join('')}</ul></details>` : '';
  return `${mine}${fromOthers}`;
}

/** F1 step 2 stage B: the "Layout profiles" section, above "Derived from the walk". `layout` = { draft, error, busy } (the
 *  mount's own state); the profiles and the saved choice are `view.layout_profiles` (null when they could not be read). */
function layoutSectionHtml(view, fold, layout) {
  if (!view) return '';
  const step = layoutStepOf(view.derived);
  const data = view.layout_profiles || null;
  const ui = { said: (layout && layout.said) || '', suggestHasRow: !!(layout && layout.suggestHasRow),
    foldList: !!(layout && layout.foldList), data, error: (layout && layout.error) || view.layout_profiles_error || '', draft: (layout && layout.draft) || new Set((data && data.chosen) || []),
    signedIn: !!whoAmI(), busy: (layout && layout.busy) || '', step, walkKept: derivable(view).includes(LAYOUT_STEP),
    suggest: suggestStepOf(view.derived), suggestWalkKept: derivable(view).includes(SUGGEST_STEP),
    units: view.layout_units || null, unitsError: view.layout_units_error || '',
    drift: view.layout_drift || null, driftError: view.layout_drift_error || '',
    publish: view.layout_publish || null, publishReadError: view.layout_publish_error || '',
    publishError: (layout && layout.publishError) || '', publishBusy: (layout && layout.publishBusy) || '',
    ...((layout && layout.links) || {}),
    compare: view.layout_compare || null, compareReadError: view.layout_compare_error || '',
    compareError: (layout && layout.compareError) || '', compareBusy: (layout && layout.compareBusy) || '' };
  return sectionHtml('layout', fold.open, LAYOUT_WORDS.heading, layoutAnswer(data, step), 'data-fs-layout-section', layoutBodyHtml(ui));
}

const whoAmI = () => (state.me && (state.me.user_id || state.me.username || state.me.egeria_user)) || '';
const storage = () => { try { return globalThis.localStorage || null; } catch { return null; } };

/** The installed derived steps, by analysis id: what the Derive press runs. Only once a walk has kept rows to read. */
function derivable(view) {
  const ext = view && view.extensions;
  if (!(ext && ext.rows && ext.rows.kept)) return [];
  return ((view.derived && view.derived.steps) || []).filter((s) => s.installed).map((s) => s.analysis_id);
}

/** Mount the card into `host` and wire its presses. `onChange(act, { failed })` runs after a press (the
 *  native-survey row below follows an Egeria-led run; a failed press changed nothing, so the parent leaves the card). Returns the repaint function. */
/** P1: open the confirm for one folder under its line. The options come from the server (which also says a refusal);
 *  the press is asked again on the server. On success `onPromoted(result)` opens the new resource. */
export async function openPromote(host, slug, locator, onPromoted) {
  const slot = [...host.querySelectorAll('[data-fs-sub-promote-form]')].find((d) => d.dataset.fsSubPromoteForm === locator);
  if (!slot) return;
  let o;
  try { o = await getSubResourceOptions(slug, locator, state.investigation || ''); } catch (err) {
    slot.innerHTML = `<div data-fs-sub-promote-error class="mt-[2px] text-state-warn">${esc(err.message || 'The choices could not be read.')}</div>`;
    return;
  }
  const draw = (ui = {}) => {
    slot.innerHTML = promoteFormHtml(o, ui);
    const form = slot.querySelector('form[data-fs-sub-promote-confirm]');
    if (!form) return;
    const sel = form.querySelector('[data-fs-sub-investigation]');
    sel.addEventListener('change', () => { form.querySelector('[data-fs-sub-new-row]').hidden = sel.value !== 'new'; });
    form.querySelector('[data-fs-sub-promote-cancel]').addEventListener('click', () => { slot.innerHTML = ''; });
    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      const body = promoteBody(form, locator);
      draw({ busy: true });
      try {
        const got = await makeSubResource(slug, body);
        slot.innerHTML = '';
        await onPromoted(got);
      } catch (err) {
        o = { ...o, name: body.name };
        draw({ error: err.message || 'The resource was not made.' });
      }
    });
  };
  draw();
}

/** Open the resource just made: the sidebar is read again (it is new), then it is selected. */
async function onPromoted(got) {
  const app = await import('/static/next/app.js');
  await app.refreshGroupsAndSidebar();
  await app.selectResourceFromChat('filesystem', got.slug);
}

export async function mountFolderSurvey(host, slug, { onChange = () => {}, stage = '', onGoStage = () => {} } = {}) {
  if (!host) return () => {};
  let view = null;
  let error = '';
  let filled = '';                                 // the section the last press filled: open for one paint
  let keptNote = '';                               // D10: "Check again" left a settled survey standing; said until the next press
  let readNote = null;                             // the last read-back of Egeria's CSV reports ({ waiting, failed })
  let publishNote = '';                            // C3: "already published · nothing new to send", until the next press
  let layoutDraft = null;                          // F1 stage B: the profiles ticked now (a Set); null = the saved choice
  let layoutError = '';                            // the last Save or Check layout press's own sentence
  let layoutPublishError = '';                     // RE layout L4: the last publish or withdraw press's own sentence
  let layoutPublishBusy = '';                      // RE layout L4: '<act>:<profile id>' while that press runs
  let layoutCompareError = '';                     // RE layout L5: the last Compare press's own sentence
  let links = {};                                  // nested folders: `folderLinksHtml`'s links…: what was read, the list shown, the last press
  let linksAsked = 0;                              // which read of the links is the newest: a late older answer is dropped
  let linksSlot = null;                            // where this mount drew them: gone from the page once the card is drawn over
  let layoutCompareBusy = '';                      // RE layout L5: 'layout-compare:<profile id>' while that press runs
  let keyForm = null;                              // the open "Type the key again" form: one element, kept across redraws
  let keyNote = '';                                // what storing the key came to, until the next press
  let queuedLine = '';                             // TR-71: the one line of a queued press (its own words), until the next press
  const stageUi = { line: '', error: '', last: '' };  // the stage survey's running line, its failures, and how its last run ended
  const touched = new Map();                       // S8e: the folds a person toggled, by detailsKey: kept across redraws
  const me = whoAmI();
  // Which sections start open: the press that just filled one, else the person's choice for this resource, else rows.
  const openMap = () => {
    const rowsBy = sectionRows(view);
    const steps = ((stagePlanOf(view && view.stage_surveys, stage) || {}).steps || []).map((s) => `step:${s.id}`);
    return Object.fromEntries([...SECTION_KEYS.map((k) => [k,
      sectionStartsOpen({ ...rowsBy[k], pref: readSectionPref(storage(), me, slug, k), justFilled: filled === k })]),
    // A step's row says its result closed, so it starts closed; the step just run opens once.
    ...steps.map((k) => [k, filled === k || readSectionPref(storage(), me, slug, k) === 'open'])]);
  };
  // A table in a closed section has no width to measure: it is made resizable when its section first opens.
  const enhanceOpen = () => host.querySelectorAll('table[data-rc-id]:not([data-rc-auto])').forEach((t) => {
    const d = t.closest('details');
    if (!d || (d.open && !d.parentElement.closest('details:not([open])'))) enhanceTable(t);                 // every /next data table resizes (colresize.js)
  });
  let busyWith = '';                               // the press running now: its own end reads and draws
  const paint = (busy = '') => {
    busyWith = busy;
    const open = openMap();
    const typingIn = keyForm && keyForm.contains(host.ownerDocument.activeElement) ? host.ownerDocument.activeElement : null;
    const caret = typingIn && 'selectionStart' in typingIn ? [typingIn.selectionStart, typingIn.selectionEnd] : null;
    host.innerHTML = folderSurveyCardHtml(view, { busy, error, open, keptNote, read: readNote, publishNote, queuedLine, stage, stageUi, keyNote,
      layout: { foldList: !!STAGE_ACTS[stage], draft: layoutDraft, error: layoutError, busy: busy && busy.startsWith('layout-') ? busy : '',
        publishError: layoutPublishError, publishBusy: layoutPublishBusy, compareError: layoutCompareError, compareBusy: layoutCompareBusy, links } });
    linksSlot = host.querySelector('[data-fs-links-slot]');
    // S8e: a poll tick repaints the card while a run is in flight (followPress / followChain onTick -> paint), which drew
    // every fold as the page would start it: one a person had just opened snapped shut. A fold the person toggled keeps
    // that state across every redraw (keyed by its data-* attributes); the section a press just filled still opens once.
    host.querySelectorAll('details').forEach((d) => {
      const k = detailsKey(d);
      if (!k) return;
      const mine = d.dataset.fsSection || (d.dataset.fsStepRow && `step:${d.dataset.fsStepRow}`);
      if (touched.has(k) && !(filled && mine === filled)) d.open = touched.get(k);
      const drawn = d.open;
      d.addEventListener('toggle', () => { if (d.open !== drawn || touched.has(k)) touched.set(k, d.open); });
    });
    if (keyForm) host.querySelector('[data-fs-key-slot]')?.appendChild(keyForm);
    if (typingIn) {                                    // a redraw while someone types leaves the cursor where it was
      typingIn.focus({ preventScroll: true });
      if (caret && caret[0] !== null) typingIn.setSelectionRange(...caret);
    }
    host.querySelectorAll('[data-fs-key-open]').forEach((b) => b.addEventListener('click', () => {
      keyNote = '';
      keyForm = keyForm || typeKeyForm(host.ownerDocument, slug, {
        onClose: () => { keyForm = null; paint(''); },
        onStored: async (out) => {
          keyForm = null;                              // the answer first: the read that follows can take seconds
          error = '';
          keyNote = out.words || '';
          if (view && out.reach) view.reach = out.reach;
          paint('');
          await read();
          paint('');
          onChange('type-key', { failed: false });
        },
      });
      paint('');
      keyForm.querySelector('[data-key-id]').focus();
    }));
    host.querySelectorAll('[data-fs-key-owner]').forEach((b) => b.addEventListener('click', async () => {
      const app = await import('/static/next/app.js');
      await app.selectResourceFromChat('filesystem', b.dataset.fsKeyOwner);
    }));
    host.querySelectorAll('[data-fs-act]:not([data-fs-link])').forEach((b) => b.addEventListener('click', () => press(b.dataset.fsAct, b)));
    wireLinks();
    host.querySelectorAll('[data-fs-stage-act]').forEach((b) => b.addEventListener('click', () => press(b.dataset.fsStageAct)));
    host.querySelectorAll('[data-fs-stage-run]').forEach((b) => b.addEventListener('click', () => runStage(b.dataset.fsStageRun)));
    // Check answers at once, and says when it left a settled survey standing: its own press, not a queued run.
    host.querySelectorAll('[data-fs-step-run]').forEach((b) => b.addEventListener('click', () => (b.dataset.fsStepRun === 'check'
      ? press('check') : runStage(b.dataset.fsStepStage, b.dataset.fsStepRun))));
    host.querySelectorAll('[data-fs-step-both]').forEach((b) => b.addEventListener('click', () => press('with-prerequisites', b)));
    host.querySelectorAll('[data-fs-go-stage]').forEach((b) => b.addEventListener('click', () => onGoStage(b.dataset.fsGoStage)));
    host.querySelectorAll('[data-fs-sub-promote]').forEach((b) => b.addEventListener('click', () => openPromote(host, slug, b.dataset.fsSubPromote, onPromoted)));
    host.querySelectorAll('[data-fs-hash-override-act]').forEach((b) => b.addEventListener('click', () => overridePress(b.dataset.fsHashOverrideAct)));
    if (view && view.layout_profiles) {
      layoutDraft = layoutDraft || new Set(view.layout_profiles.chosen || []);
      wireLayoutPicks(host, { data: view.layout_profiles, draft: layoutDraft, signedIn: !!whoAmI(), step: layoutStepOf(view.derived),
        walkKept: derivable(view).includes(LAYOUT_STEP) });
    }
    enhanceOpen();
    host.querySelectorAll('details[data-fs-section], details[data-fs-step-row]').forEach((d) => {
      let was = d.open;                                // a toggle the page made (the open it was drawn with) writes nothing
      d.addEventListener('toggle', () => {
        if (d.open === was) return;
        was = d.open;
        writeSectionPref(storage(), me, slug, d.dataset.fsSection || `step:${d.dataset.fsStepRow}`, d.open);   // best effort: the page works without storage
        if (d.open) enhanceOpen();
      });
    });
  };
  // Nested folders: read and drawn on their own, so the card never waits for them. Only their own place is redrawn.
  const wireLinks = () => linksSlot?.querySelectorAll('[data-fs-link]').forEach((b) => b.addEventListener('click', () => pressLinks(b.dataset.fsAct, b.dataset.fsLink)));
  const paintLinks = () => {
    if (!linksSlot || !linksSlot.isConnected) return;
    linksSlot.innerHTML = folderLinksHtml({ ...links, signedIn: !!whoAmI() });
    wireLinks();
  };
  const readLinks = async () => {
    linksAsked += 1;
    const asked = linksAsked;
    let got;
    try { got = { links: await getFilesystemFolderLinks(slug), linksReadError: '' }; } catch (e) { got = { links: null, linksReadError: e.message || String(e) }; }
    if (asked !== linksAsked) return;
    links = { ...links, ...got };
    paintLinks();
  };
  // The list is shown first; only "Add these to Egeria" writes, and only what that list said.
  const pressLinks = async (act, id) => {
    if (links.linksBusy) return;
    const { linksPlan: plan, ...rest } = links;
    links = { links: rest.links, linksReadError: rest.linksReadError };
    if (act === 'links-cancel') { paintLinks(); return; }
    links.linksBusy = id;
    if (act === 'links-plan') links.linksPlanning = id; else links.linksPlan = plan;
    paintLinks();
    const said = {};
    try {
      if (act === 'links-plan') said.linksPlan = await getFilesystemFolderLinksPlan(id);
      else {
        const out = await linkFilesystemFolders(id, plan.steps);
        said[out.state === 'done' ? 'linksSaid' : 'linksError'] = out.words;
      }
    } catch (e) { said.linksError = e.message || String(e); }
    if (act === 'links-add') await readLinks();
    links = { links: links.links, linksReadError: links.linksReadError, ...said };
    paintLinks();
    if (act === 'links-add') onChange(act, { failed: !!said.linksError });
  };
  // A successful re-read keeps the press's own error: it is cleared when the next press starts, never by the read
  // that follows a failed press (which used to wipe every press's failure before it was painted).
  const read = async () => {
    readLinks();                                   // not waited for: it reads Egeria, and fills its own place when it answers
    try { view = await getFolderSurvey(slug); } catch (e) { error = `could not read the folder survey: ${e.message}`; }
    // F1 stage B: the layout profiles and the saved choice are RE's own rows. A failed read is said in the section, never an
    // empty list; it never takes the rest of the card with it.
    if (view) {
      try { view.layout_profiles = await getFilesystemLayoutProfiles(slug); view.layout_profiles_error = ''; } catch (e) {
        view.layout_profiles = null; view.layout_profiles_error = e.message || String(e);
      }
      // The units the newest check recognised. A failed read is said under the result, never "none".
      try { view.layout_units = await getFilesystemLayoutUnits(slug, UNITS_SHOWN); view.layout_units_error = ''; } catch (e) {
        view.layout_units = null; view.layout_units_error = e.message || String(e);
      }
      // RE layout L3: drift between the two newest kept checks. A failed read is said under the result, never "no change".
      try { view.layout_drift = await getFilesystemLayoutDrift(slug); view.layout_drift_error = ''; } catch (e) {
        view.layout_drift = null; view.layout_drift_error = e.message || String(e);
      }
      // RE layout L4: what is published to Egeria per chosen profile. Reads Egeria; a failed read is said, never "not published".
      try { view.layout_publish = await getFilesystemLayoutPublish(slug); view.layout_publish_error = ''; } catch (e) {
        view.layout_publish = null; view.layout_publish_error = e.message || String(e);
      }
      // Whether the stored S3 key may be typed in again. A failed read is said beside the press, which is then off.
      if (view.uses_stored_key) {
        try { view.stored_key = await getFilesystemStoredKey(slug); } catch (e) {
          view.stored_key = { can_press: false, refusal: `could not check whether the key can be typed in here: ${e.message || e}`, owner: null };
        }
      }
      // S8g C2: a capped hash pass offers one pass beyond the limits; what it would do is the server's (a failed read is said)
      const cov = (((view.extensions || {}).hashing) || {}).coverage;
      if (cov && cov.state === 'capped') {
        try { view.hash_override = await getHashBeyondLimits(slug); view.hash_override_error = ''; } catch (e) {
          view.hash_override = null; view.hash_override_error = e.message || String(e);
        }
      }
      // RE layout L5: the stored comparisons. Reads RE only; a failed read is said, never "0 disagreements".
      try { view.layout_compare = await getFilesystemLayoutCompare(slug); view.layout_compare_error = ''; } catch (e) {
        view.layout_compare = null; view.layout_compare_error = e.message || String(e);
      }
    }
  };
  // S8g C2: "Go beyond the limits…": one confirm with the server's own cost words, then one queued run; Cancel stops it
  // at its next file and keeps what is done. The line after says what happened; a refusal is the server's words.
  const overridePress = async (act) => {
    const W = FOLDER_SURVEY_WORDS;
    const offer = (view && view.hash_override) || {};
    if (act === 'start') {
      const ok = await inPageConfirm({ title: W.overrideTitle, message: offer.confirm || '', confirmLabel: W.overrideYes });
      if (!ok) return;
    }
    try {
      const out = act === 'start' ? await startHashBeyondLimits(slug) : await cancelHashBeyondLimits(slug);
      view.hash_override_line = act === 'start' ? W.overrideStarted : (out && out.words) || '';
    } catch (e) {
      view.hash_override_line = e.message || String(e);
    }
    paint();
  };
  // TR-71: the slow presses are queued; the card follows the run's own activity row and shows its words on one line. A press that
  // could not be queued here answers as it always did (no activity id) and the card behaves as before.
  const follow = async (activityId, act) => {
    const { entry, unclaimed } = await followPress(activityId, { onTick: (e) => { queuedLine = pressLineOf(e); paint(act); } });
    if (unclaimed) { queuedLine = `${pressLineOf(entry)} · ${QUEUE_WORDS.unclaimed}`; error = QUEUE_WORDS.unclaimed; return; }
    queuedLine = pressLineOf(entry);
    const f = activityFailure(entry);
    if (f) error = failureText(f);
  };
  // One stage's survey: ONE queued server run whose steps run in turn in the worker (T71-1), asking once first when its
  // measured cost is above the threshold. The run's own row is the stage line; a failed step is said and the rest still run.
  // W2b part 3: `step` runs one of the stage's steps on its own (its own Run press); it asks first only when it reads the
  // folder itself (a press step: the walk, its hashes) and the stage asks. A step the survey would skip (`aloneOf`) runs
  // anyway when pressed alone, so it asks by its own cost, not by the survey's, which counts it as nothing.
  const runStage = async (which, step = '') => {
    const p = stagePlanOf(view && view.stage_surveys, which);
    if (!p) return;
    const one = step ? (p.steps || []).find((s) => s.id === step) : null;
    if (step && !one) return;
    const alone = aloneOf(one);
    if (alone ? alone.ask : asksFirst(p) && (!one || one.kind === 'press')) {
      const minutes = (view.stage_surveys || {}).threshold_minutes;
      const ok = await inPageConfirm({ confirmLabel: STAGE_SURVEY_WORDS.askYes, ...(alone
        ? { title: STAGE_SURVEY_WORDS.askStepTitle(shortLabel(one.label)), message: STAGE_SURVEY_WORDS.askStep(alone.cost, alone.ask_why, minutes) }
        : { title: STAGE_SURVEY_WORDS.askTitle(p.label), message: askMessage(p, minutes) }) });
      if (!ok) return;
    }
    error = ''; queuedLine = ''; stageUi.error = ''; stageUi.last = ''; stageUi.line = '';
    paint('stage');
    let out;
    try {
      out = await runStageSurvey(p, {
        start: () => runFilesystemStageSurvey(slug, which, step),
        onLine: (words) => { stageUi.line = words; paint('stage'); },
      });
    } catch (e) {
      out = { failed: [(e && e.message) || String(e)] };      // not started (refused: another press is running)
    }
    stageUi.error = out.failed.join(' · ');
    await read();
    filled = step ? `step:${step}` : '';
    paint('');
    filled = '';
    onChange(which === 'scouting' ? 'survey' : `stage-${which}`, { failed: !!out.failed.length });
  };
  const queueIt = async (act, body = {}) => {
    const out = await queueFilesystemPress(slug, act, body);
    if (out && out.status === 'started' && out.activity_id) await follow(out.activity_id, act);
    return out;
  };
  const press = async (act, el = null) => {
    if (act === 'publish' || act === 'publish-measures') {
      // Nothing is sent from this card: the file system's one Publish is on Curate.
      const { openCurate } = await import('/static/next/app.js');
      openCurate({ tab: 'curate_describe' });
      return;
    }
    error = '';
    layoutError = '';
    layoutPublishError = '';
    layoutCompareError = '';
    queuedLine = '';
    filled = '';
    keptNote = '';
    keyNote = '';
    publishNote = '';
    paint(act);
    try {
      if (act === 'check') {
        const out = await checkFilesystemReach(slug);
        keptNote = out && out.kept ? FOLDER_SURVEY_WORDS.keptLine(out.checked_date) : '';
      }
      else if (act === 'attach') await attachFilesystemRoot(slug);
      else if (act === 'survey') await queueIt(act, { publish: false });
      else if (act === 'measure') await queueIt(act, { publish: false });
      else if (act === 'profile') await queueIt(act);
      else if (act === 'read-egeria') {
        const out = await readFileProfilesFromEgeria(slug);
        readNote = out ? { waiting: out.waiting, failed: out.failed } : null;      // the response is no longer dropped
      }
      else if (act === 'publish-profiles') await publishFileProfiles(slug);
      else if (act === 'read-narratives') await queueIt(act);
      else if (act === 'match-classes' || act === 'suggest-terms') await queueIt(act);
      else if (act === 'with-prerequisites') {
        // T71-8a: Match with its missing step first (the Assessment line's press), said before it starts, ONE run.
        const both = el && el.dataset && el.dataset.fsStepBoth;
        const assess = stagePlanOf(view && view.stage_surveys, 'assessment') || {};
        const own = both && ((assess.steps || []).find((s) => s.needs_first && s.needs_first.for === both) || {}).needs_first;
        const sens = own ? { for: own.for, label: own.words, reads: own.reads } : assess.sensitive || {};
        const ok = await inPageConfirm({ title: STAGE_SURVEY_WORDS.prereqTitle(sens.label || 'both steps'),
          message: STAGE_SURVEY_WORDS.prereqAsk(sens.reads || '', sens.label || ''), confirmLabel: STAGE_SURVEY_WORDS.prereqYes });
        if (ok) {
          const out = await runStageSurvey({ steps: [1, 2] }, {
            start: () => runFilesystemWithPrerequisites(slug, sens.for || 'match-classes'),
            onLine: (w) => { queuedLine = w; paint(act); } });
          if (out.failed.length) error = out.failed.join(' · ');
        }
      }
      else if (act === 'discovery-contents') await queueIt(act);       // T71-8d
      else if (act === 'layout-save') {
        // The draft replaces the saved set; the server refuses an unknown id (with the list) and a missing permission.
        try {
          await putFilesystemLayoutProfiles(slug, [...(layoutDraft || [])]);
          layoutDraft = null;                      // re-seeded from what was saved
        } catch (e) { layoutError = e.message || String(e); }
      }
      else if (act === 'layout-suggest') {
        try {
          const started = await runFilesystemAnalysis(slug, SUGGEST_STEP);
          const f = activityFailure(await pollActivity(started.activity_id, { intervalMs: 500 }));
          if (f) layoutError = `${SUGGEST_STEP}: ${failureText(f)}`;
        } catch (e) { layoutError = e.message || String(e); }
      }
      else if (act === 'layout-choose') {
        // L2: one click adds the suggested profile(s) to the SAVED choice, through the same PUT as Save (the same event,
        // the same validation). The saved set is what is added to; ticks not yet saved are dropped with the repaint.
        const ids = String((el && el.dataset && el.dataset.fsLayoutChoose) || '').split(',').filter(Boolean);
        const saved = (view && view.layout_profiles && view.layout_profiles.chosen) || [];
        try {
          if (ids.length) await putFilesystemLayoutProfiles(slug, [...new Set([...saved, ...ids])]);
          layoutDraft = null;                      // re-seeded from what was saved
        } catch (e) { layoutError = e.message || String(e); }
      }
      else if (act === 'layout-publish' || act === 'layout-withdraw') {
        // RE layout L4: writes to Egeria, only here, on the press. The answer's words (published, or which parts exist
        // when it stopped part way) are said under the rows; a refusal is said with the server's reason.
        const id = (el && el.dataset && el.dataset.fsLayoutPublish) || '';
        // The mode as chosen on the row pressed: the card was repainted when the press started, and the new select
        // shows the default again, so it is read from the pressed button's own row.
        const row = el && el.closest ? el.closest('[data-fs-publish-row]') : null;
        const pick = row ? row.querySelector('[data-fs-layout-mode]') : null;
        layoutPublishBusy = `${act}:${id}`;
        paint(act);
        try {
          const out = act === 'layout-publish'
            ? await publishFilesystemLayout(slug, id, (pick && pick.value) || 'advisory')
            : await withdrawFilesystemLayout(slug, id);
          if (out && out.status === 'started' && out.activity_id) {
            // A queued publish: its row says how far it has got (segments n of m); its end says how it came out.
            const { entry, unclaimed } = await followPress(out.activity_id, { onTick: (e) => { queuedLine = pressLineOf(e); paint(act); } });
            queuedLine = pressLineOf(entry);
            const f = unclaimed ? null : activityFailure(entry);
            if (unclaimed) layoutPublishError = QUEUE_WORDS.unclaimed;
            else if (f) layoutPublishError = failureText(f);
          } else if (out && out.state !== 'published' && out.state !== 'withdrawn') layoutPublishError = out.words || '';
        } catch (e) { layoutPublishError = e.message || String(e); }
        layoutPublishBusy = '';
      }
      else if (act === 'layout-compare') {
        // RE layout L5: writes nothing to Egeria. A queued run's row says how far it has got; its end, how it came out.
        const id = (el && el.dataset && el.dataset.fsLayoutCompare) || '';
        // Its input is missing (Egeria's newest survey ran before the layout was published): ask, then ONE run that
        // surveys, waits for the report and compares (step_prerequisites). Declined: nothing runs.
        const prereq = (el && el.dataset && el.dataset.fsComparePrereq) || '';
        const CW = COMPARE_WORDS;
        const go = !prereq || await inPageConfirm({ title: CW.prereqTitle(prereq),
          message: CW.prereqAsk((el.dataset && el.dataset.fsCompareWhy) || ''), confirmLabel: CW.prereqYes });
        if (go) {
        layoutCompareBusy = `${act}:${id}`;
        paint(act);
        try {
          if (prereq) {
            const ran = await runStageSurvey({ steps: [1, 2, 3] }, {
              start: () => runFilesystemWithPrerequisites(slug, 'layout-compare', id),
              onLine: (w) => { queuedLine = w; paint(act); } });
            if (ran.failed.length) layoutCompareError = ran.failed.join(' · ');
          } else {
          const out = await compareFilesystemLayout(slug, id);
          if (out && out.status === 'started' && out.activity_id) {
            const { entry, unclaimed } = await followPress(out.activity_id, { onTick: (e) => { queuedLine = pressLineOf(e); paint(act); } });
            queuedLine = pressLineOf(entry);
            const f = unclaimed ? null : activityFailure(entry);
            if (unclaimed) layoutCompareError = QUEUE_WORDS.unclaimed;
            else if (f) layoutCompareError = failureText(f);
          }
          }
        } catch (e) { layoutCompareError = e.message || String(e); }
        layoutCompareBusy = '';
        }
      }
      else if (act === 'layout-check') {
        try {
          const started = await runFilesystemAnalysis(slug, LAYOUT_STEP);
          const f = activityFailure(await pollActivity(started.activity_id, { intervalMs: 500 }));
          if (f) layoutError = `${LAYOUT_STEP}: ${failureText(f)}`;
        } catch (e) { layoutError = e.message || String(e); }
      }
      else if (act === 'derive') {
        // ONE queued server run (T71-1): its steps run in turn in the worker; a failed one is said with its own reason, the
        // others still run. The page follows the run's row; leaving the page stops nothing.
        const out = await runFilesystemDerive(slug);
        if (!(out && out.activity_id)) throw new Error('The follow-on steps could not be started');
        const { failed } = await followChain(out.activity_id, { onLine: (w) => { queuedLine = w; paint(act); } });
        if (failed.length) error = failed.join(' · ');
      }
    } catch (e) {
      error = e.message || String(e);
    }
    await read();
    filled = PRESS_FILLS[act] || '';
    paint('');
    filled = '';
    onChange(act, { failed: !!error });   // a refused press leaves its sentence on screen: the parent must not re-mount over it
  };
  // F49: the read can take seconds on a large walk (egeria_v6: 4.1 s quiet, 70.6 s under load on 2026-11-03, most of it
  // the walk-derived price), so the card says it is reading until it answers (W50's rule), never an empty space.
  host.innerHTML = folderSurveyReadingHtml();
  await read();
  paint('');
  // W2c R1: a run that ended elsewhere (another tab, the worker, a schedule) shows here by itself. The card reads again in
  // place, unless a press here is running (its end does that) or someone is typing a key.
  const doc = host.ownerDocument;
  const onEnded = async (e) => {
    if (!host.isConnected) { doc.removeEventListener('re:runs-ended', onEnded); return; }
    if (e.detail?.slug !== slug || busyWith) return;
    await read();
    if (host.isConnected && !busyWith) paint('');
  };
  doc.addEventListener('re:runs-ended', onEnded);
  // How this stage's last survey ended when it did not finish (a step failed, or the server lost the run): said once.
  if (stage) {
    listActivity(30, { entityType: 'filesystem', entitySlug: slug }).then((rows) => {
      const words = lastRunWords(Array.isArray(rows) ? rows : [], stage);
      if (words && !stageUi.line) { stageUi.last = words; paint(''); }
    }).catch(() => {});
  }
  // TR-71: the person left a queued press running and came back: find it from its own activity row and follow it again.
  (async () => {
    try {
      const running = await findRunningPress(slug);
      if (!running) return;
      const act = pressIdOf(running);
      if (CHAIN_PRESSES.includes(act)) {
        // A chain (a stage's survey, Derive) still going on the server: follow its row to its end, as the press does.
        const c = chainRunOf(running) || {};
        const mine = act === 'stage-survey' && stage && c.stage === stage;
        const onLine = (w) => { if (mine) stageUi.line = w; else queuedLine = w; paint(mine ? 'stage' : act); };
        onLine(pressLineOf(running));
        const { failed, stepsRun } = await followChain(running.id, { onLine });
        if (mine) {
          // ends with the same words the press ends with
          stageUi.line = stepsRun === undefined && failed.length ? failed[0] : STAGE_SURVEY_WORDS.done(stepsRun ?? (c.m || 0), failed);
          stageUi.error = failed.join(' · ');
        } else if (failed.length) error = failed.join(' · ');
        await read();
        paint('');
        onChange(act === 'derive' ? 'derive' : act === 'with-prerequisites' ? 'match-classes'
          : (c.stage === 'scouting' ? 'survey' : `stage-${c.stage}`), { failed: !!failed.length });
        return;
      }
      queuedLine = pressLineOf(running);
      paint(act);
      await follow(running.id, act);
      await read();
      filled = PRESS_FILLS[act] || '';
      paint('');
      filled = '';
      onChange(act, { failed: !!error });
    } catch { /* nothing running, or the read failed: the card is as drawn */ }
  })();
  return () => paint('');
}

/** TR-70: the `onRows` handler that reads the pane again when a file system's live native row stops being live. The rows
 *  are followed by native-surveys.js (a read-back POST every 2 s for the first minute, then 10 s, a give-up at 10 minutes);
 *  this only decides when to re-read, so the card, the stage header and the questions move to the new survey with no manual
 *  reload. `reload` runs once per settle; a re-definition row is the definition cards' own business. */
export function reloadWhenFolderSurveySettles(initialRows, resourceType, reload) {
  const live = (rows) => resourceType === 'filesystem' && (rows || []).some((r) => r.kind !== 're_definition' && r.in_flight);
  let was = live(initialRows);
  return (rows) => {
    const now = live(rows);
    if (was && !now) { was = false; reload(); }
    was = was || now;
  };
}

/** The card's place while its read is out: the heading and "reading…", no press and no fact. */
export function folderSurveyReadingHtml() {
  return `<div id="fs-folder-survey" class="mt-s3 mb-s3" data-fs-card data-fs-reading>
    <div class="text-caps uppercase tracking-caps text-ink-muted">${esc(FOLDER_SURVEY_WORDS.heading)}</div>
    <div class="mt-[2px] text-caveat text-ink-muted">reading…</div>
  </div>`;
}
