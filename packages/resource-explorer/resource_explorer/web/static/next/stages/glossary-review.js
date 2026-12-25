/* Glossary terms suggested for columns (Q-0087), on Curate for a database and a file system: each with the reasons it was
 * suggested, and Confirm | Reject. One at a time: there is no "confirm all", because a term with the right name can still
 * mean something else. Every word and state drawn is the server's review, re-read after each verdict and after a Publish.
 * A verdict is recorded here only; the page's one Publish writes to Egeria. */
import { getGlossaryReview, putGlossaryVerdict } from '/static/re-api.js';
import { state, esc, openCurate, openStageSurvey } from '/static/next/app.js';

const PAGE = 20;
const signedIn = () => !!(state.me && (state.me.user_id || state.me.username || state.me.egeria_user));
const day = (iso) => String(iso || '').replace('T', ' ').slice(0, 10);
const verdictWords = (v) => (v ? `${v.verdict === 'confirm' ? 'confirmed' : 'rejected'} by ${v.by} ${day(v.at)}` : '');

function rowHtml(it, canSign) {
  const half = (verdict, label) => {
    const on = !!it.verdict && it.verdict.verdict === verdict;
    return `<button type="button" data-glossary-verdict="${verdict}" data-glossary-key="${esc(it.key)}" aria-pressed="${on}"${
      canSign ? '' : ' disabled title="sign in to give a verdict — it needs an author"'}
    class="cursor-pointer rounded-sm border ${on ? 'border-accent text-accent-ink' : 'border-rule-strong text-ink'} bg-transparent px-2 py-[1px] text-caveat disabled:cursor-default disabled:border-rule disabled:text-ink-muted">${label}</button>`;
  };
  return `<div class="py-s1 text-caveat" data-glossary-item="${esc(it.key)}">
    <div class="flex flex-wrap items-baseline gap-x-s2"><span class="min-w-0 text-ink">${esc(it.path)} <span class="text-ink-muted">means</span> ${esc(it.term)}${
      it.glossary ? ` <span class="text-ink-muted">· ${esc(it.glossary)}</span>` : ''}</span>${it.already ? '' : half('confirm', 'Confirm') + half('reject', 'Reject')}
    <span class="text-provenance text-ink-muted">${esc(verdictWords(it.verdict))}</span>
    <span class="text-provenance text-ink-muted" data-glossary-egeria>${esc(it.egeria || '')}</span>
    <span class="text-provenance text-state-warn" data-glossary-feedback></span></div>
    <div class="text-provenance text-ink-muted" data-glossary-reasons>${esc((it.reasons || []).join(' · '))}</div></div>`;
}

const goneHtml = (it) => `<div class="py-[2px] text-caveat text-ink-muted" data-glossary-gone="${esc(it.key)}">${esc(it.path)} · ${esc(it.term)}
    <span class="text-provenance">· ${esc([it.words, verdictWords(it.verdict), it.egeria].filter(Boolean).join(' · '))}</span></div>`;

export function glossaryReviewHtml(r, shown = PAGE, canSign = false) {
  const items = r.items || [];
  const gone = r.gone || [];
  const rest = Math.max(0, items.length - shown);
  const counts = [`${r.confirmed || 0} confirmed`, `${r.rejected || 0} rejected`, `${r.to_review || 0} to review`,
    ...(r.already ? [`${r.already} already linked in Egeria`] : [])].join(' · ');
  return `<div class="text-caveat text-ink-muted" data-glossary-words>${esc(r.words || '')}</div>
    ${items.length ? `<div class="text-provenance text-ink-muted" data-glossary-counts>${esc(counts)}</div>
    <div class="text-provenance text-ink-muted">${esc(r.stays || '')}</div>` : ''}
    ${items.slice(0, shown).map((it) => rowHtml(it, canSign)).join('')}
    ${rest ? `<button type="button" data-glossary-more class="cursor-pointer bg-transparent p-0 text-caveat text-accent-ink underline">more (${rest})</button>` : ''}
    ${gone.length ? `<div class="mt-s1 text-provenance text-ink-muted">${gone.length} no longer suggested</div>${gone.map(goneHtml).join('')}` : ''}`;
}

/** What to do after confirming: this tab has no Save and no Publish, because a verdict is kept as it is pressed and the page's one
 *  Publish is on another tab. '' while nothing is confirmed or rejected. */
export function thenPublishHtml(r, kind) {
  if (!((r && r.confirmed) || (r && r.rejected))) return '';
  return `<div class="mt-s1 text-provenance text-ink" data-then-publish>Your choices are saved. To send what you confirmed to Egeria, <button type="button"
    data-goto-publish class="cursor-pointer bg-transparent p-0 text-accent-ink underline">go to Publish on ${kind === 'database' ? 'Contents' : 'Describe'} \u203a</button></div>`;
}
export const bindThenPublish = (root, kind) => root.querySelector('[data-goto-publish]')?.addEventListener('click', () =>
  openCurate({ tab: kind === 'database' ? 'curate_contents' : 'curate_describe' }));

/** Fill `slot` with the resource's suggested terms. `kind` is 'database' | 'filesystem'; `onCount` is told how many wait for a
 *  verdict after each read (null when they could not be read). It fails inside itself. */
export async function renderGlossaryReview(slot, kind, slug, { onCount = () => {} } = {}) {
  if (!slot) return;
  const doc = slot.ownerDocument;
  let review = null;
  let shown = PAGE;
  const left = () => slug !== state.selectedSlug;
  const draw = () => {
    slot.innerHTML = glossaryReviewHtml(review, shown, signedIn())
      + (review.state === 'not_run' ? `<button type="button" data-goto-run class="cursor-pointer bg-transparent p-0 text-caveat text-accent-ink underline">run Glossary Term Suggestions on Analysis \u203a</button>` : '')
      + thenPublishHtml(review, kind);
    bindThenPublish(slot, kind);
    slot.querySelector('[data-goto-run]')?.addEventListener('click', () => openStageSurvey('analysis'));
    slot.querySelector('[data-glossary-more]')?.addEventListener('click', () => { shown += PAGE; draw(); });
    slot.querySelectorAll('[data-glossary-verdict]').forEach((b) => b.addEventListener('click', () => press(b)));
  };
  const read = async () => {
    const got = await getGlossaryReview(kind, slug);
    if (left()) return false;
    review = got;
    onCount(review.to_review || 0);
    draw();
    return true;
  };
  const press = async (b) => {
    if (b.disabled || b.dataset.pending) return;                     // a second press is ignored
    b.dataset.pending = '1';
    const key = b.dataset.glossaryKey;
    const say = (words) => {
      const row = [...slot.querySelectorAll('[data-glossary-item]')].find((el) => el.dataset.glossaryItem === key);
      const at = row && row.querySelector('[data-glossary-feedback]');
      if (at) at.textContent = words;
    };
    try {
      await putGlossaryVerdict(kind, slug, key, b.dataset.glossaryVerdict);
    } catch (err) {
      delete b.dataset.pending;
      say(`not saved · ${err.message || 'the verdict was refused'}`);
      return;
    }
    doc.dispatchEvent(new CustomEvent('re:saved-items', { detail: { slug } }));
    try { await read(); } catch (err) { say(`saved · the list could not be read again: ${err.message || 'unreadable'}`); }
  };
  const onPublished = async (ev) => {
    if (!slot.isConnected) { doc.removeEventListener('re:published', onPublished); return; }
    if (!ev.detail || ev.detail.slug !== slug) return;
    try { await read(); } catch { /* the rows drawn stay; the Publish line says what happened */ }
  };
  doc.addEventListener('re:published', onPublished);
  try {
    await read();
  } catch (err) {
    if (left()) return;
    onCount(null);
    slot.innerHTML = `<div class="text-caveat text-state-warn">The suggested glossary terms could not be read: ${esc(err.message || 'unreadable')}</div>`;
  }
}
