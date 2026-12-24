/* The stage-specific leading tabs, the plumbing that needs the app (Brief S0, DORMANT).
 *
 * The gate, ids and entries live in stage-tabs.js (a leaf). This file holds what needs `state`: the tab-label
 * counts, the running-commit line and its single writer. Nothing here moves a section. The leading tabs always
 * open on tab 1 (owner, 2026-10-11: no landing preference). */

import { state, esc, openCurate } from '/static/next/app.js';
import { stateEntry } from '/static/next/glyphs.js';
import { tabCounts } from '/static/next/stages/curate-counts.js';
import { stageTabsOn } from '/static/next/stages/stage-tabs.js';

/* ── labels ──────────────────────────────────────────────────────────── */

/** The counts a tab label appends: the cue is the glyph + a short word, the full sentence is the tooltip.
 *  Returns '' for a tab with no counts. `ctx` = { kind, view, plan } (state.curate.countCtx). */
export function tabCountsHtml(tabId, ctx) {
  const parts = tabCounts(tabId, ctx);
  if (!parts.length) return '';
  return ` <span data-tab-counts class="text-provenance text-ink-muted">${parts.map((p) => {
    const e = stateEntry(p.cue);
    return `<span data-cue="${esc(p.cue)}" data-count-state="${esc(p.state)}"><span class="font-glyph" aria-hidden="true">${e.glyph}</span> ${esc(p.word)}</span>`;
  }).join(' · ')}</span>`;
}

/* ── the running-commit line ─────────────────────────────────────────── */

/** A commit record (repo curation record or database catalogue commit record: an id and its steps) as the
 *  one-line shape. The WORDS come from the record's steps, never from a click. */
export function commitLineFromRecord(kind, rec) {
  if (!rec || !rec.id || !Array.isArray(rec.steps)) return null;
  const steps = rec.steps;
  const running = steps.find((s) => s.state === 'running');
  const failed = steps.filter((s) => s.state === 'failed');
  const done = steps.filter((s) => ['done', 'skipped', 'failed', 'needs read-back'].includes(s.state)).length;
  const finished = steps.length > 0 && done === steps.length;
  // 'needs read-back' (ruling 2026-10-25): Egeria accepted the archive, its read-back did not confirm it.
  const unread = rec.state === 'needs read-back' || steps.some((s) => s.state === 'needs read-back');
  return {
    kind, slug: String(rec.entity_slug || ''), id: String(rec.id),
    state: failed.length || rec.state === 'failed' ? 'failed' : unread ? 'needs read-back' : (finished || rec.state === 'done' ? 'published' : 'running'),
    step: running ? steps.indexOf(running) + 1 : Math.min(steps.length, done),
    steps: steps.length,
    started: rec.requested_at || '',
    finished: rec.finished_at || '',
    readBack: rec.read_back_at || (finished ? (rec.finished_at || '') : ''),
    reason: failed.length ? String(failed[0].reason || failed[0].error || rec.reason || '') : '',
  };
}

/** The line itself. Empty when there is no record. */
export function commitLineHtml(line) {
  if (!line) return '';
  const cue = line.state === 'failed' ? 'error' : line.state === 'published' ? 'measured' : line.state === 'needs read-back' ? 'archived' : 'running';
  const e = stateEntry(cue);
  const open = cue === 'measured' ? '<span class="text-state-ok"' : cue === 'error' ? '<span class="text-state-warn"' : '<span class="text-ink-muted"';
  const word = line.state === 'running' ? `step ${line.step} of ${line.steps} · running`
    : line.state === 'published' ? `published${line.readBack ? ` · read back ${String(line.readBack).slice(0, 10)}` : ''}`
      : line.state === 'needs read-back' ? 'needs read-back · do not press again · Refresh re-reads'
        : `failed${line.reason ? ` · ${line.reason}` : ''}`;
  return `<div data-curate-commit-line data-commit-line-state="${esc(line.state)}" class="mb-s3 text-caveat text-ink">${open} data-cue="${cue}"><span class="font-glyph" aria-hidden="true">${e.glyph}</span></span> Publish · commit ${esc(line.id.slice(0, 4))} · ${esc(word)} · <button type="button" data-curate-commit-goto="curate_contents" class="cursor-pointer bg-transparent p-0 text-accent-ink underline">Contents ›</button></div>`;
}

/** Make the line's "Contents ›" link switch tab. A property handler, so binding it twice (the rail's bind and
 *  setCommitLine's refresh) never doubles the click. */
export function bindCommitLine(root = globalThis.document) {
  root?.querySelectorAll?.('[data-curate-commit-goto]').forEach((b) => {
    b.onclick = () => openCurate({ tab: b.dataset.curateCommitGoto });
  });
}

/** A line belongs to the resource its record names: a database's line is never shown on, or written over by a poller
 *  into, another resource's page. */
const lineIsHere = (line) => !!line && line.kind === state.resourceType && (!line.slug || line.slug === state.selectedSlug);
export const currentCommitLine = () => {
  const line = state.curate && state.curate.commitLine;
  return lineIsHere(line) && (!state.curate.commitLineFor || state.curate.commitLineFor === state.selectedSlug) ? line : null;
};

/** Single writer: store the record's line and, when the rail is on screen, refresh the line under it.
 *  A no-op while the gate is off, so the existing pollers can call it unconditionally. */
export function setCommitLine(line) {
  if (!stageTabsOn(state.stage, state.resourceType) || state.stage !== 'curate') return false;
  state.curate = state.curate || {};
  if (line && !lineIsHere(line)) return false;
  state.curate.commitLine = line || null;
  state.curate.commitLineFor = line ? state.selectedSlug : '';
  const doc = globalThis.document;
  if (!doc) return true;
  const html = commitLineHtml(currentCommitLine());
  const old = doc.querySelector('[data-curate-commit-line]');
  if (old) {
    if (html) old.outerHTML = html; else old.remove();
  } else if (html) {
    doc.querySelector('[data-subtab-rail]')?.insertAdjacentHTML('afterend', html);
  }
  bindCommitLine(doc);
  return true;
}

/* ── the tab summary line (T71-6 S1) ─────────────────────────────────── */

/** Where each count's work is done: the section a count links to, per tab and kind. A count with no target here
 *  (a database's Structure "none yet") is words only. Every id is in stage-tabs.js TAB_OF_SECTION, so the link
 *  switches tab first when it has to. */
export const SUMMARY_TARGETS = {
  curate_contents: { repo: 'curate-sec-what-holds', db: 'curate-db-scope' },
  curate_structure: { repo: 'curate-sec-made-of', filesystem: 'curate-fs-review', db: 'curate-db-structure' },
};

/** Single writer for the parts of a tab's summary line that the bands own. Describe: the publish state and its press
 *  (S2), and the counts its two folded lines say (tags, group, ratings, notes). Stores the part and repaints. */
export function setTabSummary(tab, part, value) {
  state.curate = state.curate || {};
  const s = (state.curate.summary = state.curate.summary || {});
  (s[tab] = s[tab] || {})[part] = value;
  paintTabSummaries();
}

/** A count from a band, in the states curate-counts.js uses: a number, 'failed' when the read did not arrive (never
 *  0), anything else while it is being read. */
const bandCount = (n, noun) => {
  if (typeof n === 'number') return { state: 'count', word: `${n} ${noun}`, cue: n === 0 ? 'measured_zero' : 'measured' };
  if (n === 'failed') return { state: 'failed', word: `${noun} not read`, cue: 'error' };
  return { state: 'reading', word: 'reading', cue: 'running' };
};

/** What a tab's summary line says: { state, counts: [{ word, cue, state, target }] }. At most three counts, each
 *  with the section it links to when it is a real count. Pure apart from reading `state.curate`. */
export function tabSummaryParts(tabId, ctx) {
  const kind = (ctx || {}).kind;
  const mine = (state.curate && state.curate.summary && state.curate.summary[tabId]) || {};
  const targets = SUMMARY_TARGETS[tabId] || {};
  // Describe (S2) carries no counts: its line is the publish state and the one press; what Findable and What people
  // say hold is on their own folded lines.
  let counts = tabId === 'curate_describe' ? [] : tabCounts(tabId, ctx).map((c) => ({ ...c, target: targets[kind] }));
  // A read count links to where it is done. A zero is words, not a link to an empty section ("none to review").
  const links = (c) => c.state === 'count' && c.target && c.cue !== 'measured_zero';
  counts = counts.slice(0, 3).map((c) => (links(c) ? c : { ...c, target: '' }));
  let words = mine.state || '';
  const l = tabId === 'curate_contents' ? currentCommitLine() : null;
  if (l) {
    words = l.state === 'running' ? `publishing · step ${l.step} of ${l.steps}` : l.state;
  }
  const describe = tabId === 'curate_describe';
  const press = describe && mine.press ? { ...mine.press, disabled: !!mine.press.disabled || !!mine.busy } : null;
  return { state: words, counts, press,
    // S3 (a repository): what the one press sends, and how its last sequence went.
    goes: describe ? goesWords(mine) : '', sequence: describe ? (mine.sequence || '') : '' };
}

/** T71-6 S3: what a repository's one Publish sends, from the parts each band set: the report, the commit's items
 *  (Contents) and the architecture (Structure). Empty when no band has said (a database or a file system). */
export function goesWords(mine) {
  const parts = [mine.goes_report, mine.goes_commit, mine.goes_architecture].filter(Boolean);
  return parts.length ? `sends ${parts.join(', ')}` : '';
}

/** The line: the state, then the counts, each count a link to where it is done. */
export function tabSummaryHtml(tabId, ctx) {
  const { state: words, counts, press, goes, sequence } = tabSummaryParts(tabId, ctx);
  const countHtml = counts.map((c) => {
    const e = stateEntry(c.cue);
    const glyph = `<span class="font-glyph" aria-hidden="true">${e.glyph}</span>`;
    return c.target
      ? `<button type="button" data-curate-summary-goto="${esc(c.target)}" data-summary-tab="${esc(tabId)}" data-count-state="${esc(c.state)}" class="cursor-pointer bg-transparent p-0 text-accent-ink underline">${glyph} ${esc(c.word)}</button>`
      : `<span data-summary-count data-count-state="${esc(c.state)}" class="text-ink-muted">${glyph} ${esc(c.word)}</span>`;
  });
  // S2: the publish press, on the line. It presses the band's own control (the same handler, the same request), which
  // stays in the band, hidden, so the band's wiring and its feedback words are unchanged.
  const pressHtml = press
    ? `<button type="button" data-summary-press="${esc(press.target)}" title="${esc(press.title || '')}"${press.disabled ? ' disabled' : ''} class="cursor-pointer rounded-sm border border-accent bg-transparent px-2 py-[1px] text-caveat text-accent-ink disabled:cursor-default disabled:opacity-60">${esc(press.label)}</button>`
    : '';
  const parts = [words ? `<span data-summary-state class="text-ink">${esc(words)}</span>` : '',
    sequence ? `<span data-summary-sequence class="text-ink">${esc(sequence)}</span>` : '',
    ...countHtml,
    goes ? `<span data-summary-goes class="text-ink-muted">${esc(goes)}</span>` : '',
    pressHtml].filter(Boolean);
  return parts.join(' <span class="text-ink-muted">·</span> ');
}

/** Paint every summary line on screen (one per Curate panel) and bind its links. `ctx` = the tab counts' inputs;
 *  omitted, the ones app.js last gave. */
export function paintTabSummaries(ctx = null, root = globalThis.document) {
  state.curate = state.curate || {};
  if (ctx) state.curate.summaryCtx = ctx;
  const use = ctx || state.curate.summaryCtx || { kind: state.resourceType };
  root?.querySelectorAll?.('[data-curate-tab-summary]').forEach((el) => {
    el.innerHTML = tabSummaryHtml(el.dataset.curateTabSummary, use);
    el.querySelectorAll('[data-curate-summary-goto]').forEach((b) => {
      b.onclick = () => openCurate({ tab: b.dataset.summaryTab, section: b.dataset.curateSummaryGoto });
    });
    el.querySelectorAll('[data-summary-press]').forEach((b) => {
      b.onclick = () => root.querySelector(`[data-curate-tab-panel] ${b.dataset.summaryPress}`)?.click();
    });
  });
  root?.querySelectorAll?.('[data-fold-line]').forEach((el) => { el.textContent = foldLineWords(el.dataset.foldLine); });
}

/** What a folded Describe band holds, in one line (S2): "2 tags · group Finance", "1 rating · 1 note". */
export function foldLineWords(name) {
  const mine = (state.curate && state.curate.summary && state.curate.summary.curate_describe) || {};
  const w = (n, one, many) => bandCount(n, n === 1 ? one : many).word;
  const read = (...ns) => ns.every((n) => typeof n === 'number' || n === 'failed');
  if (name === 'findable' && !read(mine.tags)) return '· reading…';
  if (name === 'people' && !read(mine.ratings, mine.notes)) return '· reading…';
  if (name === 'findable') {
    return `· ${w(mine.tags, 'tag', 'tags')}${mine.group !== undefined ? ` · ${mine.group ? `group ${mine.group}` : 'no group'}` : ''}`;
  }
  if (name === 'people') return `· ${w(mine.ratings, 'rating', 'ratings')} · ${w(mine.notes, 'note', 'notes')}`;
  return '';
}

/** The empty line a Curate panel opens on, painted by `paintTabSummaries`. */
export const tabSummarySlotHtml = (tabId) =>
  `<div data-curate-tab-summary="${tabId}" class="mb-s3 flex flex-wrap items-baseline gap-x-s2 text-caveat"></div>`;
