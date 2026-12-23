/* One Publish for a repository (T71-6 S3; owner decision 1 and the A sequence, 2026-12-12).
 *
 * A repository had three presses that write to Egeria: the report (Describe), the curate commit (Contents) and the
 * architecture publish (Structure). The owner ruled there is ONE press, on the Describe summary line, and that it runs
 * the three in strict order:
 *
 *   1. the report         POST .../publish-report        (publish.js, the band's own handler)
 *   2. the curate commit  POST .../curate/commit         (curate.js, the Contents press's own handler)
 *   3. the architecture   POST .../architecture/publish  (the same request the Structure press sends)
 *
 * Each step sends exactly the request its own press sent, so what is written does not change. The commit publishes
 * the report's snapshot again on the server: a known, accepted cost of the sequence (owner, 2026-12-12).
 *
 * T71-6 S3b: the order is held on the SERVER. The press sends ONE request (publishRepoAll) and the run queue runs the
 * three parts in turn (repo_publish_chain.py), so leaving the page stops nothing; this page only follows the run's own
 * activity row (followOnePublish), and a page you come back to picks it up (pickUpOnePublish). A part with nothing to
 * do, or one its own band says is blocked, is skipped and said. A part that fails stops the rest, and the line says
 * which did not run.
 *
 * Where this Resource Explorer cannot keep the person's Egeria session for a queued run (the report writes as them),
 * the server says `not_queued` and the page runs the three parts itself, as S3 did (runAfterReport below), and says
 * that leaving the page stops the parts not yet started.
 */
import { getArchitecturePublishPlan, postArchitecturePublish, pollActivity, publishRepoAll, listActivity } from '/static/re-api.js';
import { followPress } from '/static/next/fs-press-queue.js';
import { setTabSummary } from '/static/next/stages/curate-tabs.js';
import { ARCHITECTURE_CHANGED } from '/static/next/stages/architecture-publish.js';

/** The Contents band's commit, as a step: curate.js registers it on every draw, so it closes over the current plan
 *  and picks. `{ slug, run }`; run() resolves to an outcome and never throws. */
let commitStep = null;
let running = '';          // the slug a sequence is running for, '' when none

/** An outcome: `state` is done | skipped | failed; `word` is what the summary line says for the step. `request()` is
 *  the commit's part as the server run takes it: {confirm, resurvey_stale}, {skip: why}, or null when not read. */
export function registerCommitStep(slug, run, request = () => null) { commitStep = { slug, run, request }; }
/** The commit's part for the server run, as the Contents band reads it now (null when the band is not drawn). */
export function commitRequest(slug) {
  try { return commitStep && commitStep.slug === slug ? commitStep.request() : null; } catch { return null; }
}
export function sequenceRunning(slug) { return !!running && running === slug; }

/** Is this band on a tabbed Curate panel with a summary line? Only then is the one press in charge; without the
 *  line (an older layout, a test that mounts the band alone), each band keeps its own press. */
export function onePublishOn(el) {
  const panel = el && el.closest && el.closest('[data-curate-tab-panel]');
  return !!(panel && panel.ownerDocument.querySelector('[data-curate-tab-summary]'));
}

/** The architecture publish as a step: read the same plan the Structure band shows, publish when it lists anything,
 *  follow the run to its end and re-read. A mounted Structure band re-reads on ARCHITECTURE_CHANGED. */
export async function architectureStep(slug, doc = globalThis.document) {
  let plan;
  try { plan = await getArchitecturePublishPlan(slug); } catch (err) {
    return { state: 'failed', word: `architecture not read · ${err.message}` };
  }
  const n = (plan?.components?.to_write || []).length + (plan?.blueprints?.to_write || []).length;
  if (!n) return { state: 'skipped', word: 'architecture: nothing accepted waiting' };
  try {
    const out = await postArchitecturePublish(slug);
    if (out && out.activity_id) await pollActivity(out.activity_id);
  } catch (err) {
    doc?.dispatchEvent?.(new CustomEvent(ARCHITECTURE_CHANGED));
    return { state: 'failed', word: err.status === 409 ? 'architecture: a publish is already running'
      : err.status === 403 ? `architecture not permitted · ${err.message}` : `architecture not published · ${err.message}` };
  }
  doc?.dispatchEvent?.(new CustomEvent(ARCHITECTURE_CHANGED));
  // The word follows the re-read results, never the press.
  let after = null;
  try { after = await getArchitecturePublishPlan(slug); } catch { /* said below */ }
  if (!after) return { state: 'failed', word: 'architecture sent · its results not read' };
  const bad = (after?.last?.items || []).filter((r) => r.status === 'failed' || r.status === 'not_permitted');
  if (bad.length || after?.last?.missing) return { state: 'failed', word: `architecture: ${bad.length || 'some'} not written` };
  return { state: 'done', word: `architecture: ${n} written` };
}

const say = (words) => setTabSummary('curate_describe', 'sequence', words);
/** The one press shows disabled from the moment it is pressed until the last step has answered. */
export const holdPress = (on) => setTabSummary('curate_describe', 'busy', !!on);

/** Steps 2 and 3, after the report went. `report` is the report step's own outcome. Returns the final words. */
export async function runAfterReport(slug, report, { doc = globalThis.document, architecture = architectureStep } = {}) {
  if (report.state !== 'done') {
    const words = `${report.word} · contents and architecture not run`;
    say(words);
    holdPress(false);
    return words;
  }
  running = slug;
  holdPress(true);
  const said = [report.word];
  try {
    say(`${said.join(' · ')} · contents publishing…`);
    const c = commitStep && commitStep.slug === slug ? await commitStep.run()
      : { state: 'skipped', word: 'contents not read yet' };
    said.push(c.word);
    if (c.state === 'failed') {
      said.push('architecture not run');
      return finish(said);
    }
    say(`${said.join(' · ')} · architecture publishing…`);
    const a = await architecture(slug, doc);
    said.push(a.word);
    return finish(said);
  } finally {
    running = '';
    holdPress(false);
  }
}

function finish(said) {
  const words = said.join(' · ');
  say(words);
  return words;
}

/* ── T71-6 S3b: the one Publish on the server ─────────────────────────────────────────────────────────────────── */

export const PRESS_ID = 'repo-publish';
export const ONE_PUBLISH_DONE = 're:one-publish-done';
const detailOf = (entry) => {
  let d = entry && entry.detail;
  if (typeof d === 'string') { try { d = JSON.parse(d); } catch { d = null; } }
  return d && typeof d === 'object' ? d : {};
};
/** The words of the run's row after "Publish · by <person> · ": the parts' words as the summary line says them. */
export const runWords = (entry) => {
  const parts = String((entry && entry.summary) || '').split(' · ');
  if (parts[0] === 'Publish') parts.shift();
  if (parts[0] && parts[0].startsWith('by ')) parts.shift();
  return parts.join(' · ');
};

/** Start the one Publish on the server. Resolves the server's answer: {status: 'started'|'running', activity_id}, or
 *  {status: 'not_queued', words} (the caller then runs the parts in the page). Throws as the request does. */
export function startOnePublish(slug, { withoutProject = false } = {}) {
  return publishRepoAll(slug, { withoutProject, commit: commitRequest(slug) });
}
/** Whose run a row is, when it is not `me`; '' for this person's own (or a row that does not say). */
export const someoneElses = (entry, me) => { const by = String(detailOf(entry).by || ''); return by && by !== me ? by : ''; };
/** Another person's Publish, followed on this page: never said as this person's own. */
export const othersWords = (who, words) => `${who}'s Publish: ${words} · what you chose, and your own rating and notes, go only with your own Publish`;

/** Follow the run's own row to its end: the summary line says where it is, the press shows held. Resolves
 *  { entry, detail, words, failed }. `onEnd` runs once with the same. Nothing here runs a part. `whose` is the person
 *  whose run it is when it is not this person's: every line then says so. */
export async function followOnePublish(slug, activityId, { doc = globalThis.document, intervalMs = 1000, onEnd = () => {}, whose = '' } = {}) {
  running = slug;
  holdPress(true);
  let out;
  try {
    const { entry, unclaimed } = await followPress(activityId, {
      intervalMs,
      onTick: (e) => { const w = runWords(e); if (w && w !== 'queued') say(whose ? `${whose}'s Publish: ${w}` : w); else say(whose ? `${whose}'s Publish: publishing…` : 'publishing…'); },
    });
    const detail = detailOf(entry);
    const status = String((entry && entry.status) || '').toLowerCase();
    const words = unclaimed ? 'not started: no worker took it within 10 minutes (the run queue may be off on this host). Nothing was done; press again.'
      : status === 'interrupted' ? `did not finish · ${String(entry.summary || '')}`
      : detail.words || runWords(entry);
    out = { entry, detail, words, failed: unclaimed || status === 'interrupted' || !!detail.failed_part };
  } catch (err) {
    out = { entry: null, detail: {}, words: `not followed · ${err.message}`, failed: true };
  } finally {
    running = '';
    holdPress(false);
  }
  say(whose ? othersWords(whose, out.words) : out.words);
  doc?.dispatchEvent?.(new CustomEvent(ARCHITECTURE_CHANGED));
  doc?.dispatchEvent?.(new CustomEvent(ONE_PUBLISH_DONE, { detail: { slug } }));
  try { await onEnd(out); } catch { /* the line says what happened */ }
  return out;
}

/** A page you come back to: the one Publish still running for this repository, as its activity row, or null. */
export async function findRunningOnePublish(slug) {
  const rows = await listActivity(20, { entityType: 'repo', entitySlug: slug, status: 'running' });
  return (Array.isArray(rows) ? rows : []).find((r) => detailOf(r).press_id === PRESS_ID) || null;
}

