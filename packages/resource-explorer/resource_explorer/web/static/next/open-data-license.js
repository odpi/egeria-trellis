/* After a publish that left the license as text: ask whether to add it to Egeria as a license type.
 *
 * Nothing is added without "Yes, add it". The form shows what the new license type would carry: its name, the address of
 * the license's text (and who gave that address), and the terms as stated. A license type Egeria already holds under
 * another name is shown, with "Use this one", instead of quietly making a second. "No" leaves today's result; publishing
 * again asks again. */
import { addOpenDataLicenseType } from '/static/re-api.js';
import { esc } from '/static/next/app.js';

/** The address when it can be opened (http or https), else ''. */
export function openable(address) {
  try {
    const u = new URL(String(address || '').trim());
    return u.protocol === 'http:' || u.protocol === 'https:' ? u.href : '';
  } catch { return ''; }
}

const openLink = (address) => (openable(address)
  ? `<a data-od-license-open href="${esc(openable(address))}" target="_blank" rel="noopener noreferrer" class="text-accent-ink underline">open</a>` : '');

export function licenseOfferHtml(o) {
  const near = o.near.length
    ? `<p class="mb-s1 text-caveat text-ink">Egeria already has ${o.near.length === 1 ? 'a similar license type' : 'similar license types'}:</p>
       <ul class="m-0 mb-s2 list-none p-0">${o.near.map((n) => `<li class="mb-s1 text-caveat text-ink" data-od-license-near="${esc(n.guid)}">${esc(n.name)} · ${esc(n.why)}${
    n.address ? ` · ${esc(n.address)} ${openLink(n.address)}` : ' · it has no address'} <button type="button" data-od-license-use="${esc(n.guid)}" class="cursor-pointer rounded-sm border border-rule-strong bg-transparent px-2 py-[2px] text-caveat text-ink hover:border-accent">Use this one</button></li>`).join('')}</ul>` : '';
  return `<div data-od-license-offer class="mt-s3 max-w-[70ch]">
    <p class="mb-s2 text-answer text-ink">Egeria has no license type for ${esc(o.question_name)}. Add it?</p>
    ${near}${o.near_words ? `<p class="mb-s2 text-caveat text-state-warn">${esc(o.near_words)}</p>` : ''}
    <label class="mb-s2 block text-caveat text-ink-muted">Name${o.needs_name ? ' (the source gives only an address: type a readable name)' : ''}
      <input data-od-license-name type="text" maxlength="200" value="${esc(o.name)}" class="w-full rounded-sm border border-rule-strong bg-transparent px-2 py-[2px] text-caveat text-ink"></label>
    <label class="block text-caveat text-ink-muted">Address of the license's text
      <input data-od-license-address type="url" value="${esc(o.address)}" class="w-full rounded-sm border border-rule-strong bg-transparent px-2 py-[2px] text-caveat text-ink"></label>
    <p class="mb-s2 text-caveat text-ink-muted"><span data-od-license-from>${esc(o.address_words)}</span> <span data-od-license-link>${openLink(o.address)}</span></p>
    ${o.terms ? `<p class="mb-s2 text-caveat text-ink-muted" data-od-license-terms>Terms as stated: ${esc(o.terms)}</p>` : ''}
    <button type="button" data-od-license-yes class="cursor-pointer rounded-sm border border-rule-strong bg-transparent px-2 py-[2px] text-caveat text-ink hover:border-accent">Yes, add it</button>
    <button type="button" data-od-license-no class="cursor-pointer rounded-sm border border-rule-strong bg-transparent px-2 py-[2px] text-caveat text-ink hover:border-accent">No, keep it as text</button>
    <p data-od-license-said role="status" class="mt-s2 text-caveat text-ink"></p>
  </div>`;
}

/** Ask below the publish result in `host`. `onProof` redraws that result with the new license line. */
export function mountLicenseOffer(host, slug, offer, onProof) {
  if (!offer) return;
  host.insertAdjacentHTML('beforeend', licenseOfferHtml(offer));
  const box = host.querySelector('[data-od-license-offer]');
  const q = (name) => box.querySelector(`[data-od-license-${name}]`);
  const say = (words) => { q('said').textContent = words; };
  const address = q('address');
  address.addEventListener('input', () => {
    const typed = address.value.trim();
    q('link').innerHTML = openLink(typed);
    q('from').textContent = typed === offer.address ? offer.address_words : typed ? 'entered by you' : 'no address will be recorded';
  });
  const send = async (body) => {
    const buttons = [...box.querySelectorAll('button')];
    buttons.forEach((b) => { b.disabled = true; });
    say(body.use ? 'linking…' : 'adding…');
    try {
      const res = await addOpenDataLicenseType(slug, body);
      if (res.license_offer) {            // a similar one appeared since we asked: show it, keep what was typed
        const typed = { name: q('name').value, address: address.value };
        box.remove();
        mountLicenseOffer(host, slug, res.license_offer, onProof);
        const again = host.querySelector('[data-od-license-offer]');
        again.querySelector('[data-od-license-name]').value = typed.name;
        const field = again.querySelector('[data-od-license-address]');
        field.value = typed.address;
        field.dispatchEvent(new field.ownerDocument.defaultView.Event('input'));
        again.querySelector('[data-od-license-said]').textContent = res.words;
        return;
      }
      if (!res.proof) { say(res.words); return; }
      onProof(res.proof, res.portal_url);
      if (!res.linked) host.insertAdjacentHTML('beforeend', `<p role="status" data-od-license-not-linked class="mt-s2 text-caveat text-state-warn">${esc(res.words)}</p>`);
    } catch (e) {
      say((e && (e.detail || e.message)) || String(e));
      buttons.forEach((b) => { b.disabled = false; });
    }
  };
  box.querySelectorAll('[data-od-license-use]').forEach((b) => b.addEventListener('click', () => send({ use: b.dataset.odLicenseUse, compared_name: offer.compared_name })));
  q('no').addEventListener('click', () => box.remove());
  q('yes').addEventListener('click', () => {
    const name = q('name').value.trim();
    if (!name) { say('Type a readable name first.'); q('name').focus(); return; }
    if (address.value.trim() && !openable(address.value)) { say('The address must start with http:// or https://.'); address.focus(); return; }
    send({ name, address: address.value.trim(), seen: offer.near.map((n) => n.guid) });
  });
}
