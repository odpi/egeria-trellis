/**
 * A file system's survey for one stage (Scouting, Discovery, Assessment, Analysis): the summary first (what it runs and
 * what that costs before it starts), then the one press, then the steps on demand (rules C1-C3).
 *
 * The plan is the folder-survey read's `stage_surveys` (filesystem_stage_surveys.plan): per stage its steps, each with its
 * cost words and its estimate ("about N minutes on similar size", or its caps and "not measured yet"). The press is ONE
 * queued server run (T71-1, filesystem_chain): the worker runs the steps in turn, each entry saying "(<Stage> survey, step N
 * of M)", and the page only follows the run's own row, so leaving the page stops nothing. A failed step is said with its
 * own reason and the rest still run. Above the measured threshold the press asks once before it starts. The stage is a
 * suggested order, not a gate: no survey is refused because another stage has not run. Every single step stays pressable
 * on its own on the card below: the stage's own steps, then every other step under "Run one step…" (T71-8c).
 */
import { esc } from '/static/next/app.js';
import { chainRunOf, followChain, pressLineOf } from '/static/next/fs-press-queue.js';
import { RESULT_GLYPH, storedTime, summaryWords } from '/static/next/fs-step-results.js';

export const STAGE_SURVEY_WORDS = {
  heading: (label) => `${label} survey`,
  // T71-8c: each stage has one survey press, the same words on every stage (Start keeps "Get a quick overview").
  press: (stage, label) => `Run the ${label} survey`,
  running: 'Running…',
  help: (label) => `Runs the ${label} survey's steps in turn, as one run on the server: leaving the page does not stop it. Each step says what it reads before it starts. Any survey can run at any stage.`,
  before: (words) => (/^(about|under) /.test(words) ? `takes ${words}` : words.replace('not measured yet', 'time not measured yet')),
  // W2b part 3: each of the stage's own steps has its own press, beside the whole survey's.
  stepRun: 'Run',
  // A step that can only say "nothing to read" until another has run offers both, in order.
  stepNeeds: (first) => `needs ${first} first`,
  stepRunBoth: 'Run both',
  stepRunBothHelp: (words) => `Runs ${words.replace(/ · \d+ steps$/, '')}, as one run on the server.`,
  stepRunHelp: (label) => `Runs only "${label}", as one run on the server: leaving the page does not stop it.`,
  askTitle: (label) => `Run the ${label} survey?`,
  ask: (words, minutes) => `This survey's measured cost is ${words}, above the ${minutes}-minute mark set for file systems. It runs each step in turn.`,
  // S8g C1: a survey that reads file contents over a network mount, not measured there yet, asks too: its own reason.
  askNetwork: (words, why) => `This survey ${why}. Before it starts: ${words}. It runs each step in turn.`,
  // A step run on its own although the survey would use the stored file detail: its own cost, and nothing "in turn".
  askStepTitle: (label) => `Run ${label}?`,
  askStep: (words, why, minutes) => (why ? `This step ${why}. Before it starts: ${words}.`
    : `This step's measured cost is ${words}, above the ${minutes}-minute mark set for file systems.`),
  askYes: 'Run it',
  // T71-8a: `failed` is the run's own list ("<step>: <why>"): the line names the steps that did not finish, never a count.
  done: (m, failed) => {
    const list = Array.isArray(failed) ? failed : [];
    const names = list.filter((f) => !/: not run, because /.test(f)).map((f) => String(f).split(': ')[0]);
    const n = Array.isArray(failed) ? names.length : Number(failed) || 0;
    return `${m} step${m === 1 ? '' : 's'} run${n ? ` · ${names.length ? `${names.join(', ')} did not finish` : `${n} did not finish`}` : ''}`;
  },
  prereqTitle: (words) => `Run ${words.replace(/ · \d+ steps$/, '')}?`,
  // S8e: plain words. `words` is step_prerequisites.words ("Profile data files, then Match data classes · 2 steps");
  // `reads` is its reads_words ("Profile data files reads file contents: <cost>"), said with the step's first word.
  prereqAsk: (reads, words = '') => {
    const [first, last] = String(words).replace(/ · \d+ steps$/, '').split(', then ');
    const head = first && last ? `${last} needs ${first} to run first.` : 'Match data classes needs Profile data files to run first.';
    const said = String(reads || '').replace(/^(?!Detail every file )([A-Z][a-z]+)[^:;]* reads /, '$1 reads ');
    return `${head}${said ? ` ${said}.` : ''}`;
  },
  prereqYes: 'Run both',
  stepFailed: (label, why) => `${label}: ${why}`,
  known: 'already known to the catalog',
  sensitive: 'personal or sensitive data',
  matchPress: 'Match data classes',
  matchHelp: 'Matches the profiled columns against the data classes Egeria holds (an Analysis step); it can run from here.',
  // Folders suggested as resources of their own (Discovery), from names and sizes; each has its own press and confirm.
  subMore: (n) => `${n} more`,
  subMoreGroups: (n) => `${n} more group${n === 1 ? '' : 's'}`,
  subHintGo: 'on Discovery',
  subHelp: "Suggested from the names and sizes in the newest file detail; no file is opened. Nothing is made until you press and confirm.",
  subExamples: (xs) => `e.g. ${xs.join(', ')}`,
  // P1: one folder becomes a resource of its own.
  promote: 'Make it a resource',
  promoteHelp: "Registers this folder as a file system of its own, part of this one: same reach, its slice of this file detail as its first data.",
  made: 'Already resources of their own',
  promoteName: 'Name',
  promoteInvestigation: 'Investigation',
  promoteNew: 'A new investigation',
  promoteNewName: 'Its name',
  promoteParents: "this file system's",
  promoteOthers: 'others you can change',
  promotePrivate: 'This file system is only in private investigations, so the new resource stays private.',
  promoteInherits: 'It takes this file system\'s disposition ("undecided" if this one is "using") and group. No schedule is set.',
  promoteGo: 'Make the resource',
  promoteBusy: 'Making it…',
  cancel: 'Cancel',
};

/** W2b part 6: Analysis's one line to Discovery, where folders are suggested as resources of their own. Nothing when
 *  there are none or none are listed yet. */
export function subHintHtml(h) {
  if (!h || !h.words) return '';
  return `<div data-fs-sub-hint class="mt-[2px] text-provenance text-ink">${esc(h.words)} · <button type="button" data-fs-go-stage="${esc(h.stage || 'discovery')}" class="cursor-pointer bg-transparent p-0 text-caveat text-accent-ink underline">${esc(STAGE_SURVEY_WORDS.subHintGo)}</button></div>`;
}

/** Discovery's "Suggested as resources of their own": one line per folder with why and its press, at most five, the rest
 *  under "more"; then one line per group of look-alikes, with no press; or what is missing. */
export function subResourcesHtml(s) {
  if (!s) return '';
  const W = STAGE_SURVEY_WORDS;
  const line = (l) => `<li data-fs-sub-line="${esc(l.locator)}" data-fs-sub-signals="${esc((l.signals || []).join(' '))}">${esc(l.words)}
      <button type="button" data-fs-sub-promote="${esc(l.locator)}" title="${esc(W.promoteHelp)}"
      class="cursor-pointer rounded-sm border border-accent bg-transparent px-2 py-[1px] text-caveat text-accent-ink">${esc(W.promote)}</button>
      <div data-fs-sub-promote-form="${esc(l.locator)}"></div></li>`;
  const group = (g) => `<li data-fs-sub-group="${esc(g.signal || '')}">${esc(g.words)}${(g.examples || []).length > 1
    ? ` <span class="text-ink-muted">· ${esc(W.subExamples(g.examples))}</span>` : ''}</li>`;
  const gs = s.groups || [];
  const groups = gs.length ? `<ul data-fs-sub-groups class="mt-[2px] text-ink-muted">${gs.slice(0, 3).map(group).join('')}</ul>${gs.length > 3
    ? `<details data-fs-sub-groups-more class="mt-[2px]"><summary class="cursor-pointer text-ink-muted">${esc(W.subMoreGroups(gs.length - 3))}</summary>
      <ul class="text-ink-muted">${gs.slice(3).map(group).join('')}</ul></details>` : ''}` : '';
  const kids = (s.children || []).length ? `<div data-fs-sub-made class="mt-[2px]"><span class="text-ink-muted">${esc(W.made)}:</span>
      <ul>${s.children.map((k) => `<li data-fs-sub-child="${esc(k.slug)}" data-fs-sub-found="${k.found === false ? 'no' : 'yes'}"
        class="${k.found === false ? 'text-state-warn' : 'text-ink'}">${esc(k.words || k.locator)}</li>`).join('')}</ul></div>` : '';
  const lines = (s.lines || []).map(line).join('');
  const more = (s.more || []).length ? `<details data-fs-sub-more class="mt-[2px]"><summary class="cursor-pointer text-ink-muted">${esc(W.subMore(s.more.length))}</summary>
      <ul>${s.more.map(line).join('')}</ul></details>` : '';
  return `<div id="fs-inner-resources" data-fs-inner-resources data-fs-sub-state="${esc(s.state || '')}" title="${esc(W.subHelp)}" class="mt-s2 text-provenance">
    <div class="text-caps uppercase tracking-caps text-ink-muted">${esc(s.heading || 'Suggested as resources of their own')}</div>
    <div data-fs-sub-words class="mt-[2px] ${s.state === 'listed' ? 'text-ink' : 'text-ink-muted'}">${esc(s.words || '')}</div>
    ${lines ? `<ul data-fs-sub-lines class="mt-[2px] text-ink">${lines}</ul>` : ''}${more}${groups}
    ${s.note ? `<div data-fs-sub-note class="mt-[2px] text-ink-muted">${esc(s.note)}</div>` : ''}${kids}
  </div>`;
}

/** P1: the confirm for one folder, from the server's options ({name, investigations, default, private, refusal}). A
 *  refusal is said in place of the form. Private: only private investigations are offered, and a new one is private. */
export function promoteFormHtml(o, { busy = false, error = '' } = {}) {
  const W = STAGE_SURVEY_WORDS;
  if (o.refusal) return `<div data-fs-sub-promote-refused class="mt-[2px] text-state-warn">${esc(o.refusal)}</div>`;
  const ok = (o.investigations || []).filter((i) => i.writable && (!o.private || i.private));
  const opt = (i) => `<option value="${esc(i.slug)}" ${o.default === i.slug ? 'selected' : ''}>${esc(i.name)}${i.private ? ' (private)' : ''}</option>`;
  const group = (label, xs) => (xs.length ? `<optgroup label="${esc(label)}">${xs.map(opt).join('')}</optgroup>` : '');
  // The three fields' classes are written out, not shared through a variable: the Tailwind check reads only literals.
  return `<form data-fs-sub-promote-confirm class="mt-[2px] flex flex-col gap-[4px] rounded-sm border border-rule p-s2">
    <label class="flex items-baseline gap-s2">${esc(W.promoteName)} <input data-fs-sub-name class="rounded-sm border border-rule-strong bg-transparent px-2 py-[1px] text-caveat text-ink" value="${esc(o.name || '')}" required></label>
    <label class="flex items-baseline gap-s2">${esc(W.promoteInvestigation)} <select data-fs-sub-investigation class="rounded-sm border border-rule-strong bg-transparent px-2 py-[1px] text-caveat text-ink">
      ${group(W.promoteParents, ok.filter((i) => i.parents))}${group(W.promoteOthers, ok.filter((i) => !i.parents))}
      <option value="new" ${o.default === 'new' ? 'selected' : ''}>${esc(W.promoteNew)}</option></select></label>
    <label data-fs-sub-new-row class="flex items-baseline gap-s2" ${o.default === 'new' ? '' : 'hidden'}>${esc(W.promoteNewName)}
      <input data-fs-sub-new-name class="rounded-sm border border-rule-strong bg-transparent px-2 py-[1px] text-caveat text-ink" value=""></label>
    ${o.private ? `<div data-fs-sub-private class="text-ink-muted">${esc(W.promotePrivate)}</div>` : ''}
    <div class="text-ink-muted">${esc(W.promoteInherits)}</div>
    ${error ? `<div data-fs-sub-promote-error class="text-state-warn">${esc(error)}</div>` : ''}
    <div class="flex gap-s2"><button type="submit" data-fs-sub-promote-go ${busy ? 'disabled' : ''}
        class="cursor-pointer rounded-sm border border-accent bg-transparent px-2 py-[1px] text-caveat text-accent-ink">${esc(busy ? W.promoteBusy : W.promoteGo)}</button>
      <button type="button" data-fs-sub-promote-cancel class="cursor-pointer bg-transparent p-0 text-caveat text-ink-muted underline">${esc(W.cancel)}</button></div>
  </form>`;
}

/** The press body the confirm's fields say. */
export function promoteBody(form, locator) {
  const inv = form.querySelector('[data-fs-sub-investigation]').value;
  return { locator, name: form.querySelector('[data-fs-sub-name]').value.trim(),
    investigation: inv === 'new' ? { mode: 'new', name: form.querySelector('[data-fs-sub-new-name]').value.trim() }
      : { mode: 'existing', slug: inv } };
}

const btn = (attrs, label, on, help) => `<button type="button" ${attrs} ${on ? '' : 'disabled'} title="${esc(help)}"
    class="shrink-0 cursor-pointer rounded-sm border ${on ? 'border-accent text-accent-ink' : 'border-rule-strong text-ink-muted'} bg-transparent px-2 py-[2px] text-caveat disabled:cursor-default">${esc(label)}</button>`;

/** The stage's entry in the plan, or null. */
export const stagePlanOf = (plans, stage) => ((plans && plans.stages) || []).find((s) => s.stage === stage) || null;

/** A step's label without its parenthesis: "Detail every file (names, sizes and times only)" is "Detail every file". */
export const shortLabel = (label) => String(label || '').replace(/\s*\(.*\)\s*$/, '');

/** What running this step on its own costs and does, when that differs from its part in the survey ({words, cost, ask,
 *  ask_why}: the survey uses the stored file detail, Run lists the files again); else null. */
export const aloneOf = (s) => (s && s.estimate && s.estimate.alone) || null;
/** The step line's cost: what its own Run does, since the Run beside it is what the line explains. */
const stepCostWords = (s) => (aloneOf(s) || s.estimate || {}).words || '';

/** A step's own press: Run; "Run both" when it needs another step first (said, never a Run that can only find nothing);
 *  none, with the reason, where it cannot run here or running it again would say the same. */
function stepPress(s, stage, busy) {
  const W = STAGE_SURVEY_WORDS;
  const need = s.needs_first;
  if (s.no_run) return `<span data-fs-step-no-run class="text-ink-muted">${esc(s.no_run)}</span>`;
  if (need && need.cannot) return `<span data-fs-step-cannot class="text-state-warn">${esc(need.cannot)}</span>`;
  if (need) {
    return `<span data-fs-step-needs class="text-ink">${esc(W.stepNeeds(need.label))}</span>
      ${btn(`data-fs-step-both="${esc(need.for)}"`, W.stepRunBoth, !busy, W.stepRunBothHelp(need.words))}`;
  }
  return btn(`data-fs-step-run="${esc(s.id)}" data-fs-step-stage="${esc(stage)}"`, W.stepRun, !busy, W.stepRunHelp(s.label));
}

/** One step, once (W2c D5): its last result, when, and its cost on the closed line; its detail inside; its press beside.
 *  `r` is stepResult's answer, `detail` its detail's HTML ('' when there is nothing to open), `off` why its press is off. */
function stepRowHtml(s, stage, busy, { r, detail = '', open = false, extra = '', off = '' }) {
  const [glyph, said] = RESULT_GLYPH[r.state];
  const when = storedTime(r.at);
  // Where the press would be says that running it again changes nothing: the sentence does not end with it as well.
  const says = s.no_run ? r.words.replace(`; ${s.no_run}`, '') : r.words;
  const warn = ['part', 'old', 'failed'].includes(r.state);
  const line = `<span class="font-glyph ${warn ? 'text-state-warn' : 'text-ink'}" role="img" aria-label="${esc(said)}" title="${esc(said)}">${esc(glyph)}</span>
      <span data-fs-step-label class="font-medium text-ink">${esc(s.label)}</span>
      <span data-fs-step-result class="block break-words ${r.state === 'not_run' ? 'text-ink-muted' : warn ? 'text-state-warn' : 'text-ink'}">${esc(says)}</span>
      <span class="block text-ink-muted">${when ? `<span data-fs-step-at>${esc(when)}</span> · ` : ''}${esc(s.cost_words)} · <span data-fs-stage-estimate>${esc(stepCostWords(s))}</span></span>`;
  return `<li data-fs-stage-step="${esc(s.id)}" data-fs-step-result-state="${esc(r.state)}" class="border-t border-rule py-s2 text-provenance">
      <div class="flex items-start gap-s3">${detail
    ? `<details data-fs-step-row="${esc(s.id)}" class="min-w-0 flex-1"${open ? ' open' : ''}><summary class="cursor-pointer">${line}</summary>
        <div data-fs-step-row-body class="ml-s2 border-l border-rule pl-s3">${detail}</div></details>`
    : `<div class="min-w-0 flex-1">${line}</div>`}
      ${off ? btn(`data-fs-step-run="${esc(s.id)}" data-fs-step-stage="${esc(stage)}"`, W_RUN, false, off) : stepPress(s, stage, busy)}</div>
      ${off ? `<div data-fs-survey-why class="text-ink-muted">${esc(off)}</div>` : ''}${
  extra ? `<div data-fs-stage-step-extra class="ml-s2 border-l border-rule pl-s3">${extra}</div>` : ''}</li>`;
}
const W_RUN = STAGE_SURVEY_WORDS.stepRun;

/** The block for one stage. `ui` = { busy, line, error, last } (`line`: the running step's own words; `last`: the words of
 *  the survey's last run when the page was closed mid-way), `rows` ({ step id: stepRowHtml's options }), `lead` (the card's
 *  other presses and messages, above the list) and `inner` (what follows the list). '' when the plan has no such stage. */
export function stageSurveyHtml(plans, stage, ui = {}) {
  const W = STAGE_SURVEY_WORDS;
  if (plans && plans.error) return `<div data-fs-stage-survey data-fs-stage-state="error" class="mt-s3 text-provenance text-state-warn">${esc(plans.error)}</div>`;
  const p = stagePlanOf(plans, stage);
  if (!p) return '';
  const busy = !!ui.busy;
  const steps = p.steps || [];
  const row = (s) => ({ r: { state: 'not_run', words: '', at: '' }, ...((ui.rows || {})[s.id] || {}) });
  const stepRows = steps.map((s) => stepRowHtml(s, stage, busy, row(s))).join('');
  const known = (p.known || []).length ? `<div data-fs-stage-known class="mt-[2px] text-provenance text-ink-muted">${esc(W.known)}: ${esc(p.known.join(' · '))}</div>` : '';
  const sens = p.sensitive ? `<div data-fs-stage-sensitive data-fs-sensitive-state="${esc(p.sensitive.state)}" class="mt-[2px] flex flex-wrap items-baseline gap-s2 text-provenance">
      <span>${esc(W.sensitive)}: ${esc(p.sensitive.words)}</span>
      ${p.sensitive.press ? btn(`data-fs-stage-act="${esc(p.sensitive.press)}"`, p.sensitive.label || W.matchPress, !busy, p.sensitive.reads ? `${W.matchHelp} ${p.sensitive.reads}.` : W.matchHelp) : ''}</div>` : '';
  return `<div data-fs-stage-survey="${esc(stage)}" class="mt-s3">
    <div class="text-caps uppercase tracking-caps text-ink-muted">${esc(W.heading(p.label))}</div>
    ${steps.length ? `<div data-fs-stage-summary class="text-answer text-ink">${esc(summaryWords(steps.map((s) => row(s).r)))}</div>` : ''}
    <div class="mt-[2px] flex flex-wrap items-baseline gap-s2">
      <span data-fs-stage-cost class="text-provenance text-ink-muted">${esc(W.before((p.estimate && p.estimate.words) || ''))}</span>
      ${btn(`data-fs-stage-run="${esc(stage)}"`, busy ? W.running : W.press(stage, p.label), !busy, W.help(p.label))}
    </div>
    ${ui.line ? `<div data-fs-stage-line class="mt-[2px] text-provenance text-ink-muted">${esc(ui.line)}</div>` : ''}
    ${!ui.line && ui.last ? `<div data-fs-stage-last class="mt-[2px] text-provenance text-ink-muted">${esc(ui.last)}</div>` : ''}
    ${ui.error ? `<div data-fs-stage-error class="mt-[2px] text-provenance text-state-warn">${esc(ui.error)}</div>` : ''}
    ${ui.lead || ''}
    ${steps.length ? `<ol data-fs-stage-steps class="m-0 mt-s2 list-none border-b border-rule p-0">${stepRows}</ol>` : ''}
    ${known}${sens}${subHintHtml(p.sub_resources_hint)}${subResourcesHtml(p.sub_resources)}
    ${ui.inner ? `<div data-fs-stage-inner>${ui.inner}</div>` : ''}
  </div>`;
}

/** Whether the press asks once before it starts: the plan says the measured cost is above the threshold. */
export const asksFirst = (p) => !!(p && p.ask);
/** The confirm's words for a stage that asks first: over the threshold by its measured cost, or (S8g C1) reading over a
 *  network mount with its time there not measured (`ask_why`). */
export const askMessage = (p, minutes) => (p && p.ask_why
  ? STAGE_SURVEY_WORDS.askNetwork((p.estimate && p.estimate.words) || '', p.ask_why)
  : STAGE_SURVEY_WORDS.ask((p && p.estimate && p.estimate.words) || '', minutes));

/** How the survey's newest run ended, when it did not finish (a step failed, or the server lost the run in a restart),
 *  in that run's own words; '' when it finished, is still running, or never ran. `entries` are the file system's activity
 *  rows, newest first. Nothing on the page drives the steps, so a closed page never stops one and is never said. */
export function lastRunWords(entries, stage) {
  const mine = (entries || []).filter((e) => { const c = chainRunOf(e); return c && c.press_id === 'stage-survey' && c.stage === stage; });
  if (!mine.length) return '';
  const status = String(mine[0].status || '').toLowerCase();
  if (['running', 'queued', 'pending', 'claimed', 'submitted', 'ok', 'success', 'succeeded', 'done'].includes(status)) return '';
  return pressLineOf(mine[0]);
}

/** Run a chain of steps: ONE queued server run (`io.start()` posts it and answers `{ status, activity_id }`), whose own
 *  row the page follows to its end. `io` = { start, onLine }. Resolves { failed: [words] }, each step that did not finish
 *  as the run recorded it. A failed step never stops the rest; leaving the page stops nothing: the run is the server's. */
export async function runStageSurvey(p, io) {
  const m = ((p && p.steps) || []).length;
  const out = await io.start();
  if (!out || !out.activity_id) throw new Error('the survey could not be started');
  const { failed, stepsRun, stopped } = await followChain(out.activity_id, { onLine: io.onLine });
  io.onLine(stepsRun === undefined && failed.length ? failed[0] : STAGE_SURVEY_WORDS.done(stepsRun ?? m, failed));
  return stopped ? { failed, stopped } : { failed };
}
