/** "Check for changes" (change_check.py): ask a resource's source whether it changed since RE last read it. It reads
 *  only: nothing is surveyed or imported. One resource is checked on its Resource Explorer Home card (start-view.js);
 *  this module is "Check all for changes" on a work list or an investigation: one queued check per member, then the
 *  summary, whose changed names open their resources. The same route and the same answers as the command line and a schedule. */
import { startChangeCheckBatch, getChangeCheck, listSubscriptions, createSubscription, setSubscriptionActive } from '/static/re-api.js';

export const CHECK_ID = 'change_check';
export const CHECK_WORDS = {
  one: 'Check for changes',
  oneHelp: 'Asks the source if it changed since the last survey or import. Surveys nothing.',
  checking: 'asking the source if it changed',
  all: 'Check all for changes',
  allHelp: 'Asks each resource’s source if it changed since it was last read. Surveys nothing.',
  queued: (n) => `Checking ${n} for changes…`,
  running: (words) => `Checking for changes: ${words}`,
  changedNames: (names, more) => `Changed: ${names.join(', ')}${more ? ` and ${more} more` : ''}.`,
  notRead: (n) => `${n} of a kind that cannot be checked.`,
  long: 'Some are still waiting. Each answer shows on the resource’s card in Resource Explorer Home.',
  already: 'These are being checked now.',
  failed: (why) => `Could not check for changes: ${why}`,
  answer: (when, words) => `Checked ${when}: ${words}`,
};
const NAMES_SHOWN = 5;
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

/** The finished batch in words. "4 changed, 10 unchanged, 1 could not tell. Changed: a, b, c and d." Pure. `name` draws
 *  one changed resource, `say` everything else. */
export function batchWords(batch, notRead = 0, name = (c) => c.slug, say = (w) => w) {
  const changed = (batch.checks || []).filter((c) => c.result === 'changed');
  const shown = changed.slice(0, NAMES_SHOWN).map(name);
  return [say(`${batch.words}.`),
    shown.length ? CHECK_WORDS.changedNames(shown, changed.length - shown.length) : '',
    notRead ? say(CHECK_WORDS.notRead(notRead)) : ''].filter(Boolean).join(' ');
}

/** A changed resource's name, opening it in the workbench (the page's own `?type=…&resource=…` link). */
const nameLink = (c) => `<a data-check-open="${esc(c.slug)}" class="text-accent-ink underline" href="?type=${
  encodeURIComponent(c.kind === 'database' ? 'db' : c.kind || 'repo')}&amp;resource=${encodeURIComponent(c.slug)}">${esc(c.slug)}</a>`;

/** The same words as HTML, each changed resource's name opening it. */
export const batchHtml = (batch, notRead = 0) => batchWords(batch, notRead, nameLink, esc);

/** Be told (Automate subscription) when a scheduled check finds a change. An analysis is subscribed to from its question
 *  row (app.js openNotifyDialog); a check answers no question, so it is subscribed to from its schedule, and the making
 *  of it lives here, not in the Automate pane. One per resource: one that was switched off is switched on again. */
export async function watchChecks(entityType, entitySlug) {
  const have = await listSubscriptions({ entityType, entitySlug, analysisId: CHECK_ID });
  if (!have.length) await createSubscription(entityType, entitySlug, CHECK_ID, CHECK_WORDS.one);
  else if (!have.some((x) => x.active)) await setSubscriptionActive(have[0].id, true);
}

const running = new Set();

/** Check every member of `{ workList }` or `{ investigation }`, saying each step through `say(words, { warn, html })`; `html`
 *  comes with the summary: the same words with each changed resource's name a link. One at
 *  a time per list: a second press while it runs says so. Resolves the finished batch, or null. */
export async function checkAll(target, say, { intervalMs = 2000, maxMs = 600000 } = {}) {
  const key = JSON.stringify(target);
  if (running.has(key)) { say(CHECK_WORDS.already); return null; }
  running.add(key);
  try {
    const started = await startChangeCheckBatch(target);
    // A member with an id has an answer already (a bound was spent): the summary counts it. One without is not read.
    const notRead = (started.not_checked || []).filter((c) => !c.id).length;
    say(CHECK_WORDS.queued(started.queued.length));
    const until = Date.now() + maxMs;
    if (!started.queued.length && (started.not_checked || []).length === notRead) { say(CHECK_WORDS.notRead(notRead)); return null; }
    for (;;) {
      const batch = await getChangeCheck(started.batch_id);
      const html = batchHtml(batch, notRead);
      if (!batch.counts.waiting) { say(batchWords(batch, notRead), { html }); return batch; }
      if (Date.now() >= until) {
        say(`${batchWords(batch, notRead)} ${CHECK_WORDS.long}`, { warn: true, html: `${html} ${esc(CHECK_WORDS.long)}` });
        return batch;
      }
      say(CHECK_WORDS.running(batch.words));
      await new Promise((r) => setTimeout(r, intervalMs));
    }
  } catch (e) {
    say(CHECK_WORDS.failed((e && e.message) || String(e)), { warn: true });
    return null;
  } finally {
    running.delete(key);
  }
}
