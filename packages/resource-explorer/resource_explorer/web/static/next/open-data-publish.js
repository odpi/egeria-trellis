/* Publish and look-again for open data (OD4).
 *
 *  Look again   re-reads each dataset of the shortlist and its distributions (priced first) and says what changed
 *               on their side. The first look says it has no earlier list of distributions.
 *  Publish      writes one dataset to Egeria as the signed-in person and reads it back by GUID. The result is one plain
 *               line; every step (written, not written and why, or failed and why) is in a closed "Details" fold.
 */
import { openDataRefreshPrice, refreshOpenData, openDataPublishState, publishOpenData } from '/static/re-api.js';
import { esc } from '/static/next/app.js';
import { mountLicenseOffer } from '/static/next/open-data-license.js';

const errText = (e) => esc((e && (e.detail || e.message)) || String(e));

export function refreshRowsHtml(res) {
  return `<p class="mb-s2 text-answer text-ink tnum" data-od-refresh-summary>${res.changed} changed · ${res.unchanged} no change on their side · ${res.first_look} first look · ${res.could_not_refresh} could not be read</p>
    <ul class="m-0 list-none p-0">${res.rows.map((r) => `<li class="text-caveat text-ink" data-od-refresh="${esc(r.outcome)}">${esc(r.title)} · ${esc(r.words)}</li>`).join('')}</ul>`;
}

/** What each step is called on screen; the stored keys stay as they are. */
const STEP_NAME = { asset: 'asset', origin: 'publisher', scope: 'coverage', licence: 'license' };
const OUTCOME = { kept_as_property: 'kept as text', not_written: 'not recorded' };
const listed = (xs) => (xs.length < 2 ? xs.join('') : `${xs.slice(0, -1).join(', ')} and ${xs[xs.length - 1]}`);
const sentence = (t) => t.charAt(0).toUpperCase() + t.slice(1);

/** The result in one plain line, from the proof's own steps. A step that failed, or an asset that could not be read back, is
 *  said here first, never only in the fold. */
export function publishLine(p) {
  const steps = p.steps || [];
  const of = (name) => steps.find((s) => s.step === name) || {};
  const failed = steps.filter((s) => s.outcome === 'failed').map((s) => STEP_NAME[s.step] || s.step);
  const recorded = ['origin', 'scope'].filter((n) => ['written', 'updated'].includes(of(n).outcome)).map((n) => STEP_NAME[n]);
  const rb = p.read_back || {};
  const parts = [];
  if (failed.length) parts.push(`${listed(failed)} could not be recorded`);
  if (recorded.length) parts.push(`${listed(recorded)} recorded`);
  if (of('origin').outcome === 'not_written') parts.push('no publisher given by the source');
  if (of('scope').outcome === 'not_written') parts.push(rb.has_data_scope ? 'coverage left as it was' : 'no coverage given by the source');
  const license = { linked: 'license linked', kept_as_property: 'license kept as text', not_written: 'no license given by the source' }[of('licence').outcome];
  if (license) parts.push(license);
  const head = !rb.matched ? 'Sent to Egeria, but it could not be read back to check'
    : failed.length ? 'Published to Egeria in part' : p.reused ? 'Published to Egeria again' : 'Published to Egeria';
  return `${head}.${parts.length ? ` ${sentence(parts.join('; '))}.` : ''}`;
}

export function proofHtml(p, portalUrl = '') {
  if (!p) return '';
  const steps = (p.steps || []).map((s) => `<li class="text-caveat text-ink-muted [overflow-wrap:anywhere]" data-od-publish-step="${esc(s.outcome)}">${esc(STEP_NAME[s.step] || s.step)} · ${esc(OUTCOME[s.outcome] || s.outcome.replace(/_/g, ' '))} · ${esc(s.words)}</li>`).join('');
  const rb = p.read_back || {};
  const back = rb.matched ? `read back by GUID ${esc(p.guid)} · ${esc(rb.type_name)} ${esc(rb.qualified_name)}` : `not read back · ${esc(rb.why || 'no answer')}`;
  const link = portalUrl && rb.matched ? ` <a href="${esc(portalUrl)}" target="_blank" rel="noopener" class="text-accent-ink underline" data-od-publish-portal>Open in the Portal</a>` : '';
  return `<p class="m-0 max-w-[70ch] text-answer ${p.complete ? 'text-ink' : 'text-state-warn'}" data-od-publish-state="${p.complete ? 'complete' : 'incomplete'}">${esc(publishLine(p))}${link}</p>
    <details data-od-publish-details class="mt-[2px]"><summary class="cursor-pointer text-provenance text-accent-ink underline">Details</summary>
      <ul class="m-0 list-none p-0">${steps}<li class="text-caveat text-ink-muted [overflow-wrap:anywhere]" data-od-publish-read-back>${back}</li></ul></details>`;
}

/** Mount the look-again section for a work list into `host`. */
export async function mountRefresh(host, workList) {
  host.innerHTML = `<h5 class="m-0 mb-s2 mt-s4 text-caps uppercase tracking-caps text-ink-muted">Look again</h5>
    <p data-od-refresh-line class="mb-s2 text-caveat text-ink-muted tnum"></p>
    <button type="button" data-od-refresh-run class="mb-s3 cursor-pointer rounded-sm border border-rule-strong bg-transparent px-2 py-[2px] text-caveat text-ink hover:border-accent">Look again at the shortlist</button>
    <div data-od-refresh-result></div>`;
  const line = host.querySelector('[data-od-refresh-line]');
  const out = host.querySelector('[data-od-refresh-result]');
  try { line.textContent = `Look again: ${(await openDataRefreshPrice(workList)).line}`; } catch (e) { line.innerHTML = errText(e); }
  host.querySelector('[data-od-refresh-run]').addEventListener('click', async () => {
    out.textContent = 'looking…';
    try { out.innerHTML = refreshRowsHtml(await refreshOpenData(workList)); } catch (e) { out.innerHTML = `<p class="text-state-warn">${errText(e)}</p>`; }
  });
}

/** Mount the publish section for one dataset into `host`. */
export async function mountPublish(host, slug) {
  host.innerHTML = `<h5 class="m-0 mb-s2 mt-s4 text-caps uppercase tracking-caps text-ink-muted">Publish to Egeria</h5>
    <p data-od-publish-line class="mb-s2 text-caveat text-ink-muted tnum"></p>
    <button type="button" data-od-publish-run class="mb-s3 cursor-pointer rounded-sm border border-rule-strong bg-transparent px-2 py-[2px] text-caveat text-ink hover:border-accent">Publish this dataset</button>
    <div data-od-publish-result></div>`;
  const line = host.querySelector('[data-od-publish-line]');
  const out = host.querySelector('[data-od-publish-result]');
  try {
    const st = await openDataPublishState(slug);
    line.textContent = `Publish: ${st.price.line}`;
    out.innerHTML = st.proof ? proofHtml(st.proof, st.portal_url) : `<p class="m-0 text-caveat text-ink-muted">${esc(st.words)}</p>`;
  } catch (e) { line.innerHTML = errText(e); }
  host.querySelector('[data-od-publish-run]').addEventListener('click', async () => {
    out.textContent = 'publishing…';
    try {
      const res = await publishOpenData(slug);
      out.innerHTML = proofHtml(res, res.portal_url);
      mountLicenseOffer(out, slug, res.license_offer, (proof, portalUrl) => { out.innerHTML = proofHtml(proof, portalUrl); });
    } catch (e) { out.innerHTML = `<p class="text-state-warn">${errText(e)}</p>`; }
  });
}
