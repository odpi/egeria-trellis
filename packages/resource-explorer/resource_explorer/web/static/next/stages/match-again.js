/** The link beside "run the data-class match again": it opens the match's own row, on the database's Analysis stage. The
 *  same words come from the review rows, the list of what Publish sends and a Publish's own steps (db_review.MATCH_AGAIN),
 *  so the link is one thing with one listener, whichever of them is redrawn. */
import { state } from '/static/next/app.js';

const SAID = 'run the data-class match again';

async function open(ev) {
  const b = ev.target && ev.target.closest && ev.target.closest('[data-match-again]');
  if (!b) return;
  const { openFromStart } = await import('/static/next/app.js');
  openFromStart({ type: 'db', resource: state.selectedSlug, stage: 'analysis', tab: 'survey', section: 'match-run' });
}

const listening = new WeakSet();
/** The link, when `words` say to run the match again; '' otherwise. */
export function matchAgainHtml(words) {
  if (!String(words || '').includes(SAID)) return '';
  if (!listening.has(document)) { listening.add(document); document.addEventListener('click', open); }
  return ' <button type="button" data-match-again class="cursor-pointer bg-transparent p-0 text-provenance text-accent-ink underline">open the match ›</button>';
}
