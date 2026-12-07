/**
 * TR-71 T71-1: a file system's slow presses queued. The card posts `{queued: true}`; the run's own activity row says where it
 * is (queued, started, finished) in its own words, and this module turns that row into the ONE line the card shows and follows
 * it. No new number and no new control: the line is the run's words (rules C1-C3).
 *
 * The press answers `{status: 'started', activity_id, run_id}` when it was queued, or its ordinary synchronous answer when it
 * could not be queued here (the card then behaves as it always did).
 */
import { getActivityEntry, listActivity } from '/static/re-api.js';

/** The presses the card flags `queued`: the card's `data-fs-act` ids. Check again, Publish, Read Egeria's reports and Derive are not. */
export const QUEUED_PRESSES = ['survey', 'measure', 'profile', 'match-classes', 'read-narratives', 'fingerprints'];
/** A press still 'queued' after this long was not taken by any worker (the server ends it with the same words on the next press). */
export const QUEUED_BOUND_MS = 10 * 60 * 1000;
export const QUEUE_WORDS = {
  unclaimed: 'not started: no worker took it within 10 minutes (the run queue may be off on this host). Nothing was done; press again.',
};

const detailOf = (entry) => {
  let d = entry && entry.detail;
  if (typeof d === 'string') { try { d = JSON.parse(d); } catch { d = null; } }
  return d && typeof d === 'object' ? d : {};
};
const hhmm = (iso) => {
  const t = Date.parse(iso || '');
  if (Number.isNaN(t)) return '';
  const d = new Date(t);
  return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;
};

/** The press an activity entry stands for ('survey', 'profile', ...), or ''. */
export const pressIdOf = (entry) => {
  const id = detailOf(entry).press_id || '';
  return QUEUED_PRESSES.includes(id) ? id : '';
};

/** The line for one entry, in the run's own words: "<press> · queued", "<press> · started HH:MM",
 *  "<press> · finished HH:MM · <outcome>" or "<press> · failed · <reason>". */
export function pressLineOf(entry) {
  if (!entry) return '';
  const parts = String(entry.summary || '').split(' · ');
  if (parts.length > 1 && parts[1].startsWith('by ')) parts.splice(1, 1);        // the row's "by <person>" is the log's, not the line's
  const d = detailOf(entry);
  const status = String(entry.status || '').toLowerCase();
  if (d.stage === 'finished' || (status && !['running', 'queued', 'pending', 'claimed', 'submitted'].includes(status))) {
    const [what, ...rest] = parts;
    const outcome = rest.join(' · ');
    if (status === 'error' || status === 'failed') return `${what} · failed · ${outcome}`;
    const at = hhmm(d.finished_at);
    return `${what} · finished${at ? ` ${at}` : ''}${outcome ? ` · ${outcome}` : ''}`;
  }
  return parts.join(' · ');
}

/** The one line, as the card draws it ('' draws nothing). */
export const pressLineHtml = (line, esc) => (line ? `<div data-fs-queued class="mt-[2px] text-provenance text-ink-muted">${esc(line)}</div>` : '');

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

/** Follow one queued press's activity entry until it ends. `onTick(entry)` runs on every read. Resolves `{ entry, unclaimed }`:
 *  `unclaimed` is true when the entry stayed 'queued' past the bound (the caller says the words and stops watching). A failed read
 *  is not a status: ask again at the same pace. */
export async function followPress(entryId, { onTick = () => {}, intervalMs = 1000, boundMs = QUEUED_BOUND_MS, now = Date.now } = {}) {
  const give = now() + 6 * 60 * 60 * 1000;
  let entry = null;
  for (;;) {
    try {
      entry = await getActivityEntry(entryId);
      onTick(entry);
      const status = String(entry.status || '').toLowerCase();
      if (status && !['running', 'queued', 'pending', 'claimed', 'submitted'].includes(status)) return { entry, unclaimed: false };
      const d = detailOf(entry);
      if (d.stage === 'queued' && Date.parse(d.queued_at || '') && now() - Date.parse(d.queued_at) > boundMs) return { entry, unclaimed: true };
    } catch (err) {
      if (err && err.status === 404) throw err;
    }
    if (now() >= give) return { entry, unclaimed: false };
    await sleep(intervalMs);
  }
}

/** The queued press still running for this file system (the person left and came back), as its activity entry, or null. */
export async function findRunningPress(slug) {
  const rows = await listActivity(20, { entityType: 'filesystem', entitySlug: slug, status: 'running' });
  return (Array.isArray(rows) ? rows : []).find((r) => pressIdOf(r)) || null;
}
