/** A database's "Survey & Results" tab: which survey is the stage's own, and which results sit under which of its steps.
 *
 * The steps, and what each one refreshes, come from the survey definition through the server (`steps[].analyses`): no list
 * of steps is kept here. A row is an analysis, because one step can feed several; an analysis two steps feed is listed under
 * the first. An analysis of the stage that the survey does not run has its row too: nothing By analysis showed is lost.
 * Pure: strings and lists in, strings and lists out. */
import { esc } from '/static/next/app.js';

/** The one survey each stage opens with; the stage's other surveys are in the fold below. */
export const STAGE_MAIN_SURVEY = {
  scouting: { ref: 'GovActionProcess::DatabaseScoutingSurvey', name: 'Database Scouting Scan' },
  discovery: { ref: 'GovActionProcess::DatabaseDiscoverySurvey', name: 'Database Discovery' },
  assessment: { ref: 'GovActionProcess::DatabaseAssessmentSurvey', name: 'Database Assessment Survey' },
  analysis: { ref: 'GovActionProcess::DatabaseAnalysisSurvey', name: 'Database Analysis Survey' },
};

export const mainSurvey = (candidates, stage) =>
  (candidates || []).find((c) => c.qualified_name === (STAGE_MAIN_SURVEY[stage] || {}).ref) || null;

/** What a step that feeds several analyses reads, in a few words. A step not named here goes by its own name. */
const STEP_WORDS = {
  postgres_schema_and_stats: 'Tables, columns and row counts',
  postgres_operations: 'The server: activity, backups, access and links to other systems',
  credential_capability: 'What the login can see',
  db_derived: 'Worked out from results already stored',
  postgres_column_profile: 'Column values',
  postgres_nested_columns: 'Columns that hold nested data',
};
const stepWords = (s) => STEP_WORDS[s.re_analysis_step]
  || String(s.display_name || s.qualified_name || '').split(' — ').pop();

export const OTHER_WORDS = {
  single: 'Steps with one result each',
  outside: 'Not part of this survey',
  outsideHelp: 'Each runs on its own, from the list of analyses below.',
};

/** [{title, also, help, boards}] for the stage's boards, in the survey's own step order. Every board is in exactly one. */
export function groupBySteps(survey, boards) {
  const byId = new Map(boards.map((b) => [b.id, b]));
  const placed = new Set();
  const groups = [];
  const single = [];
  for (const s of (survey && survey.steps) || []) {
    const fed = [...((s.analyses || {}).own || []), ...((s.analyses || {}).also || [])];
    const also = fed.filter((a) => !byId.has(a.analysis_id)).map((a) => a.name || a.analysis_id);
    const ids = new Set(fed.map((a) => a.analysis_id).filter((id) => byId.has(id) && !placed.has(id)));
    ids.forEach((id) => placed.add(id));
    const mine = boards.filter((b) => ids.has(b.id));
    if (mine.length === 1 && !also.length) single.push(mine[0]);
    else if (mine.length || also.length) groups.push({ title: stepWords(s), also, boards: mine });
  }
  if (single.length) groups.push({ title: OTHER_WORDS.single, also: [], boards: single });
  const rest = boards.filter((b) => !placed.has(b.id));
  if (rest.length) {
    groups.push(placed.size ? { title: OTHER_WORDS.outside, help: OTHER_WORDS.outsideHelp, also: [], boards: rest }
      : { title: '', also: [], boards: rest });
  }
  return groups;
}

/** One group: its heading, what else the step refreshes, and its rows (`rowHtml` draws one board). */
export function stepGroupHtml(g, rowHtml) {
  return `<section class="mt-s4" data-survey-step-group>
    ${g.title ? `<h3 class="m-0 text-caveat font-normal text-ink">${esc(g.title)}</h3>` : ''}
    ${g.help ? `<div class="text-provenance text-ink-muted">${esc(g.help)}</div>` : ''}
    ${g.also.length ? `<div class="max-w-[80ch] text-provenance text-ink-muted" data-step-also>Also refreshes, for other stages: ${esc(g.also.join(', '))}</div>` : ''}
    <div class="mt-s1">${g.boards.map(rowHtml).join('')}</div>
  </section>`;
}

/** The stage's own survey is not offered: not in this Egeria, or Egeria could not say (`unchecked`: the names it could not
 *  look up). Which one is said, with what can still be done. */
export function noMainSurveyHtml(stage, unchecked = []) {
  const name = (STAGE_MAIN_SURVEY[stage] || {}).name || 'This stage\'s survey';
  const asked = !unchecked.includes((STAGE_MAIN_SURVEY[stage] || {}).ref);
  return `<div data-no-main-survey class="max-w-[70ch] rounded-sm border border-rule-strong p-s3 text-caveat text-ink">
    ${asked ? `The ${esc(name)} survey isn't in this Egeria yet, so there is no Run button for the whole stage.`
    : `Couldn't check whether this Egeria has the ${esc(name)} survey. Open this tab again in a minute to retry.`} Each analysis can be run on its own,
    from the list below. The results already stored are shown here.</div>`;
}
