/* The shortlist panel (OD2): scout a work list of open data, state what you need, and winnow.
 *
 *  Scout   re-reads every dataset of the work list from its portal, one call each; the price line is shown first.
 *  Winnow  compares each dataset with the request (license, format, size, period, place) on the stored columns.
 *          The verdict says why, by dimension. Only a stated mismatch rules a row out, and it stays listed. "In part" and
 *          "could not check" each have their own words, and neither rules a row out.
 */
import { openDataScoutPrice, scoutOpenData, fitOpenData } from '/static/re-api.js';
import { esc, state as appState } from '/static/next/app.js';
import { watchTables } from '/static/trellis-ui/colresize.js';
import { mountProfile } from '/static/next/open-data-profile.js';
import { mountRefresh } from '/static/next/open-data-publish.js';

const errText = (e) => esc((e && (e.detail || e.message)) || String(e));
const CUE = { fits: '✓', fits_in_part: '◐', does_not_fit: '✗', could_not_check: '?', not_stated: '–' };

/** A text box that shows its whole value: as wide as what is typed in it, up to the row (a browser without `field-sizing`
 *  keeps the minimum width). */
export const GROWS = 'field-sizing:content;max-width:100%;';

export function fitCellHtml(c) {
  return `<td class="py-s2 pr-s3 text-caveat align-top" title="${esc(c.words)}"><span class="font-glyph">${CUE[c.status] || '?'}</span> <span class="text-ink-muted">${esc(c.words)}</span></td>`;
}

const DIMENSIONS = ['license', 'format', 'size', 'period', 'place'];
const count = (n, one, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;
const cellsWith = (r, status) => DIMENSIONS.filter((k) => r.cells[k].status === status);

/** The verdict in words that say why, from the row's own cells. The server's verdict (`passes`, `open`, `dropped`) is unchanged:
 *  a row that fits only in part, or could not be checked, is still open, never a pass and never a drop. */
export function verdictWords(r) {
  const failed = cellsWith(r, 'does_not_fit');
  if (failed.length) return `doesn't fit: ${failed.map((k) => `${k}, ${r.cells[k].words}`).join('; ')}`;
  const part = cellsWith(r, 'fits_in_part');
  const unread = cellsWith(r, 'could_not_check');
  const said = [part.length ? `fits in part: ${part.join(', ')}` : '', unread.length ? `could not check: ${unread.join(', ')}` : ''].filter(Boolean);
  if (said.length) return said.join('; ');
  return cellsWith(r, 'fits').length ? 'fits what you stated' : 'no need stated to compare with';
}

/** The line above the table: every dataset is in exactly one of its groups, in the same words as the verdicts. */
export function winnowSummary(rows) {
  const group = (r) => (cellsWith(r, 'does_not_fit').length ? 'out' : cellsWith(r, 'could_not_check').length ? 'unread'
    : cellsWith(r, 'fits_in_part').length ? 'part' : cellsWith(r, 'fits').length ? 'fits' : 'none');
  const n = { fits: 0, part: 0, unread: 0, out: 0, none: 0 };
  rows.forEach((r) => { n[group(r)] += 1; });
  const why = DIMENSIONS.map((k) => [k, rows.filter((r) => r.cells[k].status === 'does_not_fit').map((r) => r.title)])
    .filter(([, titles]) => titles.length).map(([k, titles]) => `${k}: ${titles.join(', ')}`);
  const parts = [n.fits ? `${count(n.fits, 'fits', 'fit')} what you stated` : '', n.part ? `${count(n.part, 'fits', 'fit')} in part` : '',
    n.unread ? `${n.unread} could not be fully checked` : '', n.out ? `${count(n.out, "doesn't", "don't")} fit (${why.join('; ')})` : '',
    n.none ? 'no need stated to compare with' : ''].filter(Boolean);
  return `${count(rows.length, 'dataset')}${parts.length ? ` · ${parts.join(' · ')}` : ''}`;
}

export function winnowHtml(res) {
  return `<p data-od-winnow-summary class="mb-s2 text-answer text-ink tnum">${esc(winnowSummary(res.rows))}</p>
    <table class="w-full text-left" data-rc-id="od-winnow"><thead><tr class="border-b border-rule text-caps uppercase tracking-caps text-ink-muted">
      <th class="pb-s2 pr-s3 font-normal">Dataset</th><th class="pb-s2 pr-s3 font-normal">License</th><th class="pb-s2 pr-s3 font-normal">Format</th><th class="pb-s2 pr-s3 font-normal">Size</th>
      <th class="pb-s2 pr-s3 font-normal">Period</th><th class="pb-s2 pr-s3 font-normal">Place</th><th class="pb-s2 pr-s3 font-normal">Overlap</th><th class="pb-s2 pr-s3 font-normal">Verdict</th></tr></thead>
    <tbody>${res.rows.map((r) => `<tr class="border-b border-rule" data-od-fit="${esc(r.verdict)}">
      <td class="py-s2 pr-s3 text-caveat align-top">${esc(r.title)}</td>${DIMENSIONS.map((k) => fitCellHtml(r.cells[k])).join('')}
      <td class="py-s2 pr-s3 text-caveat align-top text-ink-muted">${esc(r.overlap.words)}</td>
      <td class="py-s2 pr-s3 text-caveat align-top">${esc(verdictWords(r))}</td></tr>`).join('')}</tbody></table>`;
}

export function requestFromForm(form) {
  const f = Object.fromEntries(new FormData(form).entries());
  const licence = {};
  if (f.need_commercial) licence.commercial = true;
  if (f.need_share_alike === '0') licence.share_alike = false;
  const mb = Number(f.max_mb);
  return { formats: f.formats || '', period: f.period || '', places: f.places || '', licence,
           max_size_bytes: Number.isFinite(mb) && mb > 0 ? String(Math.round(mb * 1e6)) : '' };
}

/** Mount the panel for one work list into `host`. */
export async function mountShortlist(host, workList) {
  host.innerHTML = `<h5 class="m-0 mb-s2 mt-s4 text-caps uppercase tracking-caps text-ink-muted">Shortlist · <span class="font-mono">${esc(workList)}</span></h5>
    <p data-od-scout-line class="mb-s2 text-caveat text-ink-muted tnum"></p>
    <button type="button" data-od-scout class="mb-s3 cursor-pointer rounded-sm border border-rule-strong bg-transparent px-2 py-[2px] text-caveat text-ink hover:border-accent">Scout</button>
    <span data-od-scout-state class="ml-s2 text-provenance text-ink-muted"></span>
    <h6 class="m-0 mb-s1 text-caveat font-semibold text-ink">What you need</h6>
    <form data-od-request class="mb-s3 flex flex-wrap items-end gap-[6px]">
      <label class="text-caveat text-ink-muted">Formats <input name="formats" placeholder="CSV, JSON" class="rounded-sm border border-rule-strong bg-transparent px-2 py-[2px] text-caveat text-ink" style="width:120px"></label>
      <label class="text-caveat text-ink-muted">Period <input name="period" placeholder="2019-2023" class="rounded-sm border border-rule-strong bg-transparent px-2 py-[2px] text-caveat text-ink" style="${GROWS}min-width:13ch"></label>
      <label class="text-caveat text-ink-muted">Places <input name="places" placeholder="France, Germany" class="rounded-sm border border-rule-strong bg-transparent px-2 py-[2px] text-caveat text-ink" style="${GROWS}min-width:26ch"></label>
      <label class="text-caveat text-ink-muted">Largest size (MB) <input name="max_mb" type="number" min="0" class="rounded-sm border border-rule-strong bg-transparent px-2 py-[2px] text-caveat text-ink" style="width:80px"></label>
      <label class="text-caveat text-ink-muted">License needs
        <select name="need_commercial" class="rounded-sm border border-rule-strong bg-transparent px-2 py-[2px] text-caveat text-ink"><option value="">commercial: not stated</option><option value="1">commercial use needed</option></select>
        <select name="need_share_alike" class="rounded-sm border border-rule-strong bg-transparent px-2 py-[2px] text-caveat text-ink"><option value="">share-alike: not stated</option><option value="0">no share-alike</option></select></label>
      <button type="submit" class="cursor-pointer rounded-sm border border-rule-strong bg-transparent px-2 py-[2px] text-caveat text-ink hover:border-accent">Winnow</button>
    </form>
    <div data-od-fit-result></div>
    <div data-od-profile></div>
    <div data-od-refresh></div>`;
  const line = host.querySelector('[data-od-scout-line]');
  const state = host.querySelector('[data-od-scout-state]');
  try { const p = await openDataScoutPrice(workList); line.textContent = `Scout: ${p.line}`; }
  catch (e) { line.innerHTML = errText(e); }
  host.querySelector('[data-od-scout]').addEventListener('click', async () => {
    state.textContent = 'scouting…';
    try {
      const r = await scoutOpenData(workList);
      state.textContent = `${r.scouted} scouted · ${r.could_not_scout} could not be scouted${r.rows.filter((o) => o.outcome !== 'scouted').map((o) => ` · ${o.title}: ${o.words}`).join('')}`;
    } catch (e) { state.innerHTML = errText(e); }
  });
  mountProfile(host.querySelector('[data-od-profile]'), workList);
  mountRefresh(host.querySelector('[data-od-refresh]'), workList);
  const form = host.querySelector('[data-od-request]');
  form.addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const out = host.querySelector('[data-od-fit-result]');
    out.textContent = 'Winnowing…';
    try { out.innerHTML = winnowHtml(await fitOpenData(workList, requestFromForm(form), appState.investigation || '')); watchTables(out); }
    catch (e) { out.innerHTML = `<p class="text-state-warn">${errText(e)}</p>`; }
  });
}
