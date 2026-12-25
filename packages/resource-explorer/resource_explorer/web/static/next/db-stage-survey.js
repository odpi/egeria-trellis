/** A database's or a repository's "Survey & Results" tab: which survey is the stage's own, and which results sit under which of its steps.
 *
 * The steps, and what each one refreshes, come from the survey definition through the server (`steps[].analyses`): no list
 * of steps is kept here. A row is an analysis, because one step can feed several; an analysis two steps feed is listed under
 * the first. An analysis of the stage that the survey does not run has its row too: nothing By analysis showed is lost.
 * A repository's results are boards, and a board draws on several steps: each stays whole, with a line that says which of the
 * survey's steps feed it (`boardsWithSteps`).
 * Pure: strings and lists in, strings and lists out. */
import { esc } from '/static/next/app.js';

/** The one survey each stage opens with; the stage's other surveys are in the fold below. */
export const STAGE_MAIN_SURVEY = {
  scouting: { ref: 'GovActionProcess::DatabaseScoutingSurvey', name: 'Database Scouting Scan' },
  discovery: { ref: 'GovActionProcess::DatabaseDiscoverySurvey', name: 'Database Discovery' },
  assessment: { ref: 'GovActionProcess::DatabaseAssessmentSurvey', name: 'Database Assessment Survey' },
  analysis: { ref: 'GovActionProcess::DatabaseAnalysisSurvey', name: 'Database Analysis Survey' },
};

export const REPO_STAGE_MAIN_SURVEY = {
  scouting: { ref: 'GovActionProcess::RepoCoarseScout', name: 'Repo Scouting Scan' },
  discovery: { ref: 'GovActionProcess::RepoDiscoverySurvey', name: 'Repo Discovery Survey' },
  assessment: { ref: 'GovActionProcess::RepoAssessmentSurvey', name: 'Assessment Survey' },
  analysis: { ref: 'GovActionProcess::RepoAnalysisSurvey', name: 'Analysis Survey' },
};
const mainOf = (stage, kind) => (kind === 'repo' ? REPO_STAGE_MAIN_SURVEY : STAGE_MAIN_SURVEY)[stage] || {};

export const mainSurvey = (candidates, stage, kind = 'db') =>
  (candidates || []).find((c) => c.qualified_name === mainOf(stage, kind).ref) || null;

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
  || String(s.display_name || s.qualified_name || '').split(' — ').pop().replace(/^Repo (?=\S)/, '');

export const OTHER_WORDS = {
  single: 'Steps with one result each',
  outside: 'Not part of this survey',
  outsideHelp: 'Each runs on its own.',
  behind: "Not in Egeria's copy of this survey yet",
  behindHelp: "The survey doesn't run these until an administrator updates the surveys in Egeria. Each runs on its own.",
};

/** The survey's steps that a run will do: the ones Egeria's copy of the survey has. A server that does not say has them all. */
export const stepsInEgeria = (survey) => ((survey && survey.steps) || []).filter((s) => s.in_egeria !== false);
const stepsBehind = (survey) => ((survey && survey.steps) || []).filter((s) => s.in_egeria === false);

/** "Egeria's copy of this survey is older …", naming the steps it lacks. '' when it has them all. */
export function behindHtml(survey) {
  const names = stepsBehind(survey).map((s) => String(s.display_name || s.qualified_name || '').split(' \u2014 ').pop());
  if (!names.length) return '';
  return `<div data-def-behind class="mt-[2px] text-caveat text-state-warn">Egeria's copy of this survey is older than this version of
    Resource Explorer, so a run leaves out: ${esc(names.join(', '))}. An administrator can update it with
    <span class="font-mono">resource-explorer repair update-surveys</span>.</div>`;
}

/** What to know before running a survey that others' results come from. */
const SURVEY_COST = { 'Database Quality Survey': ' It reads whole tables, so it can take a while.' };

/** [{title, also, help, boards}] for the stage's boards, in the survey's own step order. Every board is in exactly one.
 *  `elsewhere(id)`: the names of the other surveys that run an analysis this one does not. */
export function groupBySteps(survey, boards, elsewhere = () => []) {
  const byId = new Map(boards.map((b) => [b.id, b]));
  const placed = new Set();
  const groups = [];
  const single = [];
  for (const s of stepsInEgeria(survey)) {
    const fed = [...((s.analyses || {}).own || []), ...((s.analyses || {}).also || [])];
    const also = fed.filter((a) => !byId.has(a.analysis_id)).map((a) => a.name || a.analysis_id);
    const ids = new Set(fed.map((a) => a.analysis_id).filter((id) => byId.has(id) && !placed.has(id)));
    ids.forEach((id) => placed.add(id));
    const mine = boards.filter((b) => ids.has(b.id));
    if (mine.length === 1 && !also.length) single.push(mine[0]);
    else if (mine.length || also.length) groups.push({ title: stepWords(s), also, boards: mine });
  }
  if (single.length) groups.push({ title: OTHER_WORDS.single, also: [], boards: single });
  const late = new Set(stepsBehind(survey).flatMap((s) => [...((s.analyses || {}).own || []), ...((s.analyses || {}).also || [])])
    .map((a) => a.analysis_id).filter((id) => byId.has(id) && !placed.has(id)));
  if (late.size) {
    groups.push({ title: OTHER_WORDS.behind, help: OTHER_WORDS.behindHelp, also: [], boards: boards.filter((b) => late.has(b.id)) });
    late.forEach((id) => placed.add(id));
  }
  if (placed.size) {
    const others = new Map();
    for (const b of boards) {
      const names = placed.has(b.id) ? '' : elsewhere(b.id).join(' and the ');
      if (names) others.set(names, [...(others.get(names) || []), b]);
    }
    for (const [names, mine] of others) {
      groups.push({ title: `Run by the ${names}`, help: `Not part of this survey.${SURVEY_COST[names] || ''}`, also: [], boards: mine });
      mine.forEach((b) => placed.add(b.id));
    }
  }
  const rest = boards.filter((b) => !placed.has(b.id));
  if (rest.length) {
    groups.push(placed.size ? { title: OTHER_WORDS.outside, help: OTHER_WORDS.outsideHelp, also: [], boards: rest }
      : { title: '', also: [], boards: rest });
  }
  return groups;
}

/** A repository's boards in their own order, each with `from`: the survey's steps that feed it, each by the name of the analysis
 *  it runs (the name used everywhere else on the page), and the analyses on it that the survey does not run. Then what the survey runs that is on no board here: `also` (results of other stages, or with no board)
 *  and `quiet` (steps with no result of their own: only when they were last tried, because a step that failed is on record too).
 *  A survey whose definition could not be read (`error`) says nothing about any board. `nameOf(analysis_id)` gives a name. */
export function boardsWithSteps(offered, boards, nameOf = (id) => id) {
  const survey = offered && !offered.error ? offered : null;
  const steps = stepsInEgeria(survey);
  const fedBy = (s) => [...((s.analyses || {}).own || []), ...((s.analyses || {}).also || [])];
  const here = new Set(boards.flatMap((b) => b.analysis_ids || []));
  const run = new Set(steps.flatMap((s) => fedBy(s).map((a) => a.analysis_id)));
  const also = new Map(steps.flatMap(fedBy).filter((a) => !here.has(a.analysis_id)).map((a) => [a.analysis_id, a.name || a.analysis_id]));
  return [{
    title: '', also: [...also.values()],
    quiet: steps.filter((s) => !fedBy(s).length).map((s) => ({ name: stepWords(s), at: s.last_ran_at || '' })),
    boards: boards.map((b) => ({ ...b, from: survey ? {
      steps: [...new Set(steps.flatMap(fedBy).filter((a) => (b.analysis_ids || []).includes(a.analysis_id)).map((a) => a.name || a.analysis_id))],
      outside: (b.analysis_ids || []).filter((id) => !run.has(id)).map(nameOf),
    } : null })),
  }];
}

const fromHtml = (f) => (f ? `<div class="mb-s2 max-w-[80ch] text-provenance text-ink-muted" data-board-from>${
  [f.steps.length ? `From this survey: ${esc(f.steps.join(', '))}` : '',
    f.outside.length ? `${f.steps.length ? 'not' : 'Not'} from this survey: ${esc(f.outside.join(', '))}` : ''].filter(Boolean).join(' · ')}</div>` : '');
const quietHtml = (quiet, when) => (quiet.length ? `<div class="mt-s2 max-w-[80ch] text-provenance text-ink-muted" data-quiet-steps>The survey also runs steps
  with no result of their own: ${quiet.map((q) => `${esc(q.name)} (${q.at ? `last tried ${esc(when(q.at))}` : 'no run recorded'})`).join(', ')}</div>` : '');

/** One group: its heading, what else the step refreshes, and its rows (`rowHtml` draws one board). */
export function stepGroupHtml(g, rowHtml, when = (at) => at) {
  return `<section class="mt-s4" data-survey-step-group>
    ${g.title ? `<h3 class="m-0 text-caveat font-normal text-ink">${esc(g.title)}</h3>` : ''}
    ${g.help ? `<div class="text-provenance text-ink-muted">${esc(g.help)}</div>` : ''}
    ${g.also.length && !g.quiet ? `<div class="max-w-[80ch] text-provenance text-ink-muted" data-step-also>Also refreshes, for other stages: ${esc(g.also.join(', '))}</div>` : ''}
    <div class="mt-s1">${g.boards.map((b) => rowHtml(b) + fromHtml(b.from)).join('')}</div>
    ${g.quiet ? `${g.also.length ? `<div class="mt-s2 max-w-[80ch] text-provenance text-ink-muted" data-step-also>The survey also refreshes, with no
      results shown here: ${esc(g.also.join(', '))}</div>` : ''}${quietHtml(g.quiet, when)}` : ''}
  </section>`;
}

/** The stage's own survey is not offered: not in this Egeria, or Egeria could not say (`unchecked`: the names it could not
 *  look up). Which one is said, with what can still be done. */
export function noMainSurveyHtml(stage, unchecked = [], kind = 'db') {
  const name = mainOf(stage, kind).name || 'This stage\'s survey';
  const survey = /survey$/i.test(name) ? name : `${name} survey`;
  const asked = !unchecked.includes(mainOf(stage, kind).ref);
  return `<div data-no-main-survey class="max-w-[70ch] rounded-sm border border-rule-strong p-s3 text-caveat text-ink">
    ${asked ? `The ${esc(survey)} isn't in this Egeria yet, so there is no Run button for the whole stage.`
    : `Couldn't check whether this Egeria has the ${esc(survey)}. Open this tab again in a minute to retry.`} Each analysis can be run on its own.
    The results already stored are shown here.</div>`;
}
