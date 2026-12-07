/**
 * A file system's survey for one stage (Scouting, Discovery, Assessment, Analysis): the summary first (what it runs and
 * what that costs before it starts), then the one press, then the steps on demand (rules C1-C3).
 *
 * The plan is the folder-survey read's `stage_surveys` (filesystem_stage_surveys.plan): per stage its steps, each with its
 * cost words and its estimate ("about N minutes on similar size", or its caps and "not measured yet"). The press runs the
 * steps as Derive runs its steps: one queued run per step, started in turn here, each entry saying "(<Stage> survey, step N
 * of M)". A failed step is said with its own reason and the rest still run. Above the measured threshold the press asks
 * once before it starts. The stage is a suggested order, not a gate: no survey is refused because another stage has not
 * run. Every single step stays pressable on its own on the card below.
 */
import { esc } from '/static/next/app.js';

export const STAGE_SURVEY_WORDS = {
  heading: (label) => `${label} survey`,
  press: (stage, label) => (stage === 'scouting' ? 'Get a quick overview' : `Run the ${label} survey`),
  running: 'Running…',
  help: (label) => `Runs the ${label} survey's steps in turn, each as its own run; each says what it reads before it starts. Any survey can run at any stage.`,
  before: (words) => `before it starts: ${words}`,
  steps: (n) => `${n} step${n === 1 ? '' : 's'}`,
  askTitle: (label) => `Run the ${label} survey?`,
  ask: (words, minutes) => `This survey's measured cost is ${words}, above the ${minutes}-minute mark set for file systems. It runs each step in turn.`,
  askYes: 'Run it',
  stopped: (n, m) => `stopped after step ${n} of ${m}: the rest did not start (the page was closed) · press to run the survey again`,
  done: (m, failed) => `${m} step${m === 1 ? '' : 's'} run${failed ? ` · ${failed} did not finish` : ''}`,
  stepFailed: (label, why) => `${label}: ${why}`,
  known: 'already known to the catalog',
  sensitive: 'personal or sensitive data',
  matchPress: 'Match data classes',
  matchHelp: 'Matches the profiled columns against the data classes Egeria holds (an Analysis step); it can run from here.',
};

const btn = (attrs, label, on, help) => `<button type="button" ${attrs} ${on ? '' : 'disabled'} title="${esc(help)}"
    class="shrink-0 cursor-pointer rounded-sm border ${on ? 'border-accent text-accent-ink' : 'border-rule-strong text-ink-muted'} bg-transparent px-2 py-[2px] text-caveat disabled:cursor-default">${esc(label)}</button>`;

/** The stage's entry in the plan, or null. */
export const stagePlanOf = (plans, stage) => ((plans && plans.stages) || []).find((s) => s.stage === stage) || null;

/** The block for one stage. `ui` = { busy, line, error, last } (`line`: the running step's own words; `last`: the words of
 *  the survey's last run when the page was closed mid-way). '' when the plan has no such stage. */
export function stageSurveyHtml(plans, stage, ui = {}) {
  const W = STAGE_SURVEY_WORDS;
  if (plans && plans.error) return `<div data-fs-stage-survey data-fs-stage-state="error" class="mt-s3 text-provenance text-state-warn">${esc(plans.error)}</div>`;
  const p = stagePlanOf(plans, stage);
  if (!p) return '';
  const busy = !!ui.busy;
  const steps = p.steps || [];
  const stepRows = steps.map((s) => `<li data-fs-stage-step="${esc(s.id)}" class="text-provenance">
      ${esc(s.label)} · <span class="text-ink-muted">${esc(s.cost_words)}</span> · <span data-fs-stage-estimate class="text-ink-muted">${esc((s.estimate && s.estimate.words) || '')}</span></li>`).join('');
  const known = (p.known || []).length ? `<div data-fs-stage-known class="mt-[2px] text-provenance text-ink-muted">${esc(W.known)}: ${esc(p.known.join(' · '))}</div>` : '';
  const sens = p.sensitive ? `<div data-fs-stage-sensitive data-fs-sensitive-state="${esc(p.sensitive.state)}" class="mt-[2px] flex flex-wrap items-baseline gap-s2 text-provenance">
      <span>${esc(W.sensitive)}: ${esc(p.sensitive.words)}</span>
      ${p.sensitive.press ? btn(`data-fs-stage-act="${esc(p.sensitive.press)}"`, W.matchPress, !busy, W.matchHelp) : ''}</div>` : '';
  return `<div data-fs-stage-survey="${esc(stage)}" class="mt-s3">
    <div class="text-caps uppercase tracking-caps text-ink-muted">${esc(W.heading(p.label))}</div>
    <div class="mt-[2px] flex flex-wrap items-baseline gap-s2">
      <span data-fs-stage-cost class="text-answer text-ink">${esc(W.before((p.estimate && p.estimate.words) || ''))}</span>
      ${btn(`data-fs-stage-run="${esc(stage)}"`, busy ? W.running : W.press(stage, p.label), !busy, W.help(p.label))}
    </div>
    ${ui.line ? `<div data-fs-stage-line class="mt-[2px] text-provenance text-ink-muted">${esc(ui.line)}</div>` : ''}
    ${!ui.line && ui.last ? `<div data-fs-stage-last class="mt-[2px] text-provenance text-ink-muted">${esc(ui.last)}</div>` : ''}
    ${ui.error ? `<div data-fs-stage-error class="mt-[2px] text-provenance text-state-warn">${esc(ui.error)}</div>` : ''}
    ${known}${sens}
    <details data-fs-stage-steps class="mt-[2px]"><summary class="cursor-pointer text-provenance text-ink-muted">${esc(W.steps(steps.length))} · ${esc(plans.rule || '')}</summary>
      <ol class="ml-s3 list-decimal">${stepRows}</ol></details>
  </div>`;
}

/** Whether the press asks once before it starts: the plan says the measured cost is above the threshold. */
export const asksFirst = (p) => !!(p && p.ask);

/** "stopped after step N of M" when the survey's newest entry is a finished step short of the last and nothing of it is
 *  running; '' otherwise. `entries` are the file system's activity rows, newest first. */
export function stoppedWords(entries, stage) {
  const detailOf = (e) => { let d = e && e.detail; if (typeof d === 'string') { try { d = JSON.parse(d); } catch { d = null; } } return d || {}; };
  const mine = (entries || []).filter((e) => { const c = detailOf(e).chain; return c && c.stage === stage; });
  if (!mine.length) return '';
  const newest = mine[0];
  const c = detailOf(newest).chain;
  const status = String(newest.status || '').toLowerCase();
  if (['running', 'queued', 'pending', 'claimed', 'submitted'].includes(status)) return '';
  return Number(c.n) < Number(c.m) ? STAGE_SURVEY_WORDS.stopped(c.n, c.m) : '';
}

/** Run one stage's survey: each step in turn, one queued run each. `io` = { check, queue, follow, analysis, poll,
 *  failureOf, onLine } (the card's own calls). Resolves { failed: [words] }. A failed step never stops the rest. */
export async function runStageSurvey(p, io) {
  const steps = (p && p.steps) || [];
  const m = steps.length;
  const failed = [];
  for (const [i, s] of steps.entries()) {
    const chain = { stage: p.stage, n: i + 1, m };
    io.onLine(`${s.label} (${p.label} survey, step ${i + 1} of ${m}) · starting`);
    try {
      if (s.kind === 'check') {
        await io.check(chain);
        io.onLine(`${s.label} (${p.label} survey, step ${i + 1} of ${m}) · done`);
      } else if (s.kind === 'analysis') {
        const started = await io.analysis(s.analysis_id, chain);
        const f = io.failureOf(await io.poll(started.activity_id));
        if (f) failed.push(STAGE_SURVEY_WORDS.stepFailed(s.label, f));
      } else {
        const body = { chain, ...(s.content ? { content: s.content } : {}) };
        const out = await io.queue(s.press, body);
        if (out && out.status === 'started' && out.activity_id) {
          const f = await io.follow(out.activity_id);
          if (f) failed.push(STAGE_SURVEY_WORDS.stepFailed(s.label, f));
        }
      }
    } catch (e) {
      failed.push(STAGE_SURVEY_WORDS.stepFailed(s.label, (e && e.message) || String(e)));
    }
  }
  io.onLine(STAGE_SURVEY_WORDS.done(m, failed.length));
  return { failed };
}
