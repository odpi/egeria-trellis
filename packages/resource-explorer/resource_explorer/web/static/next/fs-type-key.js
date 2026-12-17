/** Type an S3 file system's key in again, on its card beside "Check again".
 *
 *  The server tries the key against the registered bucket before it stores it, so this only asks and shows the answer. The
 *  secret and the session token live in their inputs and nowhere else, and both are emptied after every attempt. The form
 *  is one element the card keeps: a card redrawn while a run is followed puts the same form back, with what was typed. */
import { esc } from '/static/next/app.js';
import { putFilesystemStoredKey } from '/static/re-api.js';

export const TYPE_KEY_WORDS = {
  press: 'Type the key again',
  help: 'Puts a new key in place of the stored one. It is tried against this bucket first; if it fails, nothing changes.',
  save: 'Check and store',
  saving: 'Checking, then storing…',
  note: 'The key is tried against this bucket first. If it fails, nothing changes.',
  both: 'give both the access key id and the secret access key',
  open: (name) => `Open ${name}`,
};

/** The press for the card: `offer` is the server's {can_press, refusal, owner}. Another file system's key is typed in there. */
export function typeKeyPressHtml(offer, busy) {
  const on = !!offer.can_press && !busy;
  const why = offer.can_press ? '' : `<span data-fs-key-why class="text-provenance text-ink-muted">${esc(offer.refusal || '')}</span>`;
  if (offer.owner) {
    return `${why}<button type="button" data-fs-key-owner="${esc(offer.owner.slug)}" class="cursor-pointer bg-transparent p-0 text-caveat text-accent-ink underline">${esc(TYPE_KEY_WORDS.open(offer.owner.name))}</button>`;
  }
  return `<button type="button" data-fs-key-open ${on ? '' : 'disabled'} title="${esc(offer.can_press ? TYPE_KEY_WORDS.help : offer.refusal || '')}"
    class="shrink-0 cursor-pointer rounded-sm border ${on ? 'border-accent text-accent-ink' : 'border-rule-strong text-ink-muted'} bg-transparent px-2 py-[2px] text-caveat disabled:cursor-default">${esc(TYPE_KEY_WORDS.press)}</button>${why}`;
}

/** The form, as an element to put in the card. `onStored(answer)` runs after the key is stored; `onClose()` on Cancel. */
export function typeKeyForm(doc, slug, { onStored, onClose }) {
  const W = TYPE_KEY_WORDS;
  const box = doc.createElement('div');
  const field = (name, type, label) => `<input data-key-${name} type="${type}" autocomplete="off" placeholder="${label}" aria-label="${label}"
        class="rounded-sm border border-rule bg-transparent px-2 py-[3px] text-caveat text-ink">`;
  box.innerHTML = `<div data-fs-key-form class="mt-s2 text-caveat text-ink">
    <p class="mb-s2 max-w-[70ch] text-ink-muted">${esc(W.note)}</p>
    <div class="flex flex-wrap items-center gap-s2">
      ${field('id', 'text', 'access key id')}
      ${field('secret', 'password', 'secret access key')}
      ${field('token', 'password', 'session token (optional)')}
      <button type="button" data-key-save
        class="cursor-pointer rounded-sm border border-accent bg-transparent px-s3 py-[3px] text-caveat text-accent-ink">${esc(W.save)}</button>
      <button type="button" data-key-cancel class="cursor-pointer bg-transparent text-ink underline disabled:cursor-default">Cancel</button>
    </div>
    <div data-key-result class="mt-s2"></div>
  </div>`;
  const at = (name) => box.querySelector(`[data-key-${name}]`);
  const [id, secret, token, save, cancel, result] = ['id', 'secret', 'token', 'save', 'cancel', 'result'].map(at);
  const empty = () => { secret.value = ''; token.value = ''; };
  const fail = (why) => { result.innerHTML = `<span data-key-error class="text-state-warn">${esc(why)}</span>`; };
  cancel.addEventListener('click', () => { empty(); id.value = ''; onClose(); });
  save.addEventListener('click', async () => {
    if (save.disabled) return;                          // a pressed control ignores a second press
    const typed = { access_key_id: id.value.trim(), secret_access_key: secret.value.trim(), session_token: token.value.trim() };
    if (!typed.access_key_id || !typed.secret_access_key) { fail(`not stored · ${W.both}`); return; }
    save.disabled = cancel.disabled = true;             // the attempt can't be stopped, so Cancel is off until it ends
    save.textContent = W.saving;
    result.innerHTML = '';
    let stored = null;
    try {
      stored = await putFilesystemStoredKey(slug, typed);
    } catch (e) {
      fail((e && e.message) || String(e));
    } finally {
      empty();
      save.disabled = cancel.disabled = false;
      save.textContent = W.save;
    }
    if (stored) { id.value = ''; await onStored(stored); }
  });
  return box;
}
