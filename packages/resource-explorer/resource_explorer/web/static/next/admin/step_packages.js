/* Admin: the installed analytic steps, and each one left out with why -- read-only.
 *
 * One package that does not load no longer hides the others (step_packages.py); this pane is where a person sees which
 * one it was. "Not available" is not a result: nothing here says a step measured or found nothing. */
import { esc } from '/static/next/app.js';
import { getStepPackages } from '/static/re-api.js';

const KIND = { database: 'databases', filesystem: 'file systems', repo: 'repositories', open_data: 'open data' };
const kindWords = (t) => KIND[t] || t;

const section = (title, body) => `<div class="mt-s3 text-caps uppercase tracking-caps text-ink">${esc(title)}</div>${body}`;
const row = (attr, name, tail, why = '') => `<div ${attr} class="border-b border-rule py-s1">
  <span class="text-answer text-ink">${esc(name)}</span><span class="text-provenance text-ink-muted">${tail ? ` · ${esc(tail)}` : ''}</span>
  ${why ? `<div class="text-caveat text-state-warn">${esc(why)}</div>` : ''}</div>`;

export function stepPackagesHtml(data) {
  const { steps = [], left_out: gone = [], refused = [] } = data || {};
  return `<div class="max-w-[80ch]">
    <h3 class="m-0 mb-s1 font-heading text-name font-normal text-ink">Analytic steps</h3>
    <div class="mb-s2 text-provenance text-ink-muted">the steps that installed packages add to Resource Explorer · read-only · its built-in steps are not listed</div>
    ${gone.length ? section(`Not available · ${gone.length}`, gone.map((g) => row('data-step-left-out', g.entry_point,
      [g.package, g.version].filter(Boolean).join(' '), `could not be loaded: ${g.why}`)).join('')
      + '<div class="mt-s1 text-provenance text-ink-muted">Every other step is loaded. Fix or remove the package, then restart Resource Explorer.</div>')
    : '<div data-step-none-left-out class="text-caveat text-ink">Every installed package loaded.</div>'}
    ${refused.length ? section(`Not offered to Egeria · ${refused.length}`,
      refused.map((r) => row('data-step-refused', r.step, kindWords(r.entity_type), r.why)).join('')) : ''}
    ${section(`Loaded · ${steps.length}`, steps.length
      ? steps.map((s) => row('data-step-loaded', s.step, [s.version, (s.resource_types || []).map(kindWords).join(', ')].filter(Boolean).join(' · '))).join('')
      : `<div class="text-caveat text-ink-muted">${gone.length ? 'No added step could be loaded.' : 'No added steps are installed.'}</div>`)}
  </div>`;
}

export async function renderStepPackages(host) {
  host.innerHTML = '<div class="text-caveat text-ink-muted">Reading the steps…</div>';
  try {
    host.innerHTML = stepPackagesHtml(await getStepPackages());
  } catch (err) {
    host.innerHTML = `<div class="text-caveat text-state-warn">Could not read the steps: ${esc(err.message)}</div>`;
  }
}
