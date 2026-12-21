/* The open data questions on a dataset's page (BRIEF-OPEN-DATA-QUESTIONS).
 *
 * Three catalogue questions, each led by an analysis. A row follows what is true of that analysis (TR-54 B5): ◌ "no reader yet" while it
 * is not built; ◐ partial where the publisher's own record already states a field that answers part of it (the licence and its flags;
 * the modified date and stated cadence), also while the check is built but not counted as the answer, and while a wired check has not
 * run; ○ "not run" for a wired check that has not run on a dataset whose record says nothing; and, once it has run, what the STORED
 * result says: ✓ answered, ∅ nothing found, ◐ read and not judged, ? not established. Never a bare zero.
 * The glyphs are the shared vocabulary (glyphs.js); the stage strip counts per stage, in words.
 *
 * A row whose check is built and wired carries a Run press (Run again once it has run). Its price is read and shown before the
 * press can be made; a price that cannot be read leaves the press off. A check that reads another run's result (the scope check
 * reads the profile) offers that run first when it has not happened, priced, and runs the two in turn. Each run is queued, as
 * every analysis is; the row says so, and the panel rereads the stored result when the run ends.
 */
import { getOpenDataQuestions, openDataAnalysisPrice, pollActivity, runOpenDataAnalysis } from '/static/re-api.js';
import { esc } from '/static/next/app.js';
import { glyphSpan } from '/static/next/glyphs.js';

export const NO_READER_WORDS = 'No mechanism exists for this yet';

/** "1 of 3 answered · 1 in part": numbers only where there is one; the rest in words. */
export function questionsCountWords(res) {
  const total = res.total;
  const notRun = (res.questions || []).filter((q) => q.state === 'unrun').length;
  if (res.answered) return `${res.answered} of ${total} answered${res.partial ? ` · ${res.partial} in part` : ''}`;
  if (res.partial) return `none of ${total} answered in full · ${res.partial} in part from the publisher's record`;
  if (notRun) return `none of ${total} answered yet · not yet run`;
  return `none of ${total} answered yet · RE can't answer these yet`;
}

/** One stage's words: the answered count where there is one, then the partial one, then why nothing is answered. */
export function stageWords(res, s) {
  const rows = (res.questions || []).filter((q) => String(q.stage).split('/')[0].trim() === s.stage);
  if (s.answered) return `${s.answered} of ${s.total} answered${s.partial ? ` · ${s.partial} in part` : ''}`;
  if (s.partial) return `${s.partial} of ${s.total} in part`;
  return rows.length && rows.every((q) => q.state === 'no_reader') ? `${s.total} · RE can't answer these yet` : `${s.total} · not answered yet`;
}

export function questionsHtml(res) {
  const strip = res.stages.map((s) => `<span data-od-stage="${esc(s.stage)}" class="mr-s3 text-provenance text-ink-muted">${esc(s.stage)} · ${esc(stageWords(res, s))}</span>`).join('');
  // The ones that cannot be asked of a dataset are not rows and not in M; they are said once, folded, with why.
  const na = (res.not_applicable || []).length
    ? `<details data-od-not-applicable class="mt-s2"><summary class="cursor-pointer text-provenance text-ink-muted">${res.not_applicable.length} generic questions are not asked of a dataset</summary>
        <ul class="m-0 mt-s2 list-none p-0">${res.not_applicable.map((n) => `<li data-od-na="${esc(n.id)}" class="py-[2px] text-provenance text-ink-muted"><span class="font-mono">${esc(n.id)}</span> ${esc(n.question)} — ${esc(n.reason)}</li>`).join('')}</ul></details>`
    : '';
  return `<div data-od-questions-panel class="mt-s3">
    <h5 class="m-0 mb-s2 text-caps uppercase tracking-caps text-ink-muted">Open data questions</h5>
    <p data-od-questions-count class="m-0 mb-s2 text-caveat text-ink">${esc(questionsCountWords(res))}</p>
    <div data-od-stage-strip class="mb-s2">${strip}</div>
    <ul class="m-0 list-none p-0">${res.questions.map((q) => `<li data-od-question="${esc(q.id)}" data-od-kind="${esc(q.kind || 'open_data')}" data-od-state="${esc(q.state)}" class="border-b border-rule py-s2">
      <div class="text-answer text-ink">${glyphSpan(q.state)} <span class="font-mono text-provenance text-ink-muted">${esc(q.id)}</span> ${esc(q.question)}
        <span class="text-provenance text-ink-muted">· ${esc(q.stage)}${q.kind === 'generic' ? ' · asked of every kind' : ''}</span></div>
      ${q.answer ? `<div data-od-answer class="text-caveat text-ink">${esc(q.answer)}</div>` : ''}
      <div data-od-words class="text-provenance text-ink-muted">${esc(q.words)}</div>
      ${runHtml(q)}
    </li>`).join('')}</ul>${na}</div>`;
}

const why = (e) => esc((e && (e.detail || e.message)) || String(e));

/** The Run press of one row, or nothing when its check cannot be run from here (not built, or not this question's answer). */
export function runHtml(q) {
  const r = q.run;
  if (!r) return '';
  const first = r.first
    ? `<p data-od-run-first="${esc(r.first.analysis_id)}" class="m-0 text-provenance text-ink-muted">Not run yet: ${esc(r.first.words)}.</p>`
    : '';
  const label = r.first ? `Run ${r.first.name}, then this` : r.label;
  return `<div data-od-run="${esc(r.analysis_id)}" class="mt-s1">${first}
    <button type="button" data-od-run-press class="cursor-pointer rounded-sm border border-rule-strong bg-transparent px-2 py-[2px] text-caveat text-ink hover:border-accent disabled:cursor-default disabled:opacity-60" disabled>${esc(label)}</button>
    <span data-od-run-price class="ml-s2 text-provenance text-ink-muted">reading the price…</span>
    <span data-od-run-state class="ml-s2 text-provenance text-ink-muted"></span></div>`;
}

/** Price each Run press before it can be pressed: the run it needs first when there is one, else the check itself. */
async function priceRuns(host, slug, res) {
  await Promise.all((res.questions || []).filter((q) => q.run).map(async (q) => {
    const box = host.querySelector(`[data-od-question="${q.id}"] [data-od-run]`);
    if (!box) return;
    const price = box.querySelector('[data-od-run-price]');
    try {
      const own = await openDataAnalysisPrice(slug, q.run.analysis_id);
      const pre = q.run.first ? await openDataAnalysisPrice(slug, q.run.first.analysis_id) : null;
      price.textContent = pre ? `Price: ${pre.line} for ${q.run.first.name}, then ${own.line}` : `Price: ${own.line}`;
      box.querySelector('[data-od-run-press]').disabled = false;
    } catch (e) {
      price.textContent = `The price could not be read, so this cannot be pressed: ${(e && (e.detail || e.message)) || e}`;
    }
  }));
}

/** A run that was queued and then could not be followed: it started, so it is never said as "not started". */
class NotFollowed extends Error {}

/** Queue one run and watch it end. Resolves with the finished Activity entry; null when this page stopped watching.
 *  A refused press throws as it is (not started); losing the run once queued throws NotFollowed. */
async function runAndWatch(slug, analysisId, say) {
  const started = await runOpenDataAnalysis(slug, analysisId);
  say(started.status === 'already queued' ? 'already queued: watching the run in flight' : 'queued');
  try {
    return await pollActivity(started.activity_id, { onTick: (e) => { if (e && e.status) say(String(e.status).toLowerCase()); } });
  } catch (e) {
    if (e && e.name === 'PollTimeout') return null;
    throw new NotFollowed((e && (e.detail || e.message)) || String(e));
  }
}

const ended = (entry) => entry && !['ok', 'success', 'completed', 'done'].includes(String(entry.status || '').toLowerCase());

async function press(host, slug, q, box) {
  const button = box.querySelector('[data-od-run-press]');
  const state = box.querySelector('[data-od-run-state]');
  const say = (w) => { state.textContent = w; };
  button.disabled = true;
  try {
    if (q.run.first) {
      const first = await runAndWatch(slug, q.run.first.analysis_id, (w) => say(`${q.run.first.name}: ${w}`));
      if (first === null) return say(`${q.run.first.name}: still running when this page stopped watching; this check was not started`);
      if (ended(first)) return say(`${q.run.first.name} ended ${first.status}: ${first.summary || first.detail || 'no words given'}; this check was not started`);
    }
    const done = await runAndWatch(slug, q.run.analysis_id, say);
    if (done === null) return say('still running when this page stopped watching; reopen the dataset to see its result');
    // A failed run stores no result: reread, the row would say "not run" and the failure would be lost. Said, kept.
    if (ended(done)) {
      button.disabled = false;
      return say(`ended ${done.status}: ${done.summary || done.detail || 'no words given'}; nothing was stored`);
    }
    await mountQuestions(host, slug);
  } catch (e) {
    if (e instanceof NotFollowed) return say(`queued, and then this page could not follow the run: ${e.message}; reopen the dataset to see its result`);
    say(`not started: ${(e && (e.detail || e.message)) || e}`);
    button.disabled = false;
  }
}

export async function mountQuestions(host, slug) {
  if (!host) return;
  let res;
  try {
    res = await getOpenDataQuestions(slug);
    host.innerHTML = questionsHtml(res);
  } catch (e) {
    host.innerHTML = `<p class="text-state-warn">The questions could not be read: ${why(e)}</p>`;
    return;
  }
  for (const q of res.questions || []) {
    const box = q.run && host.querySelector(`[data-od-question="${q.id}"] [data-od-run]`);
    if (box) box.querySelector('[data-od-run-press]').addEventListener('click', () => press(host, slug, q, box));
  }
  await priceRuns(host, slug, res);
}
