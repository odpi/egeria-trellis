/* Reach provenance, the lab flag and "Edit details…" (BRIEF-RE-REACH-PROVENANCE-2026-11-30 (a), (b), (d)).
 *
 * THE RULE THIS FILE KEEPS: a resource with nothing recorded gets ZERO header characters from here (#1140's rule for an
 * empty description). "not recorded" is said only in the edit dialog (the owner's ruling, POINT 1). Every value a
 * person typed is drawn as text (esc), never as markup.
 *
 * The words mirror `reach_provenance.reach_line` on the server. Host names only: the form refuses an address in
 * reach_host or in the copy's source before the press, and the server refuses it again.
 */
import { esc } from '/static/next/app.js';
import { editFilesystemDetails, editDatabaseDescription } from '/static/re-api.js';

export const LAB_WORDS = 'Lab: RE-led only; nothing is sent to Egeria';
/** The detected source's words: "Where the path comes from: on fileserver · SMB" (mount_source.Source.words). */
export const MOUNT_SOURCE_WORDS = (w) => `Where the path comes from: ${w}`;
export const NOT_RECORDED = 'not recorded';
export const REACH_MODES = ['local', 'copy', 'mount', 'object', 'remote_worker'];
export const MOUNT_KINDS = ['local', 'nfs4', 'smb', 'sshfs', 'other'];
export const DESCRIPTION_MAX = 2000;
const MODE_LABELS = { local: 'local disk', copy: 'a copy', mount: 'a mount', object: 'object store', remote_worker: 'a worker on another host' };

/** "How RE reaches this" in words, from the RECORDED mode only ('' when none is recorded). */
export function reachLineText(p) {
  const v = (k) => String((p && p[k]) || '').trim();
  const mode = v('reach_mode');
  if (!mode) return '';
  if (mode === 'local') return 'local disk';
  if (mode === 'copy') {
    let w = 'copy';
    if (v('copy_source')) w += ` of ${v('copy_source')}`;
    if (v('copied_at')) w += `, taken ${v('copied_at')}`;
    return w;
  }
  if (mode === 'mount') {
    let w = 'mounted';
    if (v('mount_kind')) w += ` over ${v('mount_kind')}`;
    if (v('reach_host')) w += ` from ${v('reach_host')}`;
    return w;
  }
  if (mode === 'object') return v('bucket') ? `object store ${v('bucket')}` : 'object store';
  if (mode === 'remote_worker') return v('reach_host') ? `read by a worker on ${v('reach_host')}` : 'read by a worker on another host';
  return '';
}

/** The header's reach line and lab line for a file system: '' when neither is recorded (zero bytes). */
export function reachHeaderHtml(p) {
  const line = reachLineText(p);
  let out = '';
  if (line) {
    out += `
    <div data-reach-line class="mt-s1 text-caveat text-ink-muted">How RE reaches this: ${esc(line)}</div>`;
  }
  // Detected, not typed (mount_source): where the path comes from now. Absent (zero bytes) until it is recorded.
  if (p && p.mount_source) {
    out += `
    <div data-mount-source-line class="mt-s1 text-caveat text-ink-muted">${esc(MOUNT_SOURCE_WORDS(p.mount_source))}</div>`;
  }
  if (p && p.lab_no_egeria) {
    out += `
    <div data-lab-line class="mt-s1 text-caveat text-accent-ink">${esc(LAB_WORDS)}</div>`;
  }
  return out;
}

const DOTTED = /^\d{1,3}(\.\d{1,3}){3}(\/\d{1,2})?$/;
const V6 = /^[0-9a-fA-F:.]+(\/\d{1,3})?$/;

function addressShaped(text) {
  let t = String(text || '').trim();
  if (!t) return false;
  if (t.startsWith('[')) t = t.slice(1, t.includes(']') ? t.indexOf(']') : undefined);
  t = t.split('%')[0];
  if (DOTTED.test(t)) return true;
  return V6.test(t) && (t.match(/:/g) || []).length >= 2;
}

/** An IPv4 or IPv6 literal (bracketed, with or without a zone id) or a CIDR: never a host name. `node-10` is a name. */
export function isIpLiteral(host) {
  const h = String(host || '').trim();
  if (!h) return false;
  if (addressShaped(h)) return true;
  return h.includes(':') && !h.startsWith('[');
}

/** Whether a copy's `host:path` puts an address where its host belongs (read the three ways the server does). */
export function copySourceNamesAnAddress(src) {
  const s = String(src || '').trim();
  if (!s) return false;
  if (s.startsWith('[')) return addressShaped(s);
  return [s.split(':')[0], s.split('/')[0].replace(/:+$/, '')].some(addressShaped);
}

/** The form's own refusal before the press ('' when it may be sent). */
export function detailsRefusal(fields) {
  if (fields.reach_host && isIpLiteral(fields.reach_host)) return 'reach host must be a host name, not an IP address or network';
  if (fields.copy_source && copySourceNamesAnAddress(fields.copy_source)) {
    return "the copy's source host must be a host name, not an IP address or network";
  }
  if ((fields.description || '').length > DESCRIPTION_MAX) return `a description is at most ${DESCRIPTION_MAX} characters`;
  return '';
}

function optionsHtml(values, current, labels = {}) {
  return values.map((v) => `<option value="${esc(v)}"${v === current ? ' selected' : ''}>${esc(labels[v] || v)}</option>`).join('');
}

/** The dialog, prefilled. `kind` is 'filesystem' (every field) or 'database' (the description only). */
export function editDetailsHtml(kind, p) {
  const v = (k) => String((p && p[k]) || '');
  const fsFields = kind !== 'filesystem' ? '' : `
      <label class="block">How RE reaches this
        <select data-ed="reach_mode" class="ml-s2 rounded-sm border border-rule bg-transparent px-2 py-[2px] text-caveat text-ink">
          <option value=""${v('reach_mode') ? '' : ' selected'}>${NOT_RECORDED}</option>${optionsHtml(REACH_MODES, v('reach_mode'), MODE_LABELS)}
        </select></label>
      <label class="block">Host <span class="text-ink-muted">(a name, never an address)</span>
        <input data-ed="reach_host" type="text" autocomplete="off" value="${esc(v('reach_host'))}"
          class="ml-s2 rounded-sm border border-rule bg-transparent px-2 py-[2px] text-caveat text-ink"></label>
      <label class="block" data-ed-when="mount"${v('reach_mode') === 'mount' ? '' : ' hidden'}>Mount kind
        <select data-ed="mount_kind" class="ml-s2 rounded-sm border border-rule bg-transparent px-2 py-[2px] text-caveat text-ink">
          <option value=""${v('mount_kind') ? '' : ' selected'}>${NOT_RECORDED}</option>${optionsHtml(MOUNT_KINDS, v('mount_kind'))}
        </select></label>
      <label class="block" data-ed-when="copy"${v('reach_mode') === 'copy' ? '' : ' hidden'}>Copied from <span class="text-ink-muted">(host:path)</span>
        <input data-ed="copy_source" type="text" autocomplete="off" value="${esc(v('copy_source'))}"
          class="ml-s2 rounded-sm border border-rule bg-transparent px-2 py-[2px] text-caveat text-ink"></label>
      <label class="block" data-ed-when="copy"${v('reach_mode') === 'copy' ? '' : ' hidden'}>Copied at <span class="text-ink-muted">(UTC)</span>
        <input data-ed="copied_at" type="text" autocomplete="off" value="${esc(v('copied_at'))}"
          class="ml-s2 rounded-sm border border-rule bg-transparent px-2 py-[2px] text-caveat text-ink"></label>
      <label class="block"><input data-ed="lab_no_egeria" type="checkbox"${p && p.lab_no_egeria ? ' checked' : ''}>
        ${esc(LAB_WORDS)}</label>
      <div class="text-provenance text-ink-muted">A survey of a copy or a mount says so, and labels what the copy or mount changes (owners, times). Nothing here is sent to Egeria.</div>`;
  return `
    <div data-edit-details="${esc(kind)}" class="flex flex-col gap-s2 text-caveat text-ink">
      <label class="block">Description
        <textarea data-ed="description" rows="3" maxlength="${DESCRIPTION_MAX}"
          class="mt-[2px] block w-full max-w-[70ch] rounded-sm border border-rule bg-transparent px-2 py-[3px] text-caveat text-ink">${esc(v('description'))}</textarea></label>${fsFields}
      <div class="flex items-baseline gap-s3">
        <button type="button" data-ed-save class="cursor-pointer rounded-sm border border-accent bg-transparent px-s3 py-[3px] text-caveat text-accent-ink">Save</button>
        <button type="button" data-ed-cancel class="cursor-pointer bg-transparent text-ink underline">Cancel</button>
        <span data-ed-result></span>
      </div>
    </div>`;
}

/** The keys whose value differs from the row (only those are sent). */
export function changedFields(host, p) {
  const out = {};
  host.querySelectorAll('[data-ed]').forEach((el) => {
    const key = el.dataset.ed;
    if (key === 'lab_no_egeria') {
      if (!!el.checked !== !!(p && p.lab_no_egeria)) out[key] = !!el.checked;
      return;
    }
    const val = key === 'description' ? el.value : el.value.trim();
    if (val !== String((p && p[key]) || '')) out[key] = val;
  });
  return out;
}

/** Wire the dialog. `onSaved(answer, sent)` redraws the page; `onCancel()` closes it. */
export function bindEditDetails(host, kind, slug, p, { onSaved = () => {}, onCancel = () => {} } = {}) {
  const box = host.querySelector('[data-edit-details]') || host;
  const result = box.querySelector('[data-ed-result]');
  const save = box.querySelector('[data-ed-save]');
  const mode = box.querySelector('[data-ed="reach_mode"]');
  if (mode) {
    mode.addEventListener('change', () => {
      box.querySelectorAll('[data-ed-when]').forEach((el) => { el.hidden = el.dataset.edWhen !== mode.value; });
    });
  }
  box.querySelector('[data-ed-cancel]').addEventListener('click', () => onCancel());
  save.addEventListener('click', async () => {
    if (save.disabled) return;
    const sent = changedFields(box, p);
    const refusal = detailsRefusal(sent);
    if (refusal) { result.innerHTML = `<span data-ed-error class="text-state-warn">not saved · ${esc(refusal)}</span>`; return; }
    if (!Object.keys(sent).length) { result.innerHTML = '<span data-ed-nothing class="text-ink-muted">nothing changed</span>'; return; }
    save.disabled = true;
    save.textContent = 'Saving…';
    try {
      const answer = kind === 'filesystem'
        ? await editFilesystemDetails(slug, sent)
        : await editDatabaseDescription(slug, sent.description ?? '');
      onSaved(answer, sent);
    } catch (err) {
      save.disabled = false;
      save.textContent = 'Save';
      result.innerHTML = `<span data-ed-error class="text-state-warn">not saved · ${
        err && err.status === 401 ? 'sign in to change this' : esc(err && err.message ? err.message : String(err))}</span>`;
    }
  });
}
