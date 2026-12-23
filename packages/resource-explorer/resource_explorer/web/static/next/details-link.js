/* The word a person presses to open a fold ("details", "why"): one look everywhere, the page's link style, so it reads as
 * something to press. Keyboard focus is the page's own ring (`:focus-visible` in index.html). */
import { esc } from '/static/next/app.js';

export const detailsLink = (word = 'details') => `<summary class="inline cursor-pointer text-accent-ink underline">${esc(word)}</summary>`;
