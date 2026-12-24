/**
 * TR-71 T71-1: a file system's slow presses queued. The card posts `{queued: true}`; the run's own activity row says where it
 * is (queued, started, finished) in its own words, and this module turns that row into the ONE line the card shows and follows
 * it. No new number and no new control: the line is the run's words (rules C1-C3).
 *
 * The press answers `{status: 'started', activity_id, run_id}` when it was queued, or its ordinary synchronous answer when it
 * could not be queued here (the card then behaves as it always did).
 */
import { getActivityEntry, listActivity, noteFollowed } from '/static/re-api.js';

/** The presses the card flags `queued`: the card's `data-fs-act` ids. Check again, Publish and Read Egeria's reports are not.
 *  'stage-survey' and 'derive' are the chains (T71-1): ONE queued server run each, its steps in turn in the worker. */
export const QUEUED_PRESSES = ['survey', 'measure', 'profile', 'match-classes', 'suggest-terms', 'read-narratives', 'fingerprints', 'discovery-contents'];
export const CHAIN_PRESSES = ['stage-survey', 'derive', 'with-prerequisites'];
/** A press still 'queued' after this long was not taken by any worker (the server ends it with the same words on the next press). */
export const QUEUED_BOUND_MS = 10 * 60 * 1000;
export const QUEUE_WORDS = {
  unclaimed: 'not started: no worker took it within 10 minutes (the run queue may be off on this host). Nothing was done; press again.',
};

export const detailOf = (entry) => {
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
  return QUEUED_PRESSES.includes(id) || CHAIN_PRESSES.includes(id) ? id : '';
};

/** A chain run's place ({ press_id, stage, m, n, step }) from its own row, or null for any other row. */
export const chainRunOf = (entry) => {
  const c = detailOf(entry).chain_run;
  return c && typeof c === 'object' ? c : null;
};

/** The line for one entry, in the run's own words: "<press> · queued", "<press> · started HH:MM",
 *  "<press> · finished HH:MM · <outcome>" or "<press> · failed · <reason>". */
export function pressLineOf(entry) {
  if (!entry) return '';
  const parts = String(entry.summary || '').split(' · ');
  if (parts.length > 1 && parts[1].startsWith('by ')) parts.splice(1, 1);        // the row's "by <person>" is the log's, not the line's
  const d = detailOf(entry);
  const status = String(entry.status || '').toLowerCase();
  // A run the server lost (its process stopped: a restart) is said as that, never as finished (find-absence-as-answer).
  if (status === 'interrupted') return `${d.press || parts[0]} · did not finish · ${String(entry.summary || '')}`;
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
  noteFollowed(entryId);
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

/** T71-1: follow a chain run's own row (a stage's survey, Derive, a database's Start press) to its end. `onLine(words)`
 *  runs on every read with the row's words ("<Stage> survey · step 2 of 6: Permissions"). Resolves { entry, failed }:
 *  `failed` is each step that did not finish, in its own words, as the run recorded them; a run that ended without
 *  recording its steps (lost to a restart, or never taken) says that instead. Nothing here runs a step. */
export async function followChain(entryId, { onLine = () => {}, intervalMs = 1000 } = {}) {
  noteFollowed(entryId);
  const { entry, unclaimed } = await followPress(entryId, { onTick: (e) => onLine(pressLineOf(e)), intervalMs });
  if (unclaimed) return { entry, failed: [QUEUE_WORDS.unclaimed], unclaimed: true };
  const d = detailOf(entry);
  const status = String((entry && entry.status) || '').toLowerCase();
  if (d.stage === 'finished' && Array.isArray(d.failed)) return { entry, failed: d.failed, stepsRun: d.steps_run, stopped: !!d.stopped };
  if (status && !['ok', 'success', 'succeeded', 'done'].includes(status)) return { entry, failed: [pressLineOf(entry)] };
  return { entry, failed: [] };
}

/** This file system's Publish still running, whoever pressed it and from wherever, as its activity entry, or null. */
export async function findRunningPublish(slug) {
  const rows = await listActivity(20, { entityType: 'filesystem', entitySlug: slug, status: 'running' });
  return (Array.isArray(rows) ? rows : []).find((r) => detailOf(r).press_id === 'publish') || null;
}

/** The queued press still running for this file system (the person left and came back), as its activity entry, or null. */
export async function findRunningPress(slug) {
  const rows = await listActivity(20, { entityType: 'filesystem', entitySlug: slug, status: 'running' });
  return (Array.isArray(rows) ? rows : []).find((r) => pressIdOf(r)) || null;
}
