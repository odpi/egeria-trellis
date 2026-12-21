/** What each step of a file system's stage survey last found, in one line (W2c D5, "Survey & Results").
 *
 * `stepResult(view, step)` = { state, words, at }: `state` is found | part | none | cannot | not_run | failed, `words` the
 * line's answer, `at` when it was found ('' when not known). Read from the folder-survey view only, each step from its own
 * newest result: a lighter walk that did not hash, or read no README, never hides the one that did.
 *
 * Pure: no DOM. */
import { fmtBytesDecimal as fmtBytes } from '/static/next/stages/native-report.js';
import { plainWords } from '/static/next/format.js';

/** Each state's glyph and the word a reader hears for it. */
export const RESULT_GLYPH = { found: ['✓', 'has a result'], part: ['✓', 'has a result, for part of the files'],
  none: ['–', 'ran and found nothing'], cannot: ['–', 'ran and could not tell'], not_run: ['○', 'not run'], failed: ['?', 'could not be read'] };
/** The states that count as a result: an answer, "nothing found" included. */
export const HAS_RESULT = new Set(['found', 'part', 'none']);
export const RESULT_WORDS = { notRun: 'not run', chooseLayout: 'not run · choose a layout first', noHeads: 'no README-type file found',
  noWords: 'ran' };

/** A stored time as the page says it, in UTC like the server's own sentences: "2026-12-14 15:23 UTC". */
export const storedTime = (iso) => { const t = String(iso || ''); return t.length >= 16 ? `${t.slice(0, 16).replace('T', ' ')} UTC` : t; };

const n = (x) => Number(x).toLocaleString('en-US');
const some = (x, one, many) => `${n(x)} ${Number(x) === 1 ? one : many}`;
const join = (...xs) => xs.filter(Boolean).join(' · ');
const NOT_RUN = { state: 'not_run', words: RESULT_WORDS.notRun, at: '' };

/** The stored result of one derived step, by its analysis id; null when the server names no such step. */
export const derivedStepOf = (view, id) => ((view && view.derived && view.derived.steps) || []).find((s) => s.analysis_id === id) || null;

function derivedResult(view, step) {
  if (view.derived && view.derived.error) return { state: 'failed', words: view.derived.error, at: '' };
  const s = derivedStepOf(view, step.analysis_id);
  if (!s) return NOT_RUN;
  if (!s.installed) return { state: 'not_run', words: s.missing_reason || RESULT_WORDS.notRun, at: '' };
  if (!s.run) {
    const lp = view.layout_profiles;
    return step.analysis_id === 'fs_layout_conformance' && lp && !(lp.chosen || []).length ? { ...NOT_RUN, words: RESULT_WORDS.chooseLayout } : NOT_RUN;
  }
  const rs = s.results || [];
  const pick = ['measured', 'nothing_found', 'not_established', 'not_applicable'].map((st) => rs.find((r) => r.state === st)).find(Boolean) || rs[0];
  const state = pick && pick.state === 'measured' ? 'found' : pick && pick.state === 'nothing_found' ? 'none' : 'cannot';
  return { state, words: pick ? plainWords(pick.summary || pick.reason || pick.state_words || '') : RESULT_WORDS.noWords, at: s.run };
}

const OF = {
  check: (v) => {
    const r = v.reach || {};
    if (!r.checked_date && (!r.state || r.state === 'not_checked')) return NOT_RUN;
    return { state: r.surveyor ? 'found' : 'cannot', words: String(r.sentence || '').replace(/ · checked [\d-]+$/, ''), at: r.checked_date || '' };
  },
  walk: (v) => {
    const x = v.extensions;                      // the file detail alone answers when the survey that led is not on record
    if (v.state !== 'measured') {
      if (!x) return NOT_RUN;
      const kept = (x.rows || {}).files;
      return { state: x.capped_words ? 'part' : kept === 0 ? 'none' : 'found', at: x.surveyed_at || '',
        words: join(kept == null ? '' : some(kept, 'file', 'files'), x.capped_words ? 'stopped at a limit' : '') || RESULT_WORDS.noWords };
    }
    const c = (v.results || {}).counts || {};
    const capped = (v.limits || {}).capped || (v.extensions || {}).capped_words;
    return { state: capped ? 'part' : c.files === 0 ? 'none' : 'found', at: v.surveyed_at || '',
      words: join(c.files == null ? '' : some(c.files, 'file', 'files'), c.total_size_bytes == null ? '' : fmtBytes(c.total_size_bytes),
        c.file_types ? some(c.file_types, 'type', 'types') : '', capped ? 'stopped at a limit' : '') || RESULT_WORDS.noWords };
  },
  heads: (v) => {
    const h = v.narrative_heads;
    if (!h) return NOT_RUN;
    if (h.error) return { state: 'failed', words: h.error, at: '' };
    return { state: h.files_read ? 'found' : 'none', at: h.at || '',
      words: h.files_read ? `read the start of ${some(h.files_read, 'file', 'files')} in ${some(h.folders, 'folder', 'folders')}` : RESULT_WORDS.noHeads };
  },
  contents: (v, s, plan) => {
    const at = (v.discovery_contents || {}).at;
    const first = ((plan && plan.contents) || [])[0] || '';
    if (!at) return { ...NOT_RUN, words: /not looked at yet: (.*)$/.test(first) ? `${RESULT_WORDS.notRun} · ${first.match(/not looked at yet: (.*)$/)[1]}` : RESULT_WORDS.notRun };
    return { state: 'found', words: first.replace(/^kinds of content: /, ''), at };
  },
  hashes: (v) => {
    const h = (v.extensions || {}).hashing;
    if (!h || h.off) return NOT_RUN;
    const cov = h.coverage || {};
    return { state: cov.state === 'capped' ? 'part' : h.hashed_files === 0 ? 'none' : 'found', at: h.from_walk || (v.extensions || {}).surveyed_at || '',
      words: cov.words || `${some(h.hashed_files || 0, 'file', 'files')} hashed` };
  },
  profile: (v) => ran(v.file_profiles),
  match: (v) => ran(v.class_match),
  narratives: (v) => ran(v.narrative_docs),
};
OF.measure = OF.heads;
OF['hashes-beside'] = OF.hashes;

function ran(block) {
  if (block && block.error) return { state: 'failed', words: block.error, at: '' };
  const run = block && block.run;
  if (!run) return NOT_RUN;
  return { state: run.stale ? 'part' : 'found', words: join(run.words || RESULT_WORDS.noWords, run.stale ? 'the files changed since' : ''), at: run.ran_at || run.run_id || '' };
}

export function stepResult(view, step, plan = null) {
  const v = view || {};
  if (step.kind === 'analysis') return derivedResult(v, step);
  return OF[step.id] ? OF[step.id](v, step, plan) : NOT_RUN;
}

/** The list's top line: "6 steps · 3 have a result · all from 2026-12-14", or that each row gives its own date. */
export function summaryWords(results) {
  const have = results.filter((r) => HAS_RESULT.has(r.state));
  const days = new Set(results.map((r) => String(r.at || '').slice(0, 10)).filter(Boolean));
  const when = !have.length ? '' : days.size === 1 ? `from ${[...days][0]}` : days.size > 1 ? 'from different days: each row gives its own' : '';
  return join(some(results.length, 'step', 'steps'), have.length ? `${n(have.length)} ${have.length === 1 ? 'has' : 'have'} a result` : 'none has a result yet', when);
}
