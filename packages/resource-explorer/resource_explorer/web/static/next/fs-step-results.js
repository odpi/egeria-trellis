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
  old: ['✓', 'has a result, from before the files changed'], none: ['–', 'ran and found nothing'], cannot: ['–', 'ran and could not tell'], not_run: ['○', 'not run'], failed: ['?', 'could not be read'] };
/** The states that count as a result: an answer, "nothing found" included. */
export const HAS_RESULT = new Set(['found', 'part', 'old', 'none']);
export const RESULT_WORDS = { notRun: 'not run', chooseLayout: 'not run · choose a layout first',
  ownCheckNotRun: "Resource Explorer's own check has not run · Compare with Egeria is under Layout profiles",
  comparedBelow: "Resource Explorer's own check has not run · Compare with Egeria has a result, under Layout profiles", noHeads: 'no README-type file found',
  noWords: 'ran', stopped: 'stopped at its read limit', stale: 'the files changed since', alsoUnknown: 'another measure could not be established',
  noDataFiles: 'no data file to profile', hashesFirst: 'run Content hashes first', noneCompared: 'not compared yet',
  hashesStopped: (h, of, pct) => `stopped at its limit · hashed ${h} of ${of} files, ${pct} of the bytes`, sent: (x) => `${x} sent to Egeria, not answered yet`, noColumns: 'no column to match' };

/** A stored time as the page says it, in UTC like the server's own sentences: "2026-12-14 15:23 UTC". */
export const storedTime = (iso) => { const t = String(iso || ''); return t.length >= 16 ? `${t.slice(0, 16).replace('T', ' ')} UTC` : t; };

const n = (x) => Number(x).toLocaleString('en-US');
const some = (x, one, many) => `${n(x)} ${Number(x) === 1 ? one : many}`;
const join = (...xs) => xs.filter(Boolean).join(' · ');
const NOT_RUN = { state: 'not_run', words: RESULT_WORDS.notRun, at: '' };

/** The stored result of one derived step, by its analysis id; null when the server names no such step. */
export const derivedStepOf = (view, id) => ((view && view.derived && view.derived.steps) || []).find((s) => s.analysis_id === id) || null;

/** Is there a content hash to compare? No view of the file detail is not "none": then nothing is claimed. */
function hasHashes(view) {
  const x = view && view.extensions;
  if (!x) return true;
  const h = x.hashing;
  return !!(h && !h.off && h.hashed_files !== 0);
}

function derivedResult(view, step) {
  if (view.derived && view.derived.error) return { state: 'failed', words: view.derived.error, at: '' };
  const s = derivedStepOf(view, step.analysis_id);
  if (!s) return NOT_RUN;
  if (step.analysis_id === 'fs_duplicates' && s.installed && !hasHashes(view)) {
    // It compares the content hashes and there are none: say what to run, in the same words whatever the stored run said.
    return s.run ? { state: 'cannot', words: `${RESULT_WORDS.noneCompared} · ${RESULT_WORDS.hashesFirst}`, at: s.run }
      : { ...NOT_RUN, words: `${RESULT_WORDS.notRun} · ${RESULT_WORDS.hashesFirst}` };
  }
  if (!s.installed) return { state: 'not_run', words: s.missing_reason || RESULT_WORDS.notRun, at: '' };
  if (!s.run) {
    const lp = view.layout_profiles;
    if (step.analysis_id !== 'fs_layout_conformance' || !lp) return NOT_RUN;
    if (!(lp.chosen || []).length) return { ...NOT_RUN, words: RESULT_WORDS.chooseLayout };
    // Compare with Egeria is a check of its own, under Layout profiles: this row is Resource Explorer's, and says which it is.
    const compared = ((view.layout_compare || {}).profiles || []).some((p) => p.stored);
    return { ...NOT_RUN, words: compared ? RESULT_WORDS.comparedBelow : RESULT_WORDS.ownCheckNotRun };
  }
  const rs = s.results || [];
  const pick = ['measured', 'nothing_found', 'not_established', 'not_applicable'].map((st) => rs.find((r) => r.state === st)).find(Boolean) || rs[0];
  const state = pick && pick.state === 'measured' ? 'found' : pick && pick.state === 'nothing_found' ? 'none' : 'cannot';
  const words = pick ? plainWords(pick.summary || pick.reason || pick.state_words || '') : RESULT_WORDS.noWords;
  return { state, words: join(words, state === 'none' && rs.some((r) => r.state === 'not_established') ? RESULT_WORDS.alsoUnknown : ''), at: s.run };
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
    const read = h.files_read ? `read the start of ${some(h.files_read, 'file', 'files')} in ${some(h.folders, 'folder', 'folders')}` : '';
    return { state: h.stopped ? (read ? 'part' : 'cannot') : read ? 'found' : 'none', at: h.at || '',
      words: join(read || (h.stopped ? '' : RESULT_WORDS.noHeads), h.stopped ? RESULT_WORDS.stopped : '') };
  },
  contents: (v, s, plan) => {
    const d = v.discovery_contents || {};
    if (d.error) return { state: 'failed', words: d.error, at: '' };
    const at = d.at;
    const first = ((plan && plan.contents) || [])[0] || '';
    if (!at) return { ...NOT_RUN, words: /not looked at yet: (.*)$/.test(first) ? `${RESULT_WORDS.notRun} · ${first.match(/not looked at yet: (.*)$/)[1]}` : RESULT_WORDS.notRun };
    return { state: d.files === 0 ? 'none' : 'found', words: first.replace(/^kinds of content: /, ''), at };
  },
  hashes: (v) => {
    const h = (v.extensions || {}).hashing;
    if (!h || h.off) return NOT_RUN;
    const cov = h.coverage || {};
    // Files were there and none was hashed (unreadable, too large, a secret-looking name): that is not "found nothing".
    const passed = cov.files || ['unreadable', 'over_limit', 'secret_named', 'symlink', 'multipart_etag'].some((k) => h[`${k}_files`]);
    const none = (cov.files_hashed ?? h.hashed_files) === 0;
    return { state: none ? (passed ? 'cannot' : 'none') : cov.state === 'capped' ? 'part' : 'found', at: h.from_walk || (v.extensions || {}).surveyed_at || '',
      words: cov.state === 'capped' && cov.files != null ? RESULT_WORDS.hashesStopped(n(cov.files_hashed || 0), n(cov.files), cov.percent_bytes)
        : cov.words || `${some(h.hashed_files || 0, 'file', 'files')} hashed` };
  },
  // A run that measured nothing is not a result: it found nothing to look at, or it could not look.
  profile: (v) => ran(v.file_profiles, ({ counts: c }) => {
    if (!c || c.profiled) return null;
    return c.files ? { state: 'cannot', words: c.submitted ? RESULT_WORDS.sent(some(c.submitted, 'file', 'files')) : '' } : { state: 'none', words: RESULT_WORDS.noDataFiles };
  }),
  match: (v) => ran(v.class_match, (m) => {
    const cat = m.catalog || {};
    if (cat.available === false) return { state: 'cannot', words: cat.unavailable_reason || "Egeria's data classes could not be read" };
    if (m.matched || m.proposals) return null;
    if (m.columns === 0) return { state: 'none', words: RESULT_WORDS.noColumns };
    return m.matched === 0 ? { state: (m.verdicts || {}).no_match ? 'none' : 'cannot' } : null;
  }),
  narratives: (v) => ran(v.narrative_docs, ({ outcomes: o }) => {
    if (!o || o.read) return null;
    return ['too_large', 'not_a_plain_file', 'secret_name', 'binary'].some((k) => o[k]) ? { state: 'cannot' } : { state: 'none' };
  }),
};
OF.measure = OF.heads;
OF['hashes-beside'] = OF.hashes;

/** A stored run: `empty(run)` = { state, words? } when it measured nothing, else null. */
function ran(block, empty) {
  if (block && block.error) return { state: 'failed', words: block.error, at: '' };
  const run = block && block.run;
  if (!run) return NOT_RUN;
  const none = empty(run);
  return { state: none ? none.state : run.stale ? 'old' : 'found',
    words: join((none && none.words) || run.words || RESULT_WORDS.noWords, run.stale ? RESULT_WORDS.stale : ''), at: run.ran_at || run.run_id || '' };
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
