/** The one line for a repository whose own details point to another one, or that is archived (`project_moved.notice`): what
 *  was read, the link and one press. The page that draws it binds the press: `data-moved-add` holds the other address,
 *  `data-moved-open` the resource it already is.
 *
 * Pure: no DOM. */
import { esc } from '/static/next/app.js';

export const MOVED_WORDS = { add: 'Add it', open: 'Open it',
  addHelp: 'Opens the add form with that address filled in. Nothing is added until you import it, and this one stays.',
  openHelp: 'Opens that one, which is already here' };

export function movedLineHtml(m) {
  if (!m || !m.state) return '';
  if (m.state !== 'moved') return `<div data-moved="${esc(m.state)}" class="mt-s1 text-provenance text-ink-muted">${esc(m.words)}</div>`;
  const press = (attr, help, words) => `<button type="button" ${attr} title="${esc(help)}" class="cursor-pointer bg-transparent p-0 text-caveat text-accent-ink underline">${esc(words)}</button>`;
  return `<div data-moved="moved" class="mt-s1 break-words text-provenance text-ink">${esc(m.words)}
    <a href="${esc(m.url)}" target="_blank" rel="noopener noreferrer" class="break-words text-accent-ink underline">${esc(m.to)}</a>
    · ${m.slug ? press(`data-moved-open="${esc(m.slug)}"`, MOVED_WORDS.openHelp, MOVED_WORDS.open)
    : press(`data-moved-add="${esc(m.url)}"`, MOVED_WORDS.addHelp, MOVED_WORDS.add)}</div>`;
}
