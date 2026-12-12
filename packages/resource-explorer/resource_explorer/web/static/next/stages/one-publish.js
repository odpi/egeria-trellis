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
 * The order is held here, in the page; the server is not changed. A step with nothing to do, or one its own band
 * says is blocked, is skipped and said. A step that fails stops the rest, and the line says which did not run.
 * Leaving the page mid-sequence stops it after the step that is running; that step's own record says how it ended,
 * and the next press runs the sequence again from the report.
 */
import { getArchitecturePublishPlan, postArchitecturePublish, pollActivity } from '/static/re-api.js';
import { setTabSummary } from '/static/next/stages/curate-tabs.js';
import { ARCHITECTURE_CHANGED } from '/static/next/stages/architecture-publish.js';

/** The Contents band's commit, as a step: curate.js registers it on every draw, so it closes over the current plan
 *  and picks. `{ slug, run }`; run() resolves to an outcome and never throws. */
let commitStep = null;
let running = '';          // the slug a sequence is running for, '' when none

/** An outcome: `state` is done | skipped | failed; `word` is what the summary line says for the step. */
export function registerCommitStep(slug, run) { commitStep = { slug, run }; }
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
