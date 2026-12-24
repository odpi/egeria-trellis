/* A page shows new results when a run ends, wherever the run was started (W2c R1: "sometimes I seem to have to manually
 * refresh a page for it to reflect new results"). Each surface used to follow only the runs its own presses started.
 *
 * `watchRuns` reads the activity log, the one record every run writes, and says which runs have ENDED since the last read.
 * The page decides what to draw again. The first read of a scope is a baseline: it announces nothing.
 *
 * A LEAF module (no imports). */

const LIVE = new Set(['running', 'queued', 'pending', 'claimed', 'submitted']);
/** Operations that measure something. One of these may be written already ended (a run in another process). */
const MEASURES = new Set(['survey', 'analysis_run', 'analyze', 'scout', 'refresh', 'reindex', 'first_index']);
/** Writes to Egeria change no measured result, and their own page says how they ended. */
const WRITES = new Set(['publish', 'catalog']);
const word = (v) => String(v || '').toLowerCase();
const at = (v) => Date.parse(v || '') || 0;

/** The runs in `rows` that ended since the last read. `memo` ({ seen, newest }) is this scope's memory; empty = baseline.
 *  An ended row never seen before counts only when it measures something and is newer than all seen: a page load that
 *  logs its own work must never make the page load again. */
export function endedSince(memo, rows) {
  const first = !memo.seen;
  if (first) { memo.seen = new Map(); memo.newest = 0; }
  const out = [];
  for (const r of rows || []) {
    const was = memo.seen.get(r.id);
    const live = LIVE.has(word(r.status));
    if (!first && !live && !WRITES.has(word(r.operation))
        && (was === true || (was === undefined && at(r.ts) > memo.newest && MEASURES.has(word(r.operation))))) out.push(r);
    memo.seen.set(r.id, live);
  }
  memo.newest = Math.max(memo.newest, ...(rows || []).map((r) => at(r.ts)));
  memo.live = (rows || []).some((r) => LIVE.has(word(r.status)));
  return out;
}

/** Watch one scope at a time. `scope()` names what is on screen ('' = nothing to watch); a new name starts a new baseline.
 *  `read(scope)` returns activity rows; `onEnded(rows, scope)` draws. Reads every `liveMs` while a run is going, else every
 *  `idleMs`. While another run is still going, ended ones are held up to `holdMs`, so a chain of short steps redraws the page
 *  once and not at every step. Nothing is read while the tab is hidden; it is read at once when it is shown again. A failed read is tried again. */
export function watchRuns({ scope, read, onEnded, liveMs = 4000, idleMs = 15000, holdMs = 30000, doc = globalThis.document, alive = () => true }) {
  let memo = {}; let of = null; let held = []; let heldAt = 0; let timer = null; let stopped = false; let reading = false;
  const tick = async () => {
    if (stopped || reading) return;
    if (!alive()) { stop(); return; }
    const now = scope();
    if (now !== of) { of = now; memo = {}; held = []; }
    if (now && !doc?.hidden) {
      reading = true;
      try {
        const rows = await read(now);
        // The person may have moved on while it was read: that answer is about another resource.
        if (!stopped && Array.isArray(rows) && scope() === now) {
          const ended = endedSince(memo, rows);
          if (ended.length && !held.length) heldAt = Date.now();
          held.push(...ended);
          if (held.length && (!memo.live || Date.now() - heldAt >= holdMs)) { const out = held; held = []; await onEnded(out, now); }
        }
      } catch { /* tried again at the next tick */ }
      reading = false;
    }
    arm();
  };
  const arm = () => {
    if (stopped) return;
    clearTimeout(timer);
    timer = setTimeout(tick, memo.live ? liveMs : idleMs);
    timer?.unref?.();
  };
  const shown = () => { if (!doc.hidden) tick(); };
  function stop() { stopped = true; clearTimeout(timer); doc?.removeEventListener?.('visibilitychange', shown); }
  doc?.addEventListener?.('visibilitychange', shown);
  tick();
  return { stop, tick };
}

/** Is the person in the middle of something a redraw of `root` would lose: a field with the cursor in it, or one whose
 *  text differs from what the page put there? */
export function midEdit(root) {
  if (!root) return false;
  const active = root.ownerDocument.activeElement;
  if (active && root.contains(active) && (active.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(active.tagName))) return true;
  return [...root.querySelectorAll('textarea, input')].some((f) => (/^(checkbox|radio)$/.test(f.type)
    ? f.checked !== f.defaultChecked : !/^(button|submit|hidden)$/.test(f.type) && f.value !== f.defaultValue));
}

const foldKey = (d) => {
  const data = Object.entries(d.dataset).map(([k, v]) => `${k}=${v}`).sort().join('&');
  return data || (d.id ? `#${d.id}` : (d.querySelector('summary')?.textContent || '').replace(/[\d\s]+/g, ' ').trim());
};
/** Draw again and keep the person's place: the scroll, and the folds they had open or closed. `still()` false after the
 *  draw: they have gone elsewhere, and that page is left alone. */
export async function keepingPlace(root, draw, still = () => true) {
  const scroller = root.ownerDocument.scrollingElement;
  const tops = [[root, root.scrollTop], ...(scroller ? [[scroller, scroller.scrollTop]] : [])];
  const folds = new Map([...root.querySelectorAll('details')].map((d) => [foldKey(d), d.open]));
  await draw();
  if (!still()) return;
  root.querySelectorAll('details').forEach((d) => { const k = foldKey(d); if (k && folds.has(k)) d.open = folds.get(k); });
  tops.forEach(([el, top]) => { el.scrollTop = top; });
}

export const NEW_RESULTS_WORDS = 'New results are in.';
export const SHOW_THEM = 'Show them';
/** Instead of redrawing over someone's typing: one line at the top of the pane, and the press that redraws it. */
export function offerNewResults(root, draw) {
  if (root.querySelector('[data-new-results]')) return;
  const el = root.ownerDocument.createElement('div');
  el.dataset.newResults = '';
  el.setAttribute('role', 'status');
  el.className = 'mb-s2 text-caveat text-ink';
  el.innerHTML = `${NEW_RESULTS_WORDS} <button type="button" title="Reads this page again; anything typed here and not saved is lost" class="cursor-pointer bg-transparent p-0 text-accent-ink underline">${SHOW_THEM}</button>`;
  el.querySelector('button').addEventListener('click', () => { el.remove(); draw(); });
  root.prepend(el);
}
