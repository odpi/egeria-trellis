/* Start: the landing page (T71-4 slice b). One card per resource in scope, and "Add a resource".
 *
 * The page reads two endpoints (web/routes/start.py): the list, which is cheap and draws at once, then each card's
 * own detail, which fills that card when it comes back (rule C3: nothing waits for the slowest number). A card whose
 * read fails says so on that card; the others still fill.
 *
 * Each card: what it is (name, kind, owner, when it was last looked at); up to 3 numbers, where "none found", "not
 * surveyed yet" and "not counted yet" read differently and none of them is a bare 0; one muted survey line; up to 3
 * "needs you" lines, each a link to where that work is done; one primary button; and "Open in the workbench".
 *
 * The primary button runs nothing new. "Get a quick overview" is the Scouting press itself: for a file system the
 * same stage survey fs-stage-survey.js runs, for a repository the queued Scouting Scan. Review and Publish go to the
 * Curate section where that is done. While a run is in flight the card says so and updates itself (TR-70): the cards
 * in flight are read again on a timer, and the list is read again on a slower one, so a resource added elsewhere
 * appears without a reload.
 *
 * Slice d organises the page: a bar of search, kind tabs, state and disposition chips, an order and a layout (cards
 * or a list), all kept in the URL, with "Needs you" as its own first section. See "organise it" below.
 *
 * app.js owns navigation: `mountStart(host, deps)` is given `onOpen(link)` (open the workbench at a link) and
 * `onAdd(kind)` (open that kind's existing register flow). Pure functions are exported for the tests. */
import { getStartCards, getStartCard, queueRepoScoutingScan, queueRepoReadCodeAgain, getFolderSurvey,
  queueFilesystemPress, activityFailure, failureText, VALID_DISPOSITIONS, reimportOpenData,
  attachFilesystemRoot, runFilesystemStageSurvey, runDatabaseChain, runFilesystemWithPrerequisites,
  removeInvestigationMember, withdrawPublishWait, acceptMountSource, startChangeCheck, listActivity, getStartPress } from '/static/re-api.js';
import { watchRuns } from '/static/next/run-watch.js';
import { CHECK_WORDS } from '/static/next/change-checks.js';
import { kindNoun, kindTitle } from '/static/next/kind-names.js';
import { STAGE_SURVEY_WORDS, stagePlanOf, asksFirst, askMessage, runStageSurvey } from '/static/next/fs-stage-survey.js';
import { QUEUE_WORDS, pressLineOf, followPress } from '/static/next/fs-press-queue.js';
import { inPageConfirm } from '/static/next/confirm-dialog.js';
import { GROUP_LIMIT, GROUP_PRESSES, chooseResources, groupHtml, groupItems, runGroup, runHtml, storeClosed, storedClosed } from '/static/next/start-groups.js';
import { ago } from '/static/next/format.js';
import { detailsKey } from '/static/next/sections.js';
import { movedLineHtml } from '/static/next/project-moved.js';

const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

/** Placeholder words, in one table, for the wording pass (slice c). */
export const START_WORDS = {
  readCodeTitle: 'Read the code and survey it again?',
  readCodeYes: 'Survey again',
  partOf: 'Part of',                // P1: a part names the resource it is in
  // P1: a resource counts the parts made resources of their own, and opens their list. Not "sub-resources": that word
  // stays off the screen (wording-component-files-blueprint.test.mjs).
  subResources: 'Resources inside it',
  // The project owner's naming rule (2026-12-14, "Go with Home"): the header button says Home, beside "Resource
  // Explorer"; every heading, help text and message says "Resource Explorer Home". The view's id stays `start`.
  title: 'Resource Explorer Home',
  scope: (words) => `Showing ${words}.`,
  add: 'Add a resource',
  addKind: (kind) => `Add ${kind === 'open_data' ? 'open data' : `a ${kindNoun(kind)}`}`,
  open: 'Open in the workbench',
  reading: 'Reading…',
  readFailed: (why) => `This card could not be read: ${why}`,
  listFailed: (why) => `The resources could not be listed: ${why}`,
  none: 'No resources here yet. Add one to get started.',
  noMatch: 'Nothing here matches these filters.',
  // "Needs you" is what Home opens on: with nothing in it the page says so and shows the rest, never an empty page.
  nothingNeeds: 'Nothing needs you.',
  nothingNeedsHere: 'Nothing here needs you.',
  noneListed: 'No resource could be listed, so what needs you is not known.',
  needsNotKnown: 'Nothing found that needs you, but some resources could not be read.',
  showAllStates: 'Show all',
  // After Register (from Start): the new resource is shown at the top once, whatever the filters, and brought into view.
  justAdded: 'Just added',
  justAddedHelp: 'Shown here once, whatever the filters. Change a filter and it takes its usual place.',
  owner: (words) => words,
  // Says what it counts: any run on the resource (its newest activity row), not a survey, so "last activity 15d ago"
  // beside "Not surveyed yet" is no contradiction (the project owner's walk).
  lookedAt: (iso) => (iso ? `last activity ${ago(iso)}` : 'no activity yet'),
  // S8e: one line while a run is in flight, "Running: <step> · started <time>"; a bare "Running…" is never the step.
  inFlight: (words, since = '') => {
    const w = /^running…?$/i.test(String(words || '').trim()) ? '' : String(words || '').trim();
    return `Running: ${w || 'a run'}${since ? ` · started ${when(since)}` : ''}`;
  },
  runFailed: (why) => `the quick overview did not start: ${why}`,
  busy: 'Working…',
  busyHelp: 'A run is in progress; this card follows it.',
  // A button that cannot run here is never drawn disabled: its reason is said, and the workbench is offered instead.
  instead: (state) => (state === 'reimport' || state === 'could_not_read' ? 'Open it in the workbench' : 'Survey it in the workbench'),
  lastFailed: (why) => `The last run failed: ${why}`,
  why: 'Why?',
  takenOut: 'Taken out of the investigation. Publish it again when you are ready.',
  // A publish waiting for a private investigation's owner (publish_waits): a wait, never a run in flight.
  withdraw: 'Withdraw',
  withdrawTitle: 'Withdraw this publish?',
  withdrawAsk: 'It will not be published unless someone publishes it again. The wait stays in the activity log.',
  withdrawn: 'Withdrawn: not published.',
  withdrawFailed: (why) => `It could not be withdrawn: ${why}`,
  sourceAccepted: (words) => `Source accepted: ${words}. Detail every file again when you are ready.`,
  acceptFailed: (why) => `The source was not accepted: ${why}`,
  countedOn: (iso) => `(counted ${String(iso || '').slice(0, 10)})`,
  started: 'started; this card updates when it finishes',
  noNeeds: 'Nothing needs you right now.',
  next: (words) => `Next: ${words}`,
  // A card that has never been surveyed: one line saying what a survey would count, not three "not surveyed yet".
  // The combined press (a file system Egeria would survey, with no root folder in Egeria yet): attach, then the overview.
  attaching: 'Attaching the root folder to Egeria · starting',
  attached: 'Root folder attached in Egeria · read back',
  attachNotConfirmed: (why) => `The root folder was not confirmed in Egeria${why ? `: ${why}` : ''}. Nothing was surveyed.`,
  reachRefused: (sentence) => `The reach check says: ${sentence}. Nothing was surveyed.`,
  reachNotRun: (why) => `The reach check could not run (${why}). Nothing was surveyed.`,
  openSurveyStep: 'Open the Survey card in the workbench',
  pressReads: 'what this reads',   // the cost of a press that runs other steps first, one press away
  notSurveyedYet: 'Not surveyed yet.',
  notSurveyed: (labels, canOverview) => `Not surveyed yet. ${canOverview ? 'Get a quick overview' : 'Survey it in the workbench'} to count ${labels}.`,
  // W2b part 1 (H-1, H-2): each resource says in one line why it needs you, with one press; the rest is behind "more".
  moreFold: 'more',
  // The fold's own words when it holds other reasons: the one thing to press for them.
  moreReasons: (n) => `${n} more reason${n === 1 ? '' : 's'}`,
  upToDate: 'Up to date',
  staleAfter: (days) => `Out of date after ${days} days.`,
  // H-7: said once for the page, never on every card.
  noOwnerAll: 'No resource has an owner recorded.',
  noOwnerSome: (n) => `${n.toLocaleString('en-US')} resource${n === 1 ? ' has' : 's have'} no owner recorded.`,
  // H-8: the kind tabs and the disposition chips are folded under one line; the state chips are the one row.
  moreFilters: 'Kind and disposition',
  hiddenByFilters: (k) => `${k.toLocaleString('en-US')} hidden`,
  hiddenHelp: (k) => `${k.toLocaleString('en-US')} more ${k === 1 ? 'is' : 'are'} hidden by the kind, disposition or search filters.`,
};

/** The words a card head shows when no owner is recorded (start_summary._head); H-7 says that once for the page. */
export const NO_OWNER_WORDS = 'no owner recorded';
/** Whether a card's head names an owner. */
export const hasOwner = (head) => !!(head && (head.owner || (head.owner_words && head.owner_words !== NO_OWNER_WORDS)));

/** The reason each button of its own answers; every other button answers the needs line the server marks `for_button`. */
const BUTTON_REASON = { overview: 'not_surveyed', survey_again: 'stale', reimport: 'stale', match: 'not_matched' };

/** H-1/H-2: why a card needs you, as plain lines. A failure is first; then the reason the card's button answers, so the
 *  two never say different things; then the brief's fixed order: could not be read > stale > a review or a publish
 *  waiting > not matched > not published > no description. Each {kind, words}. A card in flight has none: its running line says what is
 *  happening. A card never surveyed says so. Empty: nothing needs you (up to date). */
export function cardReasons(card) {
  if (!card || card.error || card.in_flight) return [];
  const out = [];
  const needs = card.needs_you || [];
  if (card.last_run_failed) {
    out.push({ kind: 'failed', words: (card.last_run_problem && card.last_run_problem.line) || START_WORDS.lastFailed(card.last_run_failed) });
  }
  const ofNeed = (n) => ({ words: n.words, link: n.link || null, counts: n.counts !== false, ...(n.for_button ? { lead: true } : {}) });
  for (const n of needs) if (n.could_not_read) out.push({ kind: 'unread', ...ofNeed(n) });
  const b = card.button || {};
  if (b.state === 'overview') out.push({ kind: 'not_surveyed', words: 'not surveyed yet' });
  const st = card.stale || {};
  if (st.stale) out.push({ kind: 'stale', words: `stale: ${st.why}`, limit: st.limit_days || 0, counts: st.counts !== false });
  const plain = needs.filter((n) => !n.could_not_read && !n.not_published && n.words !== 'no description yet');
  for (const n of plain) out.push({ kind: n.waits_for_you ? 'wait' : 'need', ...ofNeed(n) });
  // W2b H-6: a match older than the newest survey is said as that, never as "none found" or "up to date".
  const older = (card.numbers || []).some((n) => n.state === 'match_older');
  const unmatched = older || b.state === 'match' || (card.numbers || []).some((n) => n.state === 'not_matched');
  if (unmatched) out.push({ kind: 'not_matched', words: older ? 'not matched since the last survey' : 'data classes not matched yet',
    counts: b.state === 'match' || !('counts' in st) });
  for (const n of needs) if (n.not_published) out.push({ kind: 'not_published', ...ofNeed(n) });
  for (const n of needs) if (n.words === 'no description yet') out.push({ kind: 'no_description', ...ofNeed(n) });
  // W2c H2: what the card is listed for comes first. Out of date (or not published) on a resource nobody has taken on is
  // said after it, not as the reason.
  const rank = (r) => (r.kind === 'failed' ? 0 : r.lead || r.kind === BUTTON_REASON[b.state] ? 1 : r.counts !== false ? 2 : 3);
  return out.map((r) => [rank(r), r]).sort((x, y) => x[0] - y[0]).map(([, r]) => r);
}

/** The one reason line: the first reason. The rest are in the fold, whose words count them. */
export function reasonHtml(reasons, button = null) {
  if (!reasons.length) return '';
  const [r] = reasons;
  const warn = r.kind === 'failed' || r.kind === 'unread' || r.kind === 'stale';
  const failedAttrs = r.kind === 'failed' ? ` data-start-last-failed ${helpAttr(LINE_HELP.lastFailed)}` : '';
  const limit = r.limit ? ` ${helpAttr(START_WORDS.staleAfter(r.limit))}` : '';
  // The reason opens where it is done, unless the card's press already goes there.
  const own = r.link && JSON.stringify(r.link) !== JSON.stringify((button && button.link) || null);
  const words = own ? `<button type="button" data-start-need${r.kind === 'unread' ? ' data-start-need-unread' : ''} data-start-link="${linkAttr(r.link)}" ${helpAttr(r.kind === 'unread' ? LINE_HELP.unread : LINE_HELP.need)}
    class="cursor-pointer bg-transparent p-0 text-left underline">${esc(r.words)}</button>` : esc(r.words);
  return `<div data-start-reason="${esc(r.kind)}"${failedAttrs}${limit} class="text-answer ${warn ? 'text-state-warn' : 'text-ink'}">${words}</div>`;
}

/** "a, b and c". */
const listWords = (xs) => (xs.length < 2 ? xs.join('') : `${xs.slice(0, -1).join(', ')} and ${xs[xs.length - 1]}`);

/** The survey line from the server's parts: each with its time as "2d ago", read when the card is drawn. W2c H5: the
 *  dates the row already shows (surveyed, imported) are left out. */
export function statusLine(card) {
  const parts = Array.isArray(card.status) && card.status.length && typeof card.status[0] === 'object' ? card.status : null;
  if (!parts) return card.status_words || '';
  const shown = (x) => (x.words === 'surveyed' && x.at && x.at === card.surveyed_at) || (x.words === 'imported' && x.at && x.at === card.imported_at)
    || x.words === 'not surveyed' || x.words === 'not surveyed yet';
  return parts.filter((x) => !shown(x)).map((x) => (x.at ? `${x.words} ${ago(x.at) || String(x.at).slice(0, 16).replace('T', ' ')}` : x.words)).join(' · ');
}

/** The URL params that name a place in the workbench. Start is the default only when the URL names none of them. */
export const PLACE_PARAMS = ['type', 'resource', 'stage', 'tab', 'table', 'worklist', 'perspectives'];

/** Does this URL ask for Start? Yes for `view=start`, and for a URL that names nothing; a deep link (`stage=`, `tab=`,
 *  a resource, a work list) opens where it points. */
export function startRequested(search) {
  const p = new URLSearchParams(search || '');
  if (p.get('view') === 'start') return true;
  if (p.get('view')) return false;
  return !PLACE_PARAMS.some((k) => p.has(k));
}

/** Where each "needs you" section is in Curate: the first of these the pane draws on the tab the link opened. Data
 *  classes are on Structure (T71-6 S1): a database's review section, or a file system's review lists. */
export const SECTION_SELECTORS = {
  'data-classes': '[data-db-review], [data-review-list], [data-db-review-feedback]',
  'glossary-terms': '[data-glossary-review]',
  description: '[data-curate-describe-head]',
  // The database's data-class match, in the analyses list on Analysis: where it is run again.
  'match-run': '[data-analysis-run="data_class_match"]',
  // An open dataset's page has its own publish block (open-data-kind.js), with no Curate publish status.
  publish: '[data-publish-status], [data-od-publish]',
  // T71-8b: a failed run opens where it ran: a file system's survey card on that stage.
  'survey-card': '[data-fs-card]',
  // Columns with a pattern no data class has: their list, in the data-class match on Analysis.
  'patterned-columns': '[data-fs-class-patterned]',
};

/** Whether `el` is drawn: neither it nor a parent is `hidden` (an inactive Curate tab's panel is). */
const shownEl = (el) => { for (let p = el; p; p = p.parentElement) if (p.hidden) return false; return true; };

/** Wait for a section to be drawn (the pane loads its parts on their own), then bring it into view. Gives up quietly
 *  after `tries`: the person is already on the right tab. Resolves whether it was found. A match inside a hidden tab
 *  panel is not the section in view, so it is never what this lands on (T71-6 S6). */
export async function scrollToSection(doc, section, { tries = 20, intervalMs = 250 } = {}) {
  const sel = SECTION_SELECTORS[section];
  if (!sel) return false;
  for (let i = 0; i < tries; i += 1) {
    const el = [...doc.querySelectorAll(sel)].find(shownEl);
    if (el) {
      // What the link names is opened, with every closed section around it: never a jump to a closed line.
      if (section === 'patterned-columns' || section === 'match-run') for (let p = el; p; p = p.parentElement) if (p.tagName === 'DETAILS') p.open = true;
      el.scrollIntoView?.({ behavior: 'smooth', block: 'start' });
      return true;
    }
    await new Promise((r) => setTimeout(r, intervalMs));
  }
  return false;
}

const linkAttr = (link) => esc(JSON.stringify(link || {}));

/** One hover line, given to both the mouse (`title`) and the keyboard and screen reader (`aria-description`), so no
 *  one gets the meaning by hover alone (T71-4 Part 4). Each line is about 12 words or fewer. */
export const helpAttr = (text) => (text ? `title="${esc(text)}" aria-description="${esc(text)}"` : '');

/** Survey again for a repository whose code a check found changed (repo_read_again.py RUN). */
const READ_CODE_AGAIN = 'repo_read_code_again';
/** What the card's one button does, by its state (start_summary.BUTTON_WORDS). */
export const BUTTON_HELP = {
  // Not "changes nothing in Egeria": where Egeria leads a file system's survey, this starts Egeria's Folder Survey,
  // which records a report and annotations in Egeria (review of #1208).
  overview: 'Runs the Scouting steps; usually takes minutes.',
  // The first press on Start that writes to Egeria: the register dialog said nothing is sent, so the hover says so plainly.
  attach_overview: 'Writes the root folder to Egeria, then runs the Scouting steps.',
  lab_overview: 'Runs the Scouting steps. Lab: nothing is sent to Egeria.',
  survey_again: 'Runs the quick overview again to bring the numbers up to date.',
  read_code_again: 'Downloads the code and surveys it again. Says how long first.',
  match: "Matches the profiled columns to Egeria's data classes. Nothing is sent.",
  match_prerequisites: 'Profiles the data files first, then matches them. Nothing is sent.',
  review: 'Opens the data classes to confirm or reject each one.',
  publish: 'Opens Publish, where you send this resource and its classes to Egeria.',
  reimport: 'Reads this dataset again from its portal.',
  // "Published" on Start is the resource itself in Egeria (start_summary._published), not its survey results, which the
  // workbench says are "kept here" (W3 re-walk, 2026-12-10): the words say which.
  up_to_date: 'Nothing here is waiting for you.',
  attend: 'Opens the place where the first thing waiting is done.',
  could_not_read: 'Part of this card could not be read.',
};
/** What each kind of line on a card means, and where its links go. */
export const LINE_HELP = {
  open: 'Opens this resource in the workbench.',
  need: 'Opens the workbench where this is done.',
  unread: 'Opens the workbench, where this can be read again.',
  stale: 'The last survey or import is out of date.',
  lastFailed: 'The newest run on this resource failed; the reason is shown.',
  takeOut: 'Asks first, then removes it from your private investigation.',
  wait: 'A publish waiting for its owner. It expires if nobody publishes it.',
  acceptSource: 'Asks first, then keeps where the path comes from now.',
  inFlight: 'A run is in progress; this card follows it.',
  status: 'When this resource was last surveyed, matched or read.',
  check: 'What the source said when it was last asked if it changed.',
};
/** What a number's state means, beside its words. */
export const NUMBER_HELP = {
  counted: 'Counted by the last survey.',
  kept: 'Counted by an earlier survey; the newest did not count this.',
  none_found: 'Counted by the last survey: there are none.',
  not_surveyed: 'No survey has run yet, so nothing is counted.',
  not_counted_yet: 'A survey ran but did not count this.',
  not_matched: 'No data-class match has run yet.',
  match_older: 'The newest data-class match ran before the newest survey.',
  could_not_read: 'This number could not be read.',
  not_reported: 'The publisher does not say.',
};

/** One number. Counted: the figure then its label. Anything else: the label then its state words, muted, never 0. */
export function numberHtml(n) {
  const label = esc(n.label);
  if (n.state === 'counted') {
    const shown = n.value === 1 && n.label_one ? esc(n.label_one) : label;
    // A count kept from an older survey than the newest says when it was counted, never reading as current.
    const asOf = n.as_of ? ` <span data-start-as-of class="text-provenance text-ink-muted">${esc(START_WORDS.countedOn(n.as_of))}</span>` : '';
    return `<div data-start-number="${label}" data-number-state="counted" ${helpAttr(n.as_of ? NUMBER_HELP.kept : NUMBER_HELP.counted)} class="text-answer"><span class="tnum text-ink">${esc(n.words)}</span> <span class="text-ink-muted">${shown}</span>${asOf}</div>`;
  }
  return `<div data-start-number="${label}" data-number-state="${esc(n.state)}" ${helpAttr(NUMBER_HELP[n.state])} class="text-answer"><span class="text-ink-muted">${label}:</span> <span class="${n.state === 'could_not_read' ? 'text-state-warn' : 'text-ink-muted'}">${esc(n.words)}</span></div>`;
}

/** One "needs you" line: a link to where it is done. */
export function needHtml(need) {
  return `<li><button type="button" data-start-need${need.could_not_read ? ' data-start-need-unread' : ''} data-start-link="${linkAttr(need.link)}"
    ${helpAttr(need.could_not_read ? LINE_HELP.unread : LINE_HELP.need)}
    class="cursor-pointer bg-transparent p-0 text-left text-caveat ${need.could_not_read ? 'text-state-warn' : 'text-accent-ink'} underline">${esc(need.words)}</button></li>`;
}

/** The card's one primary button, from the server's `button` (start_summary.button). Never a silent disabled button:
 *  while a run is in flight it says so (busy); one that cannot run here becomes "Survey it in the workbench" (or "Open
 *  it in the workbench"), and the card says why (`data-start-why`). Up to date is a state, not an action. */
export function buttonHtml(b) {
  if (!b) return '';
  if (b.state === 'up_to_date' && !b.busy && !b.in_flight) {
    // H-3: a state, not an action: a tick and the words, never a button.
    return `<span data-start-up-to-date ${helpAttr(BUTTON_HELP.up_to_date)} class="text-caveat text-state-ok">✓ ${esc(START_WORDS.upToDate)}</span>`;
  }
  if (b.busy || b.in_flight) {
    return `<button type="button" data-start-button="${esc(b.state)}" disabled aria-busy="true" ${helpAttr(START_WORDS.busyHelp)}
    class="max-w-full cursor-pointer whitespace-normal break-words text-left rounded-sm border border-rule-strong bg-transparent px-2 py-[2px] text-caveat text-ink disabled:cursor-default">${esc(START_WORDS.busy)}</button>`;
  }
  if (b.refused) {
    // This person may not start a survey of it: the button stays, disabled, and the card says why (`data-start-why`). The
    // workbench is not offered instead: it would be the same refusal.
    return `<button type="button" data-start-button="${esc(b.state)}" data-start-refused disabled ${helpAttr(b.why)}
    class="max-w-full whitespace-normal break-words text-left rounded-sm border border-rule-strong bg-transparent px-2 py-[2px] text-caveat text-ink-muted disabled:cursor-default">${esc(b.words)}</button>`;
  }
  if (!b.enabled && b.why) {
    // The reason is said as text on the card (`data-start-why`); the hover says what this button does.
    return `<button type="button" data-start-button="${esc(b.state)}" data-start-open data-start-instead ${helpAttr(LINE_HELP.open)}
    class="max-w-full cursor-pointer whitespace-normal break-words text-left rounded-sm border border-accent bg-transparent px-2 py-[2px] text-caveat text-accent-ink">${esc(START_WORDS.instead(b.state))}</button>`;
  }
  const on = !!b.enabled;
  const attrs = b.run ? `data-start-run="${esc(b.run)}"`
    : b.link ? `data-start-link="${linkAttr(b.link)}"` : '';
  const help = b.attach_first ? BUTTON_HELP.attach_overview : b.lab && b.state === 'overview' ? BUTTON_HELP.lab_overview
    : b.prerequisites ? BUTTON_HELP.match_prerequisites : b.run === READ_CODE_AGAIN ? BUTTON_HELP.read_code_again : BUTTON_HELP[b.state];
  const why = ` ${helpAttr(help || b.why || '')}${b.attach_first ? ' data-start-attach-first' : ''}`;
  return `<button type="button" data-start-button="${esc(b.state)}" ${attrs} ${on ? '' : 'disabled'}${why}
    class="max-w-full cursor-pointer whitespace-normal break-words text-left rounded-sm border ${on ? 'border-accent text-accent-ink' : 'border-rule-strong text-ink-muted'} bg-transparent px-2 py-[2px] text-caveat disabled:cursor-default">${esc(b.words)}</button>`;
}

/* ── organise it (slice d) ─────────────────────────────────────────────────────────────────────────────────────
 * A bar at the top filters and orders the cards in the browser, on what /api/start already returns: search, kind
 * tabs, state chips, disposition chips, an order and a layout. All of it is kept in the URL (app.js writes it), so a
 * reload, a shared link or a remount shows the same page. The counts on each tab and chip are over the cards the
 * other filters leave, so a count says what choosing it would show. */

export const KIND_ORDER = ['repo', 'db', 'filesystem', 'open_data'];
/** themes.css token per kind: --c-kind-<token> (text and border) and --c-kind-<token>-tint (the badge fill). */
const KIND_TOKEN = { repo: 'repo', db: 'db', filesystem: 'filesystem', open_data: 'open-data' };

/** The state chips. Each card has one state (`cardState`); "Not published", "Stale" and "Could not read" are facts a
 *  card may have beside its state, so their chips count every card with that fact (`FACT_CHIPS`), whatever its state.
 *  A card part of which could not be read is in Needs you (its "could not be read" lines count) and under Could not
 *  read; a card whose summary could not be read at all is under Could not read only. `reading` is the state until a
 *  card's detail comes back; it is in no chip. */
export const STATES = ['needs', 'not_published', 'stale', 'not_surveyed', 'in_progress', 'up_to_date', 'could_not_read'];
export const FACT_CHIPS = ['not_published', 'stale', 'could_not_read'];
export const STATE_LABELS = { all: 'All', needs: 'Needs you', not_published: 'Not published', stale: 'Stale',
  not_surveyed: 'Not surveyed', in_progress: 'In progress', up_to_date: 'Up to date', could_not_read: 'Could not read' };
export const STATE_HELP = {
  all: 'Every resource, whatever its state',
  needs: 'Waiting for you: a review, a description, or a publish.',
  not_published: 'The resource itself is not in Egeria yet, whatever its disposition',
  stale: 'Its last survey or import is out of date.',
  not_surveyed: 'Never surveyed: no numbers yet',
  in_progress: 'A survey or scan is running now',
  up_to_date: 'Surveyed, reviewed, and in Egeria: nothing waiting',
  could_not_read: 'Its summary, or part of it, could not be read.',
};
/** Dispositions Start leaves off until asked, as the sidebar's list does (start_summary.HIDDEN_BY_DEFAULT_DISPOSITIONS). */
export const HIDDEN_DISPOSITIONS = ['abandoned', 'ignored'];
/** The disposition chips: every disposition, then "no disposition" and "could not read", which are never the same. */
export const DISPOSITION_KEYS = [...VALID_DISPOSITIONS, 'none', 'could_not_read'];
export const DISPOSITION_LABELS = { none: 'no disposition', could_not_read: 'could not read' };
const dispLabel = (d) => DISPOSITION_LABELS[d] || d;
/** The chip a card's disposition is under: its disposition, "could_not_read" when the read failed, else "none". */
export function dispositionKey(head) {
  if (head.disposition != null) return head.disposition;
  return head.disposition_state === 'could_not_read' ? 'could_not_read' : 'none';
}
/** The disposition order (brief: investigating, using, tracking, undecided, then the rest). */
const DISPOSITION_RANK = { investigating: 0, using: 1, tracking: 2, undecided: 3, recommended: 4, abandoned: 5, ignored: 6 };
export const ORDERS = { needs: 'Needs attention first', name: 'Name', survey: 'Time since last survey',
  imported: 'Time since last import', disposition: 'Disposition', looked: 'Last activity' };
const STATE_RANK = { needs: 0, stale: 1, in_progress: 2, not_surveyed: 3, could_not_read: 4, reading: 5, up_to_date: 6 };
/** A section shows this many cards, then "Show all N". */
export const SECTION_LIMIT = 24;

/** The filters a URL with no Start params gives: the project owner's default is "Needs you" (2026-12-08). `disp` null
 *  is the default, no chip chosen: every card but the abandoned and ignored, so a card with no disposition, or one
 *  whose disposition could not be read, shows. A chosen set shows only the cards under a chosen chip. */
export const DEFAULT_FILTERS = Object.freeze({ kind: 'all', state: 'needs', disp: null, q: '', order: 'needs', layout: 'list' });

/** W2b part 1: List is the default view; a person who chose Cards keeps it (this browser remembers the choice). */
export const LAYOUT_KEY = 're.start.layout';
export function storedLayout() {
  try { const v = globalThis.localStorage?.getItem(LAYOUT_KEY); return v === 'cards' || v === 'list' ? v : ''; } catch { return ''; }
}
export function storeLayout(layout) {
  try { if (layout === 'cards' || layout === 'list') globalThis.localStorage?.setItem(LAYOUT_KEY, layout); } catch { /* private mode: the URL keeps it */ }
}

export const defaultDispositions = () => DISPOSITION_KEYS.filter((d) => !HIDDEN_DISPOSITIONS.includes(d));
const dispSet = (f) => new Set(f.disp ?? defaultDispositions());
const sameSet = (a, b) => a.size === b.size && [...a].every((x) => b.has(x));

/** Start's filters from a URL's query. Unknown values fall back to the default, never to an empty page. */
export function filtersFromSearch(search) {
  const p = new URLSearchParams(search || '');
  const pick = (key, ok, dflt) => (ok.includes(p.get(key)) ? p.get(key) : dflt);
  const f = {
    kind: pick('kind', ['all', ...KIND_ORDER], DEFAULT_FILTERS.kind),
    state: pick('state', ['all', ...STATES], DEFAULT_FILTERS.state),
    disp: null,
    q: (p.get('q') || '').slice(0, 200),
    order: pick('order', Object.keys(ORDERS), DEFAULT_FILTERS.order),
    layout: pick('layout', ['cards', 'list'], storedLayout() || DEFAULT_FILTERS.layout),
  };
  if (p.has('disp')) {
    const want = (p.get('disp') || '').split(',').filter((d) => DISPOSITION_KEYS.includes(d));
    f.disp = sameSet(new Set(want), new Set(defaultDispositions())) ? null : want;
  }
  return f;
}

/** The query for Start's filters: `view=start`, then only what differs from the default. */
export function filtersToSearch(f) {
  const p = new URLSearchParams();
  p.set('view', 'start');
  for (const k of ['kind', 'state', 'order', 'layout']) if (f[k] && f[k] !== DEFAULT_FILTERS[k]) p.set(k, f[k]);
  if (f.disp != null && !sameSet(new Set(f.disp), new Set(defaultDispositions()))) {
    p.set('disp', DISPOSITION_KEYS.filter((d) => f.disp.includes(d)).join(','));
  }
  if ((f.q || '').trim()) p.set('q', f.q.trim());
  return `?${p}`;
}

/** Which chip a card is under. `ui.busy`: a press this page started and is following. */
export function cardState(detail, ui = {}) {
  if (ui && ui.busy) return 'in_progress';
  if (!detail) return 'reading';
  if (detail.error) return 'could_not_read';
  if (detail.in_flight) return 'in_progress';
  const b = detail.button || {};
  if (b.state === 'overview') return 'not_surveyed';
  // The server says which needs count (start_summary.card: "not published yet" only for a resource taken on, or whose disposition could not be read).
  const needs = 'needs_attention' in detail ? !!detail.needs_attention
    : !!((detail.needs_you || []).length || b.state === 'review' || b.state === 'publish');
  if (needs) return 'needs';
  if (detail.stale && detail.stale.stale) return 'stale';
  return 'up_to_date';
}

/** The facts a card has beside its state, for the "Not published" and "Stale" chips. */
export function cardFacts(detail) {
  if (!detail) return { not_published: false, stale: false, could_not_read: false };
  if (detail.error) return { not_published: false, stale: false, could_not_read: true };
  return { not_published: detail.not_published === true, stale: !!(detail.stale && detail.stale.stale),
    could_not_read: (detail.could_not_read || []).length > 0 };
}

/** Is an item under state chip `s`? A fact chip asks the fact; the others ask the card's one state. */
export const underState = (it, s) => (s === 'all' ? true
  : FACT_CHIPS.includes(s) ? !!(it.facts && it.facts[s]) : it.state === s);

/** Search: every word typed must be in the name, the slug, the kind or the owner. */
export function matchesQuery(head, q) {
  const words = String(q || '').toLowerCase().split(/\s+/).filter(Boolean);
  if (!words.length) return true;
  const hay = `${head.name} ${head.slug} ${kindNoun(head.kind)} ${kindTitle(head.kind)} ${head.owner_words || ''}`.toLowerCase();
  return words.every((w) => hay.includes(w));
}

/** Is a card under the chosen disposition chips? Every card is under exactly one: its disposition, "could not read"
 *  or "no disposition". The default set holds both of the last two, so the default view never hides a card it
 *  cannot place; a chosen set shows only what it names (walk 2: "abandoned" alone shows only the abandoned). */
const passesDisposition = (head, set) => set.has(dispositionKey(head));

/** The disposition chips' help. */
export const DISPOSITION_HELP = 'Show resources by your decision about them. Abandoned and ignored start hidden.';

const byName = (a, b) => String(a.head.name).toLowerCase().localeCompare(String(b.head.name).toLowerCase()) || a.head.slug.localeCompare(b.head.slug);
const at = (iso) => { const t = Date.parse(iso || ''); return Number.isNaN(t) ? null : t; };

/** Sort items ({head, state}) by an order. A missing time is never a zero: never surveyed counts as the oldest
 *  survey (first), never looked at as the least recent (last). */
export function orderItems(items, order) {
  const out = [...items];
  const cmp = {
    name: byName,
    needs: (a, b) => (STATE_RANK[a.state] - STATE_RANK[b.state]) || byName(a, b),
    survey: (a, b) => {
      const x = at(a.head.surveyed_at); const y = at(b.head.surveyed_at);
      if (x == null || y == null) return (x == null ? 0 : 1) - (y == null ? 0 : 1) || byName(a, b);
      return (x - y) || byName(a, b);
    },
    // Oldest import first. A resource with no import (a kind that is not imported) comes after every one that has.
    imported: (a, b) => {
      const x = at(a.head.imported_at); const y = at(b.head.imported_at);
      if (x == null || y == null) return (x == null ? 1 : 0) - (y == null ? 1 : 0) || byName(a, b);
      return (x - y) || byName(a, b);
    },
    disposition: (a, b) => ((DISPOSITION_RANK[a.head.disposition] ?? 9) - (DISPOSITION_RANK[b.head.disposition] ?? 9)) || byName(a, b),
    looked: (a, b) => {
      const x = at(a.head.last_looked_at); const y = at(b.head.last_looked_at);
      if (x == null || y == null) return (x == null ? 1 : 0) - (y == null ? 1 : 0) || byName(a, b);
      return (y - x) || byName(a, b);
    },
  }[order] || byName;
  return out.sort(cmp);
}

/** What the page shows for `items` ([{key, head, state, facts}]) and filters `f`: the "Needs you" section, the rest,
 *  the count on every tab and chip (over what the other filters leave) and out of how many there are in all, how
 *  many show, how many the disposition chips hide, and how many are still reading. One total everywhere: `total` is
 *  every resource in scope, and each tab's and chip's `of` is out of that total, not out of the filtered set. */
export function arrange(items, f) {
  const set = dispSet(f);
  const okKind = (it) => f.kind === 'all' || it.head.kind === f.kind;
  const okDisp = (it) => passesDisposition(it.head, set);
  const okQ = (it) => matchesQuery(it.head, f.q);
  const okState = (it) => underState(it, f.state);
  const counts = { kind: { all: 0 }, state: { all: 0 }, disp: {} };
  const of = { kind: { all: items.length }, state: { all: items.length }, disp: {} };
  const bump = (o, k) => { o[k] = (o[k] || 0) + 1; };
  let reading = 0;
  for (const it of items) {
    bump(of.kind, it.head.kind);
    bump(of.disp, dispositionKey(it.head));
    // A fact chip ("stale") counts by the fact below, never by the state as well: one card is one count.
    if (it.state !== 'reading' && !FACT_CHIPS.includes(it.state)) bump(of.state, it.state);
    for (const c of FACT_CHIPS) if (it.facts && it.facts[c]) bump(of.state, c);
    if (okDisp(it) && okQ(it) && okState(it)) {
      counts.kind.all += 1;
      bump(counts.kind, it.head.kind);
    }
    if (okKind(it) && okDisp(it) && okQ(it)) {
      counts.state.all += 1;
      if (it.state === 'reading') reading += 1;
      else if (!FACT_CHIPS.includes(it.state)) bump(counts.state, it.state);
      for (const c of FACT_CHIPS) if (it.facts && it.facts[c]) bump(counts.state, c);
    }
    if (okKind(it) && okQ(it) && okState(it)) bump(counts.disp, dispositionKey(it.head));
  }
  const visible = items.filter((it) => okKind(it) && okDisp(it) && okQ(it) && okState(it));
  const split = f.state === 'all' || f.state === 'needs';
  const needs = split ? orderItems(visible.filter((it) => it.state === 'needs'), f.order) : [];
  // Nothing needs you: the resources the other filters leave are shown instead of an empty page.
  const instead = f.state === 'needs' && visible.length === 0 && !reading ? items.filter((it) => okKind(it) && okDisp(it) && okQ(it)) : [];
  const rest = orderItems(instead.length ? instead : split ? visible.filter((it) => it.state !== 'needs') : visible, f.order);
  const unread = instead.some((it) => it.state === 'could_not_read' || (it.facts && it.facts.could_not_read));
  const all = f.kind === 'all' && f.disp == null && !(f.q || '').trim();
  return { needs, rest, noNeeds: !instead.length ? '' : unread ? 'unknown' : all ? 'all' : 'here', counts, of, shown: visible.length, total: items.length,
    hidden: f.disp == null ? items.filter((it) => !okDisp(it)).length : 0,
    reading: f.state === 'all' ? 0 : reading };
}

/** `a` (arrange's answer) with the just-added card `key` lifted out of its sections into `added`, whatever the filters:
 *  a resource registered from Start is shown at once, never behind "Nothing here matches these filters". */
export function withJustAdded(a, items, key) {
  if (!key) return a;
  const it = items.find((x) => x.key === key);
  if (!it) return a;
  return { ...a, added: [it], needs: a.needs.filter((x) => x.key !== key), rest: a.rest.filter((x) => x.key !== key) };
}

/** The line under the heading: what is showing, e.g. "12 of 151 resources (3 hidden) · repositories · needs you".
 *  "(3 hidden)" is what the default disposition view leaves off (abandoned and ignored). */
export function headerWords(a, f) {
  const hidden = a.hidden ? ` (${a.hidden.toLocaleString('en-US')} hidden)` : '';
  const parts = [`${a.shown.toLocaleString('en-US')} of ${a.total.toLocaleString('en-US')} resource${a.total === 1 ? '' : 's'}${hidden}`];
  if (f.kind !== 'all') parts.push(kindNoun(f.kind, 2));
  if (f.state !== 'all') parts.push(STATE_LABELS[f.state].toLowerCase());
  if (f.disp != null) parts.push(f.disp.length ? `disposition ${DISPOSITION_KEYS.filter((d) => f.disp.includes(d)).map(dispLabel).join(', ')}` : 'no disposition chosen');
  if ((f.q || '').trim()) parts.push(`matching “${f.q.trim()}”`);
  if (a.reading) parts.push(`${a.reading.toLocaleString('en-US')} still being read`);
  return parts.join(' · ');
}

/** The kind's colours, from themes.css (checked for contrast in every look by tests/test_themes_contrast.py). */
const kindColour = (kind, { fill = true } = {}) => {
  const t = KIND_TOKEN[kind];
  if (!t) return '';
  return ` style="color: rgb(var(--c-kind-${t})); border-color: rgb(var(--c-kind-${t}));${fill ? ` background-color: rgb(var(--c-kind-${t}-tint));` : ''}"`;
};

/** The coloured kind badge: the kind word inside it, so colour is never the only signal. */
export function kindBadgeHtml(kind) {
  return `<span data-start-kind data-start-kind-badge="${esc(kind)}" ${helpAttr(`This is a ${kindNoun(kind)}`)}
    class="inline-block rounded-pill border px-2 text-caps"${kindColour(kind)}>${esc(kindNoun(kind))}</span>`;
}

/** The card's disposition: its word, or "could not read" when the read failed (never "no disposition"). */
const dispositionHtml = (head) => {
  const k = dispositionKey(head);
  if (k === 'none') return '';
  const warn = k === 'could_not_read';
  return `<span data-start-disposition="${esc(k)}" ${helpAttr(warn ? 'The disposition could not be read' : `Disposition: ${k}`)}
  class="rounded-pill border border-rule-strong px-2 text-caps ${warn ? 'text-state-warn' : 'text-ink-muted'}">${esc(dispLabel(k))}</span>`;
};

const when = (iso) => ago(iso) || String(iso).slice(0, 10);
/** When it was last surveyed; never surveyed says "not surveyed". */
export const surveyedWords = (head) => (head.surveyed_at ? `surveyed ${when(head.surveyed_at)}` : 'not surveyed');
/** When its data was last imported; a kind that imports (open data) and has none says "not imported", and one whose
 *  last re-import could not be read says so (start_summary.IMPORT_UNREAD_WORDS), never "not imported". */
export const importedWords = (head) => (head.import_unread ? 'import time could not be read'
  : head.imported_at ? `imported ${when(head.imported_at)}` : 'not imported');
/** The two facts, never merged: open data says both, the other kinds (which are not imported) say when surveyed. */
export const datesWords = (head) => (head.kind === 'open_data' || head.imported_at
  ? [importedWords(head), surveyedWords(head)] : [surveyedWords(head)]);

/** When anything last ran on it; '' when that is what the survey date already says (W2c H3). */
export const lookedWords = (head) => (head.last_looked_at && head.surveyed_at && when(head.last_looked_at) === when(head.surveyed_at)
  ? '' : START_WORDS.lookedAt(head.last_looked_at));

/** What a card is, from the list: drawn before its detail arrives. `order` "survey" also shows when it was surveyed.
 *  The name is the clearest thing on the card: a step above a question title, in the theme's accent ink (AA on the
 *  card's paper in every look: 8.1, 6.6 and 6.0 to 1), never a status colour, and it wraps rather than overflowing. */
export function cardHeadHtml(head, { order = '' } = {}) {
  return `<div class="flex flex-wrap items-baseline gap-s2">
      <span data-start-name class="min-w-0 break-words font-heading text-card-title font-bold text-accent-ink">${esc(head.name)}</span>
    </div>
    <div data-start-what class="mt-[2px] flex flex-wrap items-baseline gap-x-s2 text-provenance text-ink-muted">${kindBadgeHtml(head.kind)}${dispositionHtml(head)}
      <span data-start-dates>${datesWords(head).map((w) => `<span data-start-date>${esc(w)}</span>`).join(' · ')}</span>
      <span data-start-looked>${esc(lookedWords(head))}</span>${hasOwner(head) ? `<span data-start-owner>${esc(START_WORDS.owner(head.owner_words || head.owner))}</span>` : ''}</div>`;
}

/** The detail part of a card. `ui` = { line, error } from a press this page started. */
/** T71-8b: a refusal or failure on a card is one plain line (what did not happen), its next action, and the server's
 *  own words behind "Why?". The action is a button: take it out of the investigation (asked first), or open it. */
export function problemHtml(p) {
  const a = p.action || null;
  const act = !a ? '' : a.kind === 'take_out'
    ? `<button type="button" data-start-take-out ${helpAttr(LINE_HELP.takeOut)} class="cursor-pointer bg-transparent p-0 text-caveat text-accent-ink underline">${esc(a.words)}</button>`
    : a.kind === 'accept_source'
    ? `<button type="button" data-start-accept-source ${helpAttr(LINE_HELP.acceptSource)} class="cursor-pointer bg-transparent p-0 text-caveat text-accent-ink underline">${esc(a.words)}</button>`
    : a.link ? `<button type="button" data-start-link="${linkAttr(a.link)}" data-start-problem-open ${helpAttr(LINE_HELP.need)} class="cursor-pointer bg-transparent p-0 text-caveat text-accent-ink underline">${esc(a.words)}</button>` : '';
  return `<div data-start-last-failed ${helpAttr(LINE_HELP.lastFailed)} class="mt-s1 text-provenance text-state-warn">${esc(p.line)}</div>
    ${act ? `<div data-start-problem-action class="mt-[2px]">${act}</div>` : ''}
    ${p.why ? `<details data-start-why-more class="mt-[2px] text-provenance text-ink-muted"><summary class="cursor-pointer">${esc(START_WORDS.why)}</summary><div data-start-why-text class="mt-[2px]">${esc(p.why)}</div></details>` : ''}`;
}

/** A publish waiting for someone else (`publish_waits`): one plain line each, and Withdraw for the person it ran as. */
export function waitsHtml(waits) {
  return (waits || []).map((w) => `<div data-start-wait="${esc(w.id)}" ${helpAttr(LINE_HELP.wait)} class="mt-s1 text-provenance text-ink-muted">${esc(w.words)}${w.withdraw
    ? ` <button type="button" data-start-withdraw="${esc(w.id)}" class="cursor-pointer bg-transparent p-0 text-caveat text-accent-ink underline">${esc(START_WORDS.withdraw)}</button>` : ''}</div>`).join('');
}

/** What the newest check since the last survey or import said. A change is not said twice: the stale line says it. "Could
 *  not tell" is said in the warning tone, never as unchanged. */
export function checkHtml(c) {
  if (!c || c.result === 'changed') return '';
  const unsure = c.result !== 'unchanged_at_level';
  return `<div data-start-check="${esc(c.result)}" ${helpAttr(LINE_HELP.check)} class="mt-[2px] text-provenance ${unsure ? 'text-state-warn' : 'text-ink-muted'}">${
    esc(c.checked_at ? CHECK_WORDS.answer(ago(c.checked_at) || String(c.checked_at).slice(0, 10), c.words) : c.words)}</div>`;
}

export function cardBodyHtml(card, ui = {}, { layout = 'cards' } = {}) {
  const nums = (card.numbers || []).slice(0, 3);
  const never = nums.length && nums.every((n) => n.state === 'not_surveyed');
  const numbers = never
    ? `<div data-start-not-surveyed class="text-answer text-ink-muted">${esc(card.button && card.button.refused ? START_WORDS.notSurveyedYet : START_WORDS.notSurveyed(listWords(nums.map((n) => n.label)), !!(card.button && card.button.run)))}</div>`
    : nums.map(numberHtml).join('');
  const line = statusLine(card);
  const reasons = cardReasons(card);
  // W2c H5: the reason on the row is not said again in the fold.
  const needs = (card.needs_you || []).slice(0, 3).filter((n) => card.in_flight || !(reasons[0] && reasons[0].words === n.words));
  const flight = card.in_flight ? `<div data-start-inflight ${helpAttr(LINE_HELP.inFlight)} class="mt-s1 text-provenance text-ink">${esc(START_WORDS.inFlight(card.in_flight_words || '', card.in_flight_since || ''))}</div>` : '';
  const why = card.button && card.button.why && !card.button.enabled && (!never || card.button.refused)
    ? `<div data-start-why class="mt-[2px] text-provenance text-ink-muted">${esc(card.button.why)}</div>` : '';
  const failed = !!(card.last_run_failed && !card.in_flight);
  const problem = failed ? card.last_run_problem || null : null;
  // K-5: a failure is its reason line and one press; "Why?" and "Open where it ran" are in the fold. A refusal whose next
  // action is to take it out of the investigation, or to accept a new source, makes that action the one press.
  const act = problem && problem.action ? problem.action : null;
  const actPrimary = act && (act.kind === 'take_out' || act.kind === 'accept_source');
  const problemFold = !problem ? ''
    : `${act && !actPrimary && act.link && !(card.button && card.button.from_problem) ? `<div data-start-problem-action class="mt-[2px]"><button type="button" data-start-link="${linkAttr(act.link)}" data-start-problem-open ${helpAttr(LINE_HELP.need)} class="cursor-pointer bg-transparent p-0 text-caveat text-accent-ink underline">${esc(act.words)}</button></div>` : ''}
    ${problem.why ? `<details data-start-why-more class="mt-[2px] text-provenance text-ink-muted"><summary class="cursor-pointer">${esc(START_WORDS.why)}</summary><div data-start-why-text class="mt-[2px]">${esc(problem.why)}</div></details>` : ''}`;
  const status = line && !never ? `<div data-start-status ${helpAttr(LINE_HELP.status)} class="mt-s1 text-provenance text-ink-muted">${esc(line)}</div>` : '';
  const st = card.stale || {};
  // H-4: the survey's age is said once: when the reason line says it is stale, the fold does not say it again.
  const stale = (st.stale && !(reasons[0] && reasons[0].kind === 'stale') ? `<div data-start-stale ${helpAttr(LINE_HELP.stale)} class="mt-[2px] text-provenance text-state-warn">${esc(`Stale: ${st.why}`)}</div>` : '')
    + (st.source_words ? `<div data-start-source class="mt-[2px] text-provenance text-ink-muted">${esc(st.source_words)}</div>` : '');
  const needsList = needs.length ? `<ul data-start-needs class="mt-s2">${needs.map(needHtml).join('')}</ul>` : '';
  const said = (ui.line && ui.line !== ui.error && !card.in_flight ? `<div data-start-line class="mt-s1 text-provenance text-ink-muted">${esc(ui.line)}</div>` : '')
    + (ui.error ? `<div data-start-error class="mt-s1 text-provenance text-state-warn">${esc(ui.error)}</div>` : '')
    + (ui.link ? `<div class="mt-[2px]"><button type="button" data-start-link="${linkAttr(ui.link)}" data-start-step-link ${helpAttr(LINE_HELP.need)} class="cursor-pointer bg-transparent p-0 text-caveat text-accent-ink underline">${esc(START_WORDS.openSurveyStep)}</button></div>` : '');
  const nothing = !reasons.length && !card.in_flight && !ui.error && !(card.button && card.button.state === 'up_to_date')
    ? `<div data-start-no-needs class="mt-s1 text-caveat text-ink-muted">${esc(START_WORDS.noNeeds)}</div>` : '';
  const primary = actPrimary
    ? (act.kind === 'take_out'
      ? `<button type="button" data-start-take-out ${helpAttr(LINE_HELP.takeOut)} class="max-w-full cursor-pointer whitespace-normal break-words text-left rounded-sm border border-accent bg-transparent px-2 py-[2px] text-caveat text-accent-ink">${esc(act.words)}</button>`
      : `<button type="button" data-start-accept-source ${helpAttr(LINE_HELP.acceptSource)} class="max-w-full cursor-pointer whitespace-normal break-words text-left rounded-sm border border-accent bg-transparent px-2 py-[2px] text-caveat text-accent-ink">${esc(act.words)}</button>`)
    : buttonHtml(card.button);
  // K-3: a press that runs other steps first has what they cost beside it (the server's `reads`: "Detail every file reads
  // names, sizes and times: about 12 minutes, as its last run here"), not only in the confirm it opens. One closed line:
  // in full it made such a row three times as tall as its neighbours.
  const b0 = card.button || {};
  const cost = !actPrimary && b0.prerequisites && b0.reads && b0.enabled && !b0.busy && !b0.in_flight
    ? `<details data-start-press-cost class="mt-[2px] text-provenance text-ink-muted"><summary class="cursor-pointer">${esc(START_WORDS.pressReads)}</summary><div data-start-press-reads>${esc(b0.reads)}</div></details>` : '';
  // W2c H6: the two other presses sit under it as small links, not in the fold.
  const small = (attr, help, words) => `<button type="button" ${attr} ${helpAttr(help)} class="cursor-pointer bg-transparent p-0 text-left text-provenance text-accent-ink underline">${esc(words)}</button>`;
  const links = (/data-start-instead/.test(primary) ? '' : small('data-start-open', LINE_HELP.open, START_WORDS.open))
    + (card.can_check && !card.in_flight ? small('data-start-check-changes', CHECK_WORDS.oneHelp, CHECK_WORDS.one) : '');
  const press = `<div data-start-press class="${layout === 'list' ? '' : 'mt-s2 '}min-w-0">${primary}${cost}</div>
    ${links ? `<div data-start-press-links class="mt-[2px] flex flex-wrap items-baseline gap-x-s2">${links}</div>` : ''}`;
  // Everything else, behind "more": the numbers, the survey line, every other reason as a link, the checks, the waits, and
  // the card's own button when a refusal's action took its place.
  const fold = `<details data-start-more class="${layout === 'list' ? '' : 'mt-s1 '}min-w-0 text-provenance">
      <summary class="cursor-pointer text-caveat text-ink-muted">${esc(reasons.length > 1 ? START_WORDS.moreReasons(reasons.length - 1) : START_WORDS.moreFold)}</summary>
      <div data-start-numbers class="mt-s1">${numbers}</div>
      ${status}${stale}${needsList}${problemFold}${waitsHtml(card.publish_waits)}${checkHtml(card.change_check)}${why}
      ${actPrimary ? `<div data-start-more-actions class="mt-s2">${buttonHtml(card.button)}</div>` : ''}
    </details>`;
  const top = `${movedLineHtml(card.moved)}${reasonHtml(reasons, card.button)}${nothing}${flight}${said}`;
  if (layout === 'list') {
    // One row: what needs you, then the one press; the fold spans the row under them. At a narrow width they wrap.
    return `<div class="min-w-0" style="${ROW_PART.why}">${top}</div>
      <div class="min-w-0" style="${ROW_PART.press}">${press}</div>
      <div class="min-w-0" style="${ROW_PART.fold}">${fold}</div>`;
  }
  return `${top}${press}${fold}`;
}

/** The layout of a list row: what it is, why it is listed, its press; they share the whole width and wrap when it is narrow.
 *  "more" is under them. */
const ROW_LAYOUT = 'display: flex; flex-wrap: wrap; gap: 0.25rem 1rem; align-items: flex-start;';
const ROW_PART = { head: 'flex: 2.4 1 17rem;', why: 'flex: 2 1 12rem;', press: 'flex: 2.8 1 13rem;', fold: 'flex: 1 0 100%;' };

/** A card before (or without) its detail: the head, "Reading…" or the read's failure, and the way to the workbench. */
export function cardShellHtml(head, { error = '', layout = 'cards', order = '' } = {}) {
  const list = layout === 'list';
  const body = error
    ? `<div data-start-error class="mt-s2 text-provenance text-state-warn">${esc(START_WORDS.readFailed(error))}</div>
       <div class="mt-s2"><button type="button" data-start-open ${helpAttr(LINE_HELP.open)} class="cursor-pointer bg-transparent p-0 text-caveat text-accent-ink underline">${esc(START_WORDS.open)}</button></div>`
    : `<div class="mt-s2 text-provenance text-ink-muted">${esc(START_WORDS.reading)}</div>`;
  return `<article data-start-card="${esc(head.kind)}/${esc(head.slug)}" data-start-kind-id="${esc(head.kind)}" data-start-slug="${esc(head.slug)}"
      data-start-layout="${list ? 'list' : 'cards'}"
      class="min-w-0 rounded-sm border border-rule-strong bg-paper ${list ? 'p-s2' : 'p-s3'}"${list ? ` style="${ROW_LAYOUT}"` : ''}>
    ${list ? `<div class="min-w-0" style="${ROW_PART.head}">${cardHeadHtml(head, { order })}${familyHtml(head)}</div>` : cardHeadHtml(head, { order }) + familyHtml(head)}
    <div data-start-body${list ? ' style="display: contents;"' : ''}>${body}</div>
  </article>`;
}

/** P1: where a resource sits among its parts. A child says "Part of <parent>"; a parent says "Sub-resources: N", which
 *  opens the list of them (in the everything view a child under a listed parent is not a card of its own, so many
 *  parts never fill the first view). Each name opens that resource. */
export function familyHtml(head) {
  const link = (r) => `<button type="button" data-start-open-related="${esc(r.slug)}" ${helpAttr(`Open ${r.name}`)}
      class="cursor-pointer bg-transparent p-0 text-caveat text-accent-ink underline">${esc(r.name)}</button>`;
  const part = head.parent ? `<div data-start-part-of class="mt-[2px] text-provenance text-ink-muted">${esc(START_WORDS.partOf)} ${link(head.parent)}</div>` : '';
  const kids = head.children || [];
  const subs = kids.length ? `<details data-start-parts class="mt-[2px] text-provenance">
      <summary class="cursor-pointer text-ink">${esc(START_WORDS.subResources)}: <span class="tnum">${kids.length.toLocaleString('en-US')}</span></summary>
      <ul class="ml-s3">${kids.map((k) => `<li data-start-part="${esc(k.slug)}">${link(k)}</li>`).join('')}</ul></details>` : '';
  return part + subs;
}

/** The "Add a resource" control: one entry per kind, each opening that kind's existing register flow. */
export function addMenuHtml() {
  const kinds = ['repo', 'db', 'filesystem', 'open_data'];
  return `<details data-start-add class="relative">
    <summary class="cursor-pointer rounded-sm border border-accent bg-transparent px-2 py-[2px] text-caveat text-accent-ink">${esc(START_WORDS.add)}</summary>
    <div class="absolute z-50 mt-s1 flex flex-col gap-s1 rounded-sm border border-rule-strong bg-paper p-s2 shadow-lg">
      ${kinds.map((k) => `<button type="button" data-start-add-kind="${k}" ${helpAttr(kindTitle(k))}
        class="cursor-pointer whitespace-nowrap bg-transparent p-0 text-left text-caveat text-accent-ink">${esc(START_WORDS.addKind(k))}</button>`).join('')}
    </div></details>`;
}

const pressed = (on) => `aria-pressed="${on ? 'true' : 'false'}"`;
/** A tab's or chip's count: "12" when nothing else narrows it, "1 of 12" when the other filters leave fewer. */
export function countWords(n, of) {
  const x = Number(n || 0); const m = of == null ? x : Number(of || 0);
  return x < m ? `${x.toLocaleString('en-US')} of ${m.toLocaleString('en-US')}` : m.toLocaleString('en-US');
}
const countHtml = (n, of) => `<span class="tnum">${countWords(n, of)}</span>`;

/** The kind tabs: All, then each kind in its colour, each with its count. */
export function kindTabsHtml(f, counts, of = { kind: {} }) {
  const tab = (id, label) => {
    const on = f.kind === id;
    const colour = id === 'all' ? '' : kindColour(id, { fill: on });
    return `<button type="button" data-start-kind-tab="${id}" ${pressed(on)} ${helpAttr(id === 'all' ? 'Every kind of resource' : `Only ${kindNoun(id, 2)}`)}
      class="${on ? 'cursor-pointer rounded-sm border px-2 py-[2px] text-caveat font-semibold' : 'cursor-pointer rounded-sm border bg-transparent px-2 py-[2px] text-caveat'}"${
      colour || (on ? ' style="border-color: currentColor;"' : '')}>${esc(label)} ${countHtml(counts.kind[id], of.kind[id])}</button>`;
  };
  return `<div data-start-kind-tabs role="group" aria-label="Kind of resource" class="flex flex-wrap items-center gap-s1">
    ${tab('all', 'All kinds')}${KIND_ORDER.map((k) => tab(k, kindTitle(k))).join('')}</div>`;
}

/** A state chip's count (H-8): how many it would show, then how many more the other filters hide, in words, never a
 *  bare "43 of 44" that leaves the 44th unexplained. */
export function stateCountHtml(n, of) {
  const x = Number(n || 0); const k = Math.max(0, Number(of ?? x) - x);
  return `<span class="tnum">${x.toLocaleString('en-US')}</span>${k ? ` <span data-start-hidden-count class="text-ink-muted">· ${esc(START_WORDS.hiddenByFilters(k))}</span>` : ''}`;
}

/** The state chips: one at a time; the one row of the bar (H-8). */
export function statesHtml(f, counts, of = { state: {} }) {
  const states = ['all', ...STATES].map((s) => {
    const k = Math.max(0, Number(of.state[s] ?? counts.state[s] ?? 0) - Number(counts.state[s] || 0));
    return `<button type="button" data-start-state="${s}" ${pressed(f.state === s)}
      ${helpAttr(k ? `${STATE_HELP[s]} ${START_WORDS.hiddenHelp(k)}` : STATE_HELP[s])} class="${f.state === s ? 'cursor-pointer rounded-pill border border-accent bg-accent-tint px-2 py-[2px] text-caps text-accent-ink' : 'cursor-pointer rounded-pill border border-rule-strong bg-transparent px-2 py-[2px] text-caps text-ink-muted'}">${esc(STATE_LABELS[s])} ${stateCountHtml(counts.state[s], of.state[s])}</button>`;
  }).join('');
  return `<div data-start-states role="group" aria-label="State" class="flex flex-wrap items-center gap-s1">${states}</div>`;
}

/** The disposition chips (any number; abandoned and ignored off by default), folded with the kind tabs (H-8). */
export function dispsHtml(f, counts, of = { disp: {} }) {
  const set = dispSet(f);
  // "could not read" is offered only when some disposition could not be read; "no disposition" always.
  const keys = DISPOSITION_KEYS.filter((d) => d !== 'could_not_read' || (of.disp[d] || counts.disp[d]));
  const disps = keys.map((d) => `<button type="button" data-start-disp="${esc(d)}" ${pressed(set.has(d))}
      ${helpAttr(set.has(d) ? `Showing ${dispLabel(d)}: press to hide` : `Hidden: press to show ${dispLabel(d)}`)} class="${set.has(d) ? 'cursor-pointer rounded-pill border border-accent bg-accent-tint px-2 py-[2px] text-caps text-accent-ink' : 'cursor-pointer rounded-pill border border-rule-strong bg-transparent px-2 py-[2px] text-caps text-ink-muted'}">${esc(dispLabel(d))} ${countHtml(counts.disp[d], of.disp[d])}</button>`).join('');
  return `<div data-start-disps role="group" aria-label="Disposition" ${helpAttr(DISPOSITION_HELP)} class="flex flex-wrap items-center gap-s1">
      <span class="text-caps uppercase tracking-caps text-ink-muted">Disposition</span>${disps}</div>`;
}

/** The state chips and the disposition chips together (kept for callers that draw both). */
export function chipsHtml(f, counts, of = { state: {}, disp: {} }) {
  return statesHtml(f, counts, of) + dispsHtml(f, counts, of);
}

/** What the folded kind and disposition filters are set to, for the fold's own line: "" when both are the default. */
export function moreFiltersWords(f) {
  const parts = [];
  if (f.kind !== 'all') parts.push(kindNoun(f.kind, 2));
  if (f.disp != null) parts.push(f.disp.length ? `disposition ${DISPOSITION_KEYS.filter((d) => f.disp.includes(d)).map(dispLabel).join(', ')}` : 'no disposition chosen');
  return parts.join(' · ');
}

/** The controls drawn once (typing in the search box must not lose its place): search, order, layout. */
export function controlsHtml(f) {
  return `<div data-start-controls class="flex flex-wrap items-center gap-s2">
    <input type="search" data-start-search value="${esc(f.q)}" aria-label="Search resources by name, kind or owner"
      placeholder="Search by name, kind or owner" ${helpAttr('Filters as you type')} style="flex: 1 1 34ch; min-width: 34ch; max-width: 48rem;"
      class="rounded-sm border border-rule-strong bg-transparent px-2 py-[2px] text-caveat text-ink placeholder:text-ink-muted">
    <label class="flex items-center gap-s1 text-caveat text-ink-muted">Order
      <select data-start-order ${helpAttr('How the cards are ordered')} class="rounded-sm border border-rule-strong bg-transparent px-2 py-[2px] text-caveat text-ink">
        ${Object.entries(ORDERS).map(([id, label]) => `<option value="${id}" ${f.order === id ? 'selected' : ''}>${esc(label)}</option>`).join('')}
      </select></label>
    <div role="group" aria-label="Layout" class="flex items-center gap-s1">
      <button type="button" data-start-layout-choice="cards" ${pressed(f.layout === 'cards')} ${helpAttr('One card per resource')} class="${f.layout === 'cards' ? 'cursor-pointer rounded-pill border border-accent bg-accent-tint px-2 py-[2px] text-caps text-accent-ink' : 'cursor-pointer rounded-pill border border-rule-strong bg-transparent px-2 py-[2px] text-caps text-ink-muted'}">Cards</button>
      <button type="button" data-start-layout-choice="list" ${pressed(f.layout === 'list')} ${helpAttr('One row per resource')} class="${f.layout === 'list' ? 'cursor-pointer rounded-pill border border-accent bg-accent-tint px-2 py-[2px] text-caps text-accent-ink' : 'cursor-pointer rounded-pill border border-rule-strong bg-transparent px-2 py-[2px] text-caps text-ink-muted'}">List</button>
    </div></div>`;
}

/** The cards of a section or group, in the chosen layout. */
function cardsHtml(items, f) {
  const grid = f.layout === 'list' ? 'display: flex; flex-direction: column; gap: 0.5rem;' : 'grid-template-columns: repeat(auto-fill, minmax(18rem, 1fr));';
  return `<div data-start-cards class="mt-s2 grid gap-s3" style="${grid}">
      ${items.map((it) => cardShellHtml(it.head, { layout: f.layout, order: f.order })).join('')}</div>`;
}

/** The rows a "Needs you" group draws: its first few, or all of them once asked for. */
const shownIn = (g, expanded) => (expanded.has(`needs:${g.id}`) ? g.items : g.items.slice(0, GROUP_LIMIT));

/** One section: its heading, its cards (the first SECTION_LIMIT unless shown in full), and "Show all N". */
export function sectionHtml(id, title, items, f, { expanded = false } = {}) {
  if (!items.length) return '';
  const shown = expanded ? items : items.slice(0, SECTION_LIMIT);
  return `<section data-start-section="${id}" class="mt-s3">
    <h2 class="text-caps uppercase tracking-caps text-ink-muted">${esc(title)} ${countHtml(items.length)}</h2>
    ${cardsHtml(shown, f)}
    ${items.length > shown.length ? `<button type="button" data-start-show-all="${id}" class="mt-s2 cursor-pointer bg-transparent p-0 text-caveat text-accent-ink underline">Show all ${countHtml(items.length)}</button>` : ''}
  </section>`;
}

/** The sections for an arrangement: "Needs you" first, then the rest in the chosen order. */
export function sectionsHtml(a, f, expanded = new Set(), { groups = null, closed = new Set(), running = false, unlisted = false } = {}) {
  const restTitle = a.noNeeds ? 'Your resources' : f.state === 'all' || f.state === 'needs' ? 'Everything else' : STATE_LABELS[f.state];
  const noNeeds = !a.noNeeds ? '' : unlisted || a.noNeeds === 'unknown' ? START_WORDS.needsNotKnown
    : a.noNeeds === 'all' ? START_WORDS.nothingNeeds : START_WORDS.nothingNeedsHere;
  const body = (noNeeds ? `<p data-start-nothing-needs class="mt-s3 text-answer text-ink">${esc(noNeeds)}</p>` : '')
    + sectionHtml('added', START_WORDS.justAdded, a.added || [], f)
    + (groups && a.needs.length ? `<section data-start-section="needs" class="mt-s3">
        <h2 class="text-caps uppercase tracking-caps text-ink-muted">${esc(STATE_LABELS.needs)} ${countHtml(a.needs.length)}</h2>
        ${groups.map((g) => { const shown = shownIn(g, expanded); return groupHtml(g, cardsHtml(shown, f), { open: !closed.has(g.id), shown: shown.length, running }); }).join('')}
      </section>` : sectionHtml('needs', STATE_LABELS.needs, a.needs, f, { expanded: expanded.has('needs') }))
    + sectionHtml('rest', restTitle, a.rest, f, { expanded: expanded.has('rest') });
  if (body) return body;
  // Nothing matches, but there are resources: offer the way back to all of them, never a dead end (W3 re-walk).
  const all = a.total && !a.reading
    ? ` <button type="button" data-start-empty-all class="cursor-pointer bg-transparent p-0 text-accent-ink underline">${esc(START_WORDS.showAllStates)}</button>` : '';
  return `<p data-start-empty class="mt-s3 text-answer text-ink-muted">${esc(a.total ? (a.reading ? START_WORDS.reading : START_WORDS.noMatch) : unlisted ? START_WORDS.noneListed : START_WORDS.none)}${all}</p>`;
}

/** The page frame: heading, what is showing, Add a resource, any kinds that could not be listed, the bar, then the
 *  sections (filled by mountStart). */
export function startPageHtml(list, f = DEFAULT_FILTERS) {
  const unread = (list && list.unread_words) || [];
  return `<section data-start-page class="min-w-0">
    <div class="flex flex-wrap items-baseline gap-s3">
      <h1 class="font-heading text-subtab font-semibold text-ink">${esc(START_WORDS.title)}</h1>
      <span data-start-scope class="text-caveat text-ink-muted">${esc(list && list.investigation && list.scope_words ? START_WORDS.scope(list.scope_words) : '')}</span>
      ${addMenuHtml()}
    </div>
    <div data-start-showing class="mt-s1 text-caveat text-ink" aria-live="polite"></div>
    <div data-start-owner-note class="text-provenance text-ink-muted"></div>
    ${unread.map((w) => `<div data-start-unread class="mt-s1 text-provenance text-state-warn">${esc(w)}</div>`).join('')}
    <div data-start-bar class="mt-s2 flex flex-col gap-s2">
      ${controlsHtml(f)}
      <div data-start-chips-host class="flex flex-col gap-s1"></div>
      <details data-start-more-filters class="text-caveat"${f.kind !== 'all' || f.disp != null ? ' open' : ''}>
        <summary class="cursor-pointer text-ink-muted">${esc(START_WORDS.moreFilters)} <span data-start-more-filters-said class="text-ink"></span></summary>
        <div class="mt-s1 flex flex-col gap-s1"><div data-start-tabs-host></div><div data-start-disps-host></div></div>
      </details>
    </div>
    <div data-start-group-host></div>
    <div data-start-sections></div></section>`;
}

const cardKey = (kind, slug) => `${kind}/${slug}`;

/** A file system's quick overview: the Scouting stage survey, ONE queued server run (T71-1) as the workbench's press. */
const fileSystemIo = (slug, onLine) => ({ start: () => runFilesystemStageSurvey(slug, 'scouting'), onLine });

/** A database's multi-step press: ONE queued server run (T71-1, database_chain) whose steps run in turn in the worker,
 *  each on the workbench's per-card route's own row. `name` 'scouting' (the quick overview) or 'match'. */
const databaseIo = (slug, name, onLine) => ({ start: () => runDatabaseChain(slug, name), onLine });

/** "Match data classes" on a surveyed card that was never matched: the workbench's own match press (start_summary
 *  MATCH_STEPS). A database's is ONE queued server run. A file system's is its one queued press (it needs the person's
 *  Egeria session: queued where this server can hold it, else it runs in the request), followed to its end. */
const MATCH_RUN_KINDS = { filesystem_match: 'filesystem', database_match: 'db' };
async function matchClasses(kind, slug, steps, onLine, { prerequisites = false, reads = '', words = '', confirmed = false } = {}) {
  const p = { stage: 'analysis', label: 'Data class match', steps: steps || [] };
  if (!p.steps.length) throw new Error('there is no data-class match to run');
  if (kind === 'db') return runStageSurvey(p, databaseIo(slug, 'match', onLine));
  if (prerequisites) {
    // T71-8a: Match's input is missing: the missing step runs first, in the same queued run, said before it starts.
    const ok = confirmed || await inPageConfirm({ title: STAGE_SURVEY_WORDS.prereqTitle(words || 'both steps'),
      message: STAGE_SURVEY_WORDS.prereqAsk(reads, words), confirmLabel: STAGE_SURVEY_WORDS.prereqYes });
    if (!ok) return { cancelled: true, failed: [] };
    return runStageSurvey(p, { start: () => runFilesystemWithPrerequisites(slug, 'match-classes'), onLine });
  }
  const out = await queueFilesystemPress(slug, 'match-classes');
  if (!(out && out.status === 'started' && out.activity_id)) { onLine(STAGE_SURVEY_WORDS.done(1, 0)); return { failed: [] }; }
  const { entry, unclaimed } = await followPress(out.activity_id, { onTick: (e) => onLine(pressLineOf(e)) });
  const f = unclaimed ? QUEUE_WORDS.unclaimed : (activityFailure(entry) ? failureText(activityFailure(entry)) : '');
  const failed = f ? [STAGE_SURVEY_WORDS.stepFailed(p.steps[0].label || 'Match data classes', f)] : [];
  onLine(STAGE_SURVEY_WORDS.done(1, failed));
  return { failed };
}

/** The combined press's first half where the server cannot keep the person's session for a queued run (elsewhere the run
 *  does this itself, filesystem_chain): attach the root folder (attach-root, which also runs the reach probe). Returns ''
 *  when the overview may follow, else the words the card shows in its place: the root folder was not confirmed, or
 *  nobody can read the path, or the probe could not run. Never retried here. */
export async function attachThenMayOverview(slug, onLine) {
  onLine(START_WORDS.attaching);
  const r = await attachFilesystemRoot(slug);
  if (!r || r.state !== 'attached') return START_WORDS.attachNotConfirmed((r && r.why) || '');
  onLine(START_WORDS.attached);
  if (r.reach_error) return START_WORDS.reachNotRun(r.reach_error);
  const reach = r.reach || null;
  if (reach && reach.decided && !reach.surveyor) return START_WORDS.reachRefused(reach.sentence || reach.state);
  return '';
}

async function fileSystemOverview(slug, onLine, { attachFirst = false, confirmed = false } = {}) {
  const view = await getFolderSurvey(slug);
  const p = stagePlanOf(view && view.stage_surveys, 'scouting');
  if (!p) throw new Error('this file system has no Scouting survey to run');
  if (asksFirst(p) && !confirmed) {
    const ok = await inPageConfirm({ title: STAGE_SURVEY_WORDS.askTitle(p.label),
      message: askMessage(p, (view.stage_surveys || {}).threshold_minutes), confirmLabel: STAGE_SURVEY_WORDS.askYes });
    if (!ok) return { cancelled: true, failed: [] };
  }
  if (attachFirst) {
    const link = { type: 'filesystem', resource: slug, stage: 'scouting' };
    onLine(START_WORDS.attaching);
    const run = await runFilesystemStageSurvey(slug, 'scouting', '', { attachFirst: true });
    if (run && run.activity_id) {
      const out = await runStageSurvey(p, { start: async () => run, onLine });
      return out.stopped ? { ...out, link } : out;
    }
    const stop = await attachThenMayOverview(slug, onLine);
    if (stop) return { failed: [stop], stopped: true, link };
  }
  return runStageSurvey(p, fileSystemIo(slug, onLine));
}

/** A database's quick overview: its Scouting analyses (`steps`, start_summary.DATABASE_SCOUTING_STEPS) as ONE queued
 *  server run, each step in turn on the per-card route's own row, followed to its end. A failed step never stops the rest. */
function databaseOverview(slug, steps, onLine) {
  const p = { stage: 'scouting', label: 'Scouting', steps: steps || [] };
  if (!p.steps.length) throw new Error('this database has no Scouting steps to run');
  return runStageSurvey(p, databaseIo(slug, 'scouting', onLine));
}

/** Run a card's button: the quick overview, "Survey again" (the same press) or "Re-import". Repositories queue their
 *  Scouting Scan and open data its re-read, and return at once (the card follows the activity row on its own timer);
 *  file systems and databases queue ONE server run of their Scouting steps and follow it to its end. `confirmed`: the
 *  group window already said what it takes, so it is not asked again. */
export async function runOverview(kind, slug, onLine = () => {}, run = '', steps = [], { attachFirst = false, button = {}, confirmed = false } = {}) {
  if (MATCH_RUN_KINDS[run] === kind) {
    return matchClasses(kind, slug, steps, onLine, { prerequisites: !!button.prerequisites, reads: button.reads || '', words: button.words || '', confirmed });
  }
  if (kind === 'open_data' || run === 'open_data_reimport') {
    // Re-import: the existing one-dataset re-read from its portal, queued; the card follows its activity row.
    const out = await reimportOpenData(slug);
    onLine(START_WORDS.started);
    return { failed: [], activity_id: out && out.activity_id };
  }
  if (kind === 'repo' && run === READ_CODE_AGAIN) {
    // The quick overview reads no code, so it could not clear the change. What this reads and its cost are said first.
    const ok = confirmed || await inPageConfirm({ title: START_WORDS.readCodeTitle, message: button.reads || '', confirmLabel: START_WORDS.readCodeYes });
    if (!ok) return { cancelled: true, failed: [] };
    const out = await queueRepoReadCodeAgain(slug);
    onLine(START_WORDS.started);
    return { failed: [], activity_id: out && out.activity_id };
  }
  if (kind === 'repo') {
    const out = await queueRepoScoutingScan(slug);
    onLine(START_WORDS.started);
    return { failed: [], activity_id: out && out.activity_id };
  }
  if (kind === 'filesystem') return fileSystemOverview(slug, onLine, { attachFirst: attachFirst && run === 'filesystem_scouting_survey', confirmed });
  if (kind === 'db') return databaseOverview(slug, steps, onLine);
  throw new Error(`no quick overview for a ${kindNoun(kind)} yet`);
}

/** Mount Start into `host`. `deps` = { investigation, filters, onFilters(f), onOpen(link), onAdd(kind), flightMs, listMs,
 *  concurrency }. `filters` is where the page opens (filtersFromSearch of the URL; DEFAULT_FILTERS without it);
 *  `onFilters` is told every change, so app.js keeps the URL in step. Returns { ready, refreshCard, refreshFlights,
 *  refreshList, stop, filters, setFilters }: `ready` settles once every card's first read has come back. Timers stop
 *  by themselves once `host` no longer holds this page. */
export function mountStart(host, deps = {}) {
  const { investigation = '', onOpen = () => {}, onAdd = () => {}, onFilters = () => {}, flightMs = 10000, listMs = 30000, watchMs = 10000,
    concurrency = 4 } = deps;
  let f = { ...DEFAULT_FILTERS, ...(deps.filters || {}) };
  const heads = new Map();      // key -> list row
  const details = new Map();    // key -> card detail
  const ui = new Map();         // key -> { line, error, busy }
  const expanded = new Set();   // sections and groups shown in full
  const closed = storedClosed();   // the Needs you groups the person folded
  let group = null;             // the group being run (start-groups.js runHtml), or what the last one did
  const timers = [];
  let page = null;
  let drawnSig = '';
  let pending = null;
  let spot = '';                // the card just registered from Start: shown once at the top, whatever the filters
  const alive = () => !!page && page.isConnected && host.contains(page);
  const stop = () => { while (timers.length) clearInterval(timers.pop()); watch?.stop(); };
  const cardEl = (key) => page && [...page.querySelectorAll('[data-start-card]')].find((el) => el.dataset.startCard === key);
  const items = () => [...heads.entries()].map(([key, head]) => ({ key, head, state: cardState(details.get(key), ui.get(key)),
    facts: cardFacts(details.get(key)) }));

  const paint = (key) => {
    const el = cardEl(key);
    const card = details.get(key);
    if (!el) return;
    const head = heads.get(key);
    if (card && card.error) {
      el.outerHTML = cardShellHtml(head, { error: card.error, layout: f.layout, order: f.order });
      bindCard(key);
      return;
    }
    if (!card) return;
    // The card's own read of the activity log is newer than the list's, when it has one.
    if (card.last_activity_at) {
      const looked = el.querySelector('[data-start-looked]');
      if (looked) looked.textContent = lookedWords({ surveyed_at: 'surveyed_at' in card ? card.surveyed_at : head.surveyed_at, last_looked_at: card.last_activity_at });
    }
    // S8e: the head's dates come from the same read as the body, so "not surveyed" never sits over a surveyed body.
    if ('surveyed_at' in card) {
      const dates = el.querySelector('[data-start-dates]');
      if (dates) dates.innerHTML = datesWords({ ...head, surveyed_at: card.surveyed_at }).map((w) => `<span data-start-date>${esc(w)}</span>`).join(' · ');
    }
    // H-4: a stale reason says the survey's or import's age; the head does not say it again.
    const dates = el.querySelector('[data-start-dates]');
    if (dates) dates.hidden = !!((cardReasons(card)[0] || {}).kind === 'stale' && /\b(surveyed|imported) \d+ days ago/.test(card.stale.why || ''));
    const u = ui.get(key) || {};
    // S8e: a fold on the card (every one is drawn closed) that a person opened stays open when the card is read again.
    const body = el.querySelector('[data-start-body]');
    const opened = new Set([...body.querySelectorAll('details[open]')].map(detailsKey).filter(Boolean));
    body.innerHTML = cardBodyHtml(u.busy ? { ...card, in_flight: true, in_flight_words: card.in_flight_words || u.line || '',
      button: { ...card.button, enabled: false, busy: true } } : card, u, { layout: f.layout });
    body.querySelectorAll('details').forEach((d) => { if (opened.has(detailsKey(d))) d.open = true; });
    bindCard(key);
  };

  /** Draw the counts, the tabs, the chips and the "showing" line; redraw the sections only when what they hold (or
   *  how) has changed, so a card's read arriving does not move the page under the reader. */
  const render = ({ force = false } = {}) => {
    if (!alive()) return;
    const all = items();
    const a = withJustAdded(arrange(all, f), all, spot);
    page.querySelector('[data-start-showing]').textContent = headerWords(a, f);
    page.querySelector('[data-start-tabs-host]').innerHTML = kindTabsHtml(f, a.counts, a.of);
    page.querySelector('[data-start-chips-host]').innerHTML = statesHtml(f, a.counts, a.of);
    page.querySelector('[data-start-disps-host]').innerHTML = dispsHtml(f, a.counts, a.of);
    page.querySelector('[data-start-more-filters-said]').textContent = moreFiltersWords(f);
    const noOwner = all.filter((it) => !hasOwner(it.head)).length;
    page.querySelector('[data-start-owner-note]').textContent = !noOwner ? ''
      : noOwner === all.length ? START_WORDS.noOwnerAll : START_WORDS.noOwnerSome(noOwner);
    bindBar();
    const groups = groupItems(a.needs, (key) => details.get(key));
    const shownKeys = (xs, id) => (expanded.has(id) ? xs : xs.slice(0, SECTION_LIMIT)).map((it) => it.key);
    const sig = JSON.stringify([spot, f.layout, f.order, f.state, groups.map((g) => [g.id, g.words, g.items.length, shownIn(g, expanded).map((it) => it.key)]), !!group && !group.over, shownKeys(a.rest, 'rest'),
      a.needs.length, a.rest.length, a.noNeeds, a.total ? a.reading > 0 : null]);
    if (!force && sig === drawnSig) return;
    drawnSig = sig;
    const sections = page.querySelector('[data-start-sections]');
    sections.innerHTML = sectionsHtml(a, f, expanded, { groups, closed, running: !!group && !group.over,
      unlisted: !!page.querySelector('[data-start-unread]') });
    sections.querySelectorAll('[data-start-group]').forEach((d) => d.addEventListener('toggle', () => {
      if (!d.isConnected) return;
      if (d.open) closed.delete(d.dataset.startGroup); else closed.add(d.dataset.startGroup);
      storeClosed(closed);
    }));
    sections.querySelectorAll('[data-start-group-press]').forEach((b) => b.addEventListener('click', () => pressGroup(b.dataset.startGroupPress)));
    sections.querySelector('[data-start-empty-all]')?.addEventListener('click', () => setFilters({ state: 'all', kind: 'all', q: '' }));
    sections.querySelectorAll('[data-start-show-all]').forEach((b) => b.addEventListener('click', () => {
      expanded.add(b.dataset.startShowAll);
      render();
    }));
    const added = page.querySelector('[data-start-section="added"]');
    if (added) {
      added.setAttribute('data-start-just-added', '');
      added.querySelector('h2')?.setAttribute('title', START_WORDS.justAddedHelp);
    }
    for (const it of [...(a.added || []), ...a.needs, ...a.rest]) {
      if (details.has(it.key)) paint(it.key); else bindCard(it.key);
    }
  };
  /** Many reads arrive together: one render for them, a moment later. */
  const scheduleRender = () => {
    if (pending) return;
    pending = setTimeout(() => { pending = null; render(); }, 30);
  };

  const setFilters = (next) => {
    spot = '';                  // shown once: a filter change puts it in its usual place
    if (next.layout) storeLayout(next.layout);
    f = { ...f, ...next };
    onFilters({ ...f });
    render();
  };

  const readCard = async (key) => {
    const head = heads.get(key);
    if (!head) return;
    try { details.set(key, await getStartCard(head.kind, head.slug)); } catch (e) { details.set(key, { error: (e && e.message) || String(e) }); }
    // A queued press's "started" line stays until the card says the run is no longer in flight; then the card's own
    // result (or its "last run failed" line) speaks.
    const u = ui.get(key);
    const d = details.get(key);
    if (u && !u.busy && u.line === START_WORDS.started && d && !d.error && !d.in_flight) u.line = '';
    if (alive()) { paint(key); scheduleRender(); }
  };

  /** Start a card's own press and follow it. Resolves how it ended, for a group: { failed: words or '', refused, waiting }
   *  (`waiting`: no worker has picked it up). */
  const press = async (key, run = '', { confirmed = false } = {}) => {
    const head = heads.get(key);
    let refused = false;
    const u = { line: STAGE_SURVEY_WORDS.running, error: '', busy: true };
    ui.set(key, u);
    paint(key);
    try {
      const b = (details.get(key) || {}).button || {};
      const out = await runOverview(head.kind, head.slug, (words) => { u.line = words; if (alive()) paint(key); }, run, b.steps || [],
        { attachFirst: !!b.attach_first, button: b, confirmed });
      if (confirmed && out && out.activity_id) {
        // One at a time: a queued run is followed to its end here, not left to the card's timer.
        const { entry, unclaimed } = await followPress(out.activity_id, { onTick: (e) => { u.line = pressLineOf(e); if (alive()) paint(key); } });
        const f = unclaimed ? QUEUE_WORDS.unclaimed : (activityFailure(entry) ? failureText(activityFailure(entry)) : '');
        if (f) u.error = f;
        u.line = '';
      }
      if (out && out.failed && out.failed.length) u.error = out.failed.join(' · ');
      if (out && out.stopped) { u.link = out.link || null; u.line = ''; }
    } catch (e) {
      refused = !!e && (e.status === 403 || e.status === 409);
      u.error = START_WORDS.runFailed((e && e.message) || String(e));
    }
    u.busy = false;
    await readCard(key);
    return { failed: u.error, refused, waiting: u.error.includes(QUEUE_WORDS.unclaimed) };
  };

  const drawGroup = () => {
    if (!alive()) return;
    const at = page.querySelector('[data-start-group-host]');
    at.innerHTML = runHtml(group);
    at.querySelector('[data-start-group-stop]')?.addEventListener('click', () => { group.stop = true; drawGroup(); });
    at.querySelector('[data-start-group-close]')?.addEventListener('click', () => { group = null; drawGroup(); });
    scheduleRender();
  };

  // W2c H4: one press for a whole group. Listed with what each takes, started only once confirmed, one at a time.
  const pressGroup = async (id) => {
    if ((group && !group.over) || !GROUP_PRESSES[id]) return;
    const g = groupItems(arrange(items(), f).needs, (key) => details.get(key)).find((x) => x.id === id);
    if (!g) return;
    const name = (key) => (heads.get(key) || {}).name || key;
    const chosen = await chooseResources({ words: g.words, items: g.items.map((it) => ({ key: it.key, name: it.head.name })),
      read: (key) => { const h = heads.get(key); return getStartPress(h.kind, h.slug); } });
    if (!chosen || !alive() || (group && !group.over)) return;
    group = { words: g.words, total: chosen.length, results: [], name: '', stop: false, over: false };
    await runGroup(group, chosen, id, { alive, name, draw: drawGroup,
      card: async (key) => { await readCard(key); return details.get(key); }, press: (key, run) => press(key, run, { confirmed: true }) });
  };

  // Check for changes: asks the source, surveys nothing. The card is read again after, so its line, its stale state and
  // its button are the server's. A refusal ("already checking") is said on the card.
  const checkChanges = async (key) => {
    const head = heads.get(key);
    const u = { line: CHECK_WORDS.checking, error: '', busy: true };
    ui.set(key, u);
    paint(key);
    try {
      await startChangeCheck(head.kind, head.slug);
    } catch (e) {
      u.error = CHECK_WORDS.failed((e && e.message) || String(e));
    }
    u.line = '';
    u.busy = false;
    await readCard(key);
  };

  // T71-8b: the refusal's next action. Asked first; the card is read again after, so its button and line follow.
  const takeOut = async (key) => {
    const a = (((details.get(key) || {}).last_run_problem) || {}).action || {};
    if (a.kind !== 'take_out') return;
    const ok = await inPageConfirm({ title: a.words, message: a.confirm || '', confirmLabel: a.words });
    if (!ok) return;
    const u = { line: '', error: '', busy: true };
    ui.set(key, u);
    paint(key);
    try {
      await removeInvestigationMember(a.investigation, a.entity_type, a.entity_slug);
      u.line = START_WORDS.takenOut;
    } catch (e) {
      u.error = START_WORDS.runFailed((e && e.message) || String(e));
    }
    u.busy = false;
    await readCard(key);
  };

  // A publish waiting for its owner: withdrawn by the person it ran as, asked first; the card is read again after.
  const withdraw = async (key, waitId) => {
    const head = heads.get(key);
    const ok = await inPageConfirm({ title: START_WORDS.withdrawTitle, message: START_WORDS.withdrawAsk,
      confirmLabel: START_WORDS.withdraw });
    if (!ok || !head) return;
    const u = { line: '', error: '', busy: true };
    ui.set(key, u);
    paint(key);
    try {
      await withdrawPublishWait(head.kind, head.slug, waitId);
      u.line = START_WORDS.withdrawn;
    } catch (e) {
      u.error = START_WORDS.withdrawFailed((e && e.message) || String(e));
    }
    u.busy = false;
    await readCard(key);
  };

  // mount_source: the path now comes from another server or disk. Accepting it is asked first; the card is read again.
  const acceptSource = async (key) => {
    const a = (((details.get(key) || {}).last_run_problem) || {}).action || {};
    if (a.kind !== 'accept_source') return;
    const ok = await inPageConfirm({ title: a.words, message: a.confirm || '', confirmLabel: a.words });
    if (!ok) return;
    const u = { line: '', error: '', busy: true };
    ui.set(key, u);
    paint(key);
    try {
      const out = await acceptMountSource(a.entity_slug);
      u.line = START_WORDS.sourceAccepted((out && out.source) || '');
    } catch (e) {
      u.error = START_WORDS.acceptFailed((e && e.message) || String(e));
    }
    u.busy = false;
    await readCard(key);
  };

  function bindCard(key) {
    const el = cardEl(key);
    if (!el || el.dataset.bound === '1') return;
    el.dataset.bound = '1';
    const head = heads.get(key);
    // One listener on the card: the body is redrawn as reads arrive, and its buttons with it.
    el.addEventListener('click', (ev) => {
      const t = ev.target && ev.target.closest ? ev.target.closest('button') : null;
      if (!t || !el.contains(t)) return;
      if (t.hasAttribute('data-start-open')) { onOpen({ type: head.kind, resource: head.slug }); return; }
      if (t.hasAttribute('data-moved-open')) { onOpen({ type: 'repo', resource: t.dataset.movedOpen }); return; }
      if (t.hasAttribute('data-moved-add')) { onAdd('repo', { address: t.dataset.movedAdd }); return; }
      if (t.hasAttribute('data-start-open-related')) { onOpen({ type: head.kind, resource: t.dataset.startOpenRelated }); return; }
      if (t.hasAttribute('data-start-run')) { if (!t.disabled) press(key, t.dataset.startRun); return; }
      if (t.hasAttribute('data-start-check-changes')) { checkChanges(key); return; }
      if (t.hasAttribute('data-start-take-out')) { takeOut(key); return; }
      if (t.hasAttribute('data-start-withdraw')) { withdraw(key, t.dataset.startWithdraw); return; }
      if (t.hasAttribute('data-start-accept-source')) { acceptSource(key); return; }
      if (t.hasAttribute('data-start-link')) {
        let link = null;
        try { link = JSON.parse(t.dataset.startLink); } catch { link = null; }
        if (link) onOpen(link);
      }
    });
  }

  const bindBar = () => {
    page.querySelectorAll('[data-start-kind-tab]').forEach((b) => b.addEventListener('click', () => setFilters({ kind: b.dataset.startKindTab })));
    page.querySelectorAll('[data-start-state]').forEach((b) => b.addEventListener('click', () => setFilters({ state: b.dataset.startState })));
    page.querySelectorAll('[data-start-disp]').forEach((b) => b.addEventListener('click', () => {
      const set = new Set(f.disp ?? defaultDispositions());
      if (set.has(b.dataset.startDisp)) set.delete(b.dataset.startDisp); else set.add(b.dataset.startDisp);
      const want = DISPOSITION_KEYS.filter((d) => set.has(d));
      setFilters({ disp: sameSet(new Set(want), new Set(defaultDispositions())) ? null : want });
    }));
  };

  const readAll = async (keys) => {
    const queue = [...keys];
    const worker = async () => { while (queue.length && alive()) await readCard(queue.shift()); };
    await Promise.all(Array.from({ length: Math.max(1, concurrency) }, worker));
  };

  const bindPage = () => {
    page.querySelectorAll('[data-start-add-kind]').forEach((b) => b.addEventListener('click', () => {
      b.closest('details')?.removeAttribute('open');
      onAdd(b.dataset.startAddKind);
    }));
    const search = page.querySelector('[data-start-search]');
    search?.addEventListener('input', () => setFilters({ q: search.value }));
    const order = page.querySelector('[data-start-order]');
    order?.addEventListener('change', () => setFilters({ order: order.value }));
    page.querySelectorAll('[data-start-layout-choice]').forEach((b) => b.addEventListener('click', () => {
      page.querySelectorAll('[data-start-layout-choice]').forEach((x) => x.setAttribute('aria-pressed', x === b ? 'true' : 'false'));
      setFilters({ layout: b.dataset.startLayoutChoice });
    }));
  };

  const drawList = (list) => {
    heads.clear();
    for (const c of (list.cards || [])) heads.set(cardKey(c.kind, c.slug), c);
    host.innerHTML = startPageHtml(list, f);
    page = host.querySelector('[data-start-page]');
    drawnSig = '';
    bindPage();
    drawGroup();
    render({ force: true });
  };

  /** Read the list again: new resources get a card (and a read), gone ones leave. Cards already read keep their detail. */
  const refreshList = async () => {
    let list;
    try { list = await getStartCards(investigation); } catch { return; }   // the page keeps what it shows
    if (!alive()) return;
    const before = new Set(heads.keys());
    const after = (list.cards || []).map((c) => cardKey(c.kind, c.slug));
    // The same resources: leave the page as it is (an open menu, the scroll, the search box), so the timer is never felt.
    if (after.length === before.size && after.every((k) => before.has(k))) return;
    const scroll = host.scrollTop;
    drawList(list);
    host.scrollTop = scroll;
    const fresh = [...heads.keys()].filter((k) => !before.has(k));
    await readAll(fresh);
  };

  /** Read again every card with a run in flight (and not one this page is running itself: that one reads at its end). */
  const refreshFlights = async () => {
    const keys = [...details.entries()].filter(([k, d]) => d && d.in_flight && !(ui.get(k) || {}).busy).map(([k]) => k);
    await readAll(keys);
  };

  const ready = (async () => {
    host.innerHTML = `<div data-start-page class="text-answer text-ink-muted">${esc(START_WORDS.reading)}</div>`;
    page = host.querySelector('[data-start-page]');
    let list;
    try { list = await getStartCards(investigation); } catch (e) {
      host.innerHTML = `<section data-start-page><div data-start-list-error class="text-answer text-state-warn">${esc(START_WORDS.listFailed((e && e.message) || String(e)))}</div>
        <div class="mt-s2">${addMenuHtml()}</div></section>`;
      page = host.querySelector('[data-start-page]');
      page.querySelectorAll('[data-start-add-kind]').forEach((b) => b.addEventListener('click', () => onAdd(b.dataset.startAddKind)));
      return;
    }
    if (!alive()) return;
    drawList(list);
    await readAll([...heads.keys()]);
    if (pending) { clearTimeout(pending); pending = null; }
    render();
  })();

  if (flightMs) timers.push(setInterval(() => { if (alive()) refreshFlights(); else stop(); }, flightMs));
  // W2c R1: a run that ends on any card's resource, wherever it was started, reads that card again.
  const watch = watchMs ? watchRuns({ scope: () => 'start', read: () => listActivity(30), liveMs: watchMs, idleMs: watchMs, holdMs: 0,
    alive: () => !page || alive(),
    onEnded: (rows) => readAll([...new Set(rows.map((r) => cardKey(r.entity_type === 'database' ? 'db' : r.entity_type, r.entity_slug)))]
      .filter((k) => heads.has(k) && !(ui.get(k) || {}).busy)) }) : null;
  if (listMs) timers.push(setInterval(() => { if (alive()) refreshList(); else stop(); }, listMs));

  /** Keep this page instead of mounting a new one (Start's read-back review: the perspective row and the sidebar chips
   *  remounted Start, so every card was read again). True when it is still on screen in `el` for the same
   *  investigation; the filters from the URL are taken as they are, without writing the URL again. */
  const reuse = (el, { investigation: inv = '', filters = {} } = {}) => {
    if (!alive() || !el.contains(page) || inv !== investigation) return false;
    f = { ...DEFAULT_FILTERS, ...filters };
    render();
    return true;
  };

  /** A resource was just registered from Start: read the list again (it gets a card and a read), show its card at the
   *  top whatever the filters, and bring it into view. Resolves whether the card was found. */
  const spotlight = async (kind, slug) => {
    await ready;
    if (!alive()) return false;
    spot = cardKey(kind, slug);
    await refreshList();
    if (!heads.has(spot)) { spot = ''; return false; }
    if (!details.has(spot)) await readCard(spot);
    render({ force: true });
    const el = cardEl(spot);
    if (!el) return false;
    el.setAttribute('data-start-spot', '');
    el.scrollIntoView?.({ behavior: 'smooth', block: 'center' });
    return true;
  };

  return { ready, refreshCard: readCard, refreshFlights, refreshList, stop, key: cardKey, filters: () => ({ ...f }), setFilters,
    reuse, spotlight };
}
