/* The stage-specific leading tabs: ids, entries and the dormant gate (Brief S0).
 *
 * Curate gets "Describe and publish" / "Contents" / "Structure"; Understanding gets "At a glance" / "Contents"
 * / "Over time". They are the Enrichment "Context" precedent generalised: SUB_TABS entries with `stages`, put at
 * the head of the strip.
 *
 * `STAGE_TABS_KINDS` lists, per stage, the resource kinds ('repo' | 'db' | 'filesystem') that show the tabs.
 * Curate shows them for repositories (S1), databases (S2) and file systems (S3); Understanding's slice (S4) lists its
 * own. A kind not listed keeps the pane it has always had. A tab entry may carry `kinds`: it then shows only for
 * those kinds (a file system has no Contents tab: it has nothing to choose from).
 * A test sets the gate with `setStageTabsKinds`.
 *
 * A LEAF module (no imports): app.js needs these at evaluation time, to build SUB_TABS, and must not wait on
 * curate-tabs.js, which imports app.js back. */

/** Per stage, the resource kinds that show the leading tabs. EMPTY = dormant for that stage. */
export const STAGE_TABS_KINDS = { curate: ['repo', 'db', 'filesystem'], understanding: ['repo', 'db'] };

/** Test hook: set the kinds that show a stage's tabs. */
export function setStageTabsKinds(stage, kinds) {
  if (!(stage in STAGE_TABS_KINDS)) throw new Error(`no stage tabs for ${stage}`);
  STAGE_TABS_KINDS[stage] = [...kinds];
}

/** The tab ids of each stage, first = the one the stage always opens on. Reserved ids; they appear in URLs
 *  as `?stage=curate&tab=curate_contents`. */
export const STAGE_TAB_IDS = {
  curate: ['curate_describe', 'curate_contents', 'curate_structure'],
  understanding: ['understanding_glance', 'understanding_contents', 'understanding_over_time'],
};

/** The SUB_TABS entries (app.js spreads these in after `context`). Static labels stay the bare names. */
export const STAGE_TAB_ENTRIES = [
  { id: 'curate_describe', label: 'Describe and publish', does: 'Describe this resource and publish its report', built: true, stages: ['curate'], stageTab: true },
  { id: 'curate_contents', label: 'Contents', does: 'Choose what is published to Egeria', built: true, stages: ['curate'], stageTab: true, kinds: ['repo', 'db'] },
  { id: 'curate_structure', label: 'Structure', does: 'What it is made of and how it relates', built: true, stages: ['curate'], stageTab: true },
  { id: 'understanding_glance', label: 'At a glance', does: 'What changed since the last run, and the headline numbers', built: true, stages: ['understanding'], stageTab: true },
  { id: 'understanding_contents', label: 'Contents', does: 'What is inside this resource', built: true, stages: ['understanding'], stageTab: true },
  { id: 'understanding_over_time', label: 'Over time', does: 'How this resource changes across runs', built: true, stages: ['understanding'], stageTab: true },
];

export const isStageTabId = (id) => STAGE_TAB_ENTRIES.some((t) => t.id === id);

/** The tab ids a stage offers for one kind: STAGE_TAB_IDS minus the tabs whose `kinds` leave that kind out. First =
 *  the one the stage opens on. For a kind that no entry excludes this is STAGE_TAB_IDS[stage] itself. */
export function stageTabIds(stage, kind) {
  return (STAGE_TAB_IDS[stage] || []).filter((id) => {
    const e = STAGE_TAB_ENTRIES.find((t) => t.id === id);
    return !e || !e.kinds || e.kinds.includes(kind);
  });
}

/** Does `stage` show its leading tabs for this resource kind? */
export function stageTabsOn(stage, kind) {
  return (STAGE_TABS_KINDS[stage] || []).includes(kind);
}

/** The tab a stage opens on. `fallback` is what the stage opens on without the gate. */
export function stageTabDefault(stage, kind) {
  return stageTabsOn(stage, kind) ? STAGE_TAB_IDS[stage][0] : null;
}

/** "Survey & Results" (W2c D5): the stages and kinds whose survey tab also holds each step's results, so there is no By
 *  analysis tab beside it. File systems first, then databases; a repository keeps both tabs. **Decision (project owner,
 *  2026-12-21; databases 2026-12-23).** Curate, Enrichment and Understanding have no stage survey of their own and keep what they have. */
export const JOINED_STAGES = ['scouting', 'discovery', 'assessment', 'analysis'];
export const JOINED_LABEL = 'Survey & Results';
export const surveyHoldsResults = (stage, kind) => ['filesystem', 'db'].includes(kind) && JOINED_STAGES.includes(stage);

/** The tab an id opens there: an old link to By analysis (or its older id) opens the tab that holds the results now. */
export const tabThatHolds = (id, stage, kind) => (surveyHoldsResults(stage, kind) && (id === 'by_analysis' || id === 'dashboard') ? 'survey' : id);

/** Which tab each Curate section lives on once the split lands. jumpToCurateSection switches to this tab
 *  before it opens, loads and scrolls to the section. */
export const TAB_OF_SECTION = {
  'curate-sec-what-it-is': 'curate_structure',
  'curate-sec-made-of': 'curate_structure',
  'curate-sec-blueprints': 'curate_structure',
  'curate-sec-relates': 'curate_structure',
  'curate-sec-what-holds': 'curate_contents',
  'curate-sec-writes': 'curate_contents',
  // T71-6 S1/S2: what the tab summary lines link to, and Describe's two folds
  'curate-fold-findable': 'curate_describe',
  'curate-fold-people': 'curate_describe',
  'curate-db-scope': 'curate_contents',
  'curate-fs-review': 'curate_structure',
  'curate-db-structure': 'curate_structure',
};

export const tabOfSection = (sectionId) => TAB_OF_SECTION[sectionId] || null;

