/* Curate's publish table (declared extensibility slice 1, PR 2; DESIGN-DECLARED-EXTENSIBILITY-RENDERING-CHAT-
 * CONFIDENCE.md §5, the owner's answer 3). On a database's "Describe and publish" tab, above the Publish band:
 *
 *   a row per declared measure: analysis, measure, value with unit, as-of, confidence form with its basis, scope,
 *   and "writes as" (the declared Egeria type, Egeria's general measure, or "kept in Resource Explorer only"); a
 *   Publish | Keep in RE selector on each row that can publish, saved at once as a signed choice; the state of the last
 *   publish, from proof rows.
 *
 * W2b part 5 (F-10): a row with no value says so in one line (`absence_short`), the whole reason behind "why"; a row that
 * cannot publish has no Publish press, and its reason is said once (`why_not_short`), never the value's reason again.
 *
 * Nothing here is written per analysis: every word comes from the server's `publish_table.build_rows`, which reads
 * the declarations. There is no press on this table: a database's one press is the commit on Contents, a file
 * system's is the folder survey's Publish; each carries the chosen rows inside RE's own survey report and reads each back. A row's "published" word comes from the proof row
 * that read-back leaves, never from a click. A row that cannot publish says why, and offers Keep in RE only.
 *
 * The owner's answers of 2026-10-28 (DECLARED-EXTENSIBILITY-SLICE1-PR2-PUBLISH-TABLE.md §4a): a measure already in
 * Egeria another way shows that route as its state (`r.elsewhere`) and offers Keep in RE only; a Publish choice lasts
 * across surveys, and its line says so (`r.choice.standing`).
 */
import { stateEntry } from '/static/next/glyphs.js';
import { shortGuid } from '/static/next/guid-label.js';
import { getPublishTable, setPublishChoice, getFilesystemReach, publishChosenMeasures, requestFilesystemFindingAction } from '/static/re-api.js';
import { state, esc, openCurate } from '/static/next/app.js';
import { fmtBytes } from '/static/next/stages/native-report.js';
import { enhanceTable } from '/static/trellis-ui/colresize.js';

/** The heading and the one sentence under it. */
export const TABLE_HEAD = 'Publish · declared measures';
export const NO_ROWS_WORDS = 'no analysis declares a measure for this resource yet';
export const NOT_READ_WORDS = 'the declared measures could not be read';
export const SIGN_IN_WORDS = 'sign in to choose — a choice needs an author';
/** W2b part 5 (F-10): the choice cell of a row that cannot publish (it has no Publish press), and the fold of a long reason. */
export const KEPT_WORDS = 'kept in Resource Explorer';
export const WHY_WORD = 'why';
/** C3: a file system's one publish of its chosen measures (the same call the Survey card's Publish makes). */
export const PUBLISH_CHOSEN = 'Publish chosen measures';
export const PUBLISH_CHOSEN_NONE = 'choose a measure to Publish first';
/** TR-87: "Request action" on a finding row: its own button and endpoint, apart from the Publish | Keep in RE choice. */
export const REQUEST_ACTION = 'Request action';
export const REQUEST_ACTION_TITLE = 'Files a Request For Action in Egeria for this finding, once';
export const REQUEST_ACTION_NOTE = 'A request goes to Egeria only when you press it; no finding files one by itself.';
/** What a request ended with, from the server's own answer (never from the click). */
export function requestActionWords(out) {
  if (out && out.nothing_new) return 'already requested · nothing new';
  return `requested · RFA ${shortGuid((out && out.annotation_guid) || '')}`;
}
const lastPress = new Map();                                   // slug -> the words the last press ended with, kept across redraws

/** What a publish press ended with, from its own answer (never from the click): one line. */
export function publishOutcomeWords(out) {
  if (!out) return 'not published · no answer';
  if (out.publish_refused) return `not published · ${out.publish_refused}`;
  if (out.publish_error) return `not published · ${out.publish_error}`;
  if (out.nothing_new) return out.words || 'already published · nothing new to send';
  if (out.published) {
    const dm = out.declared_measures && out.declared_measures.words;
    return `published${out.landed_words ? ` · ${out.landed_words}` : ''}${dm ? ` · ${dm}` : ''}`;
  }
  return `not published · ${out.not_published_why || 'nothing landed in Egeria'}`;
}

const whoAmI = () => (state.me && (state.me.user_id || state.me.username || state.me.egeria_user)) || '';

/** The published state's cue key (glyphs.js), by the server's `published.state`. */
const PUBLISHED_CUE = { published: 'measured', changed: 'partial', not_read_back: 'error', local: 'unrun' };

const cue = (stateKey, word, title = '') => {
  const e = stateEntry(stateKey);
  // The tone class is a literal in each branch (no class interpolation): ok, warn, or muted.
  const open = e.tone === 'text-state-ok' ? '<span class="text-state-ok"'
    : e.tone === 'text-state-warn' ? '<span class="text-state-warn"' : '<span class="text-ink-muted"';
  return `${open} data-cue="${esc(stateKey)}" title="${esc(title || e.word)}"><span class="font-glyph" aria-hidden="true">${e.glyph}</span> ${esc(word)}</span>`;
};

const when = (iso) => String(iso || '').slice(0, 16).replace('T', ' ');

/** Publish | Keep in RE, the pressed half marked. Publish is disabled when the row cannot publish (the reason is its
 *  title and the line under the row); both are disabled for someone not signed in. */
function selectorHtml(r, signedIn, entityType = 'database') {
  const chosen = (r.choice && r.choice.choice) || '';
  // The pressed half and the other are two literal class strings (no class interpolation, for the coverage check).
  const half = (choice, label, disabled, title) => `<button type="button" data-publish-choice="${choice}"
    aria-pressed="${chosen === choice ? 'true' : 'false'}" title="${esc(title)}"
    class="${chosen === choice
    ? 'cursor-pointer rounded-sm border border-accent bg-transparent px-2 py-[2px] text-caveat text-accent-ink disabled:cursor-default disabled:opacity-60'
    : 'cursor-pointer rounded-sm border border-rule-strong bg-transparent px-2 py-[2px] text-caveat text-ink hover:border-accent disabled:cursor-default disabled:opacity-60'}"${disabled ? ' disabled' : ''}>${label}</button>`;
  const press = entityType === 'filesystem' ? 'Publish chosen measures' : 'the commit on Contents';
  const pubTitle = r.publishable ? `Publish ${r.measure} with ${press}` : r.why_not;
  return `<span class="inline-flex gap-s1" role="group" aria-label="Publish or keep ${esc(r.measure)}">
    ${half('publish', 'Publish', !signedIn || !r.publishable, signedIn ? pubTitle : SIGN_IN_WORDS)}
    ${half('keep', 'Keep in RE', !signedIn, signedIn ? 'Keep this measure in Resource Explorer only' : SIGN_IN_WORDS)}</span>`;
}

/** Who chose, when; or "not chosen · stays in RE". */
function choiceLineHtml(r) {
  if (!r.choice) return '<span class="text-provenance text-ink-muted" data-choice-line>not chosen · stays in RE</span>';
  const word = r.choice.choice === 'publish' ? 'will publish' : 'kept in RE';
  const standing = r.choice.standing ? ` · <span data-choice-standing>${esc(r.choice.standing)}</span>` : '';
  return `<span class="text-provenance text-ink-muted" data-choice-line>${esc(word)} · ${esc(r.choice.by)} · ${esc(when(r.choice.at))}${standing}</span>`;
}

function valueHtml(r) {
  if (r.value === null || r.value === undefined) {
    // One line; a longer reason is on demand ("why"), never printed in full on every row.
    const full = r.absence_words || '';
    const line = r.absence_short || full;
    return `<span class="text-ink-muted" data-absence="${esc(r.absence || '')}">—</span>
      <span class="block max-w-[40ch] text-provenance text-ink-muted" data-absence-line>${esc(line)}</span>${full && full !== line
    ? `<details class="max-w-[40ch] text-provenance text-ink-muted" data-absence-why><summary class="cursor-pointer">${esc(WHY_WORD)}</summary><span class="block">${esc(full)}</span></details>` : ''}`;
  }
  // A size in bytes reads as every other size in RE does (native-report's fmtBytes), not as a raw count.
  const words = r.unit === 'bytes' && typeof r.value === 'number' ? fmtBytes(r.value) : r.value_words;
  // W2b G-4: a value from a partial comparison says how much it covered, so a capped zero never reads as a plain zero.
  return `<span class="tnum text-ink">${esc(words)}</span>${r.coverage
    ? `<span class="block max-w-[40ch] text-provenance text-state-warn" data-publish-coverage>${esc(r.coverage)}</span>` : ''}`;
}

function writesAsHtml(r) {
  const w = r.writes_as || {};
  // The words shown (`shown`: Egeria's general measure, or kept in Resource Explorer only), else the declared type.
  const muted = w.route === 'generic' || !r.publishable;
  return `<span data-writes-as="${esc(w.route || '')}" class="${muted ? 'text-ink-muted' : 'text-ink'}">${esc(w.shown || w.words || '')}</span>`;
}

function stateHtml(r) {
  // Already in Egeria another way: that route is the row's state, whatever this table has sent before.
  if (r.elsewhere) {
    return `<span data-published="elsewhere" data-elsewhere="${esc(r.elsewhere.route)}">${cue('measured', r.elsewhere.words)}</span>`;
  }
  const p = r.published || { state: 'local', words: 'local · not published' };
  return `<span data-published="${esc(p.state)}">${cue(PUBLISHED_CUE[p.state] || 'unrun', p.words, p.why || '')}</span>`;
}

/** The second date. A stored record was measured at a time; a derivation is recomputed on every read, so it says what
 *  it was derived from, never a measurement time of its own. */
function measuredHtml(r) {
  if (r.derived) {
    const words = r.measured_at ? `derived on read from the survey of ${esc(when(r.measured_at))}`
      : 'derived on read; the survey it read is not recorded';
    return `<span class="block text-provenance text-ink-muted" data-derived-from>${words}</span>`;
  }
  // S8g A5: the same day as the as-of is said once (it printed as the date, then again as "measured <date>").
  if (!r.measured_at || (r.as_of && when(r.measured_at) === when(r.as_of))) return '';
  return `<span class="block text-provenance text-ink-muted" data-measured-at>measured ${esc(when(r.measured_at))}</span>`;
}

/** The finding's own button, only for a signed-in person on an offered finding (the server offers it from the stored
 *  result: allowlisted, measured, count > 0). Shown even on a row that reads "Keep in RE only": a different write. */
function requestActionHtml(r, signedIn, entityType) {
  const o = r.request_action;
  if (entityType !== 'filesystem' || !o || !signedIn) return '';
  return `<span class="mt-s1 block" data-request-action-wrap>
    <button type="button" data-request-action data-ra-step="${esc(o.step)}" data-ra-finding="${esc(o.finding)}" data-ra-run="${esc(o.run_id)}"
      title="${esc(REQUEST_ACTION_TITLE)}"
      class="cursor-pointer rounded-sm border border-rule-strong bg-transparent px-2 py-[2px] text-caveat text-ink hover:border-accent disabled:cursor-default disabled:opacity-60">${REQUEST_ACTION}</button>
    <span class="block text-provenance text-ink-muted">${esc(REQUEST_ACTION_NOTE)}</span>${(o.fidelity || []).map((w) => `
    <span class="block text-provenance text-ink-muted" data-request-action-fidelity>${esc(w)}</span>`).join('')}
    <span class="block text-provenance text-ink-muted" data-request-action-feedback></span></span>`;
}

/** A measure's name in words: a field name ("total_size") reads "total size", and one that only repeats its analysis
 *  ("fs_permissions" of File Permissions) is left out, since its unit says what it counts. The field name is on hover. */
export function measureName(r) {
  const plain = (s) => String(s || '').replace(/^(fs|db)_/, '');
  return plain(r.measure) === plain(r.analysis_id) ? '' : plain(r.measure).replace(/_/g, ' ');
}

/** Rows with nothing to decide or to read here: nothing goes to Egeria, by this table or another way. They sit below the
 *  table, closed (F14). A row with a choice already made, or a request to file, stays where it can be acted on. */
export const nothingToDecide = (r) => !r.publishable && !r.elsewhere && !r.choice && !r.request_action;
export const NOTHING_FOLD = (n) => `${n} ${n === 1 ? 'measure has' : 'measures have'} nothing to publish`;

/** One row; the reason a row cannot publish sits under it, in words. The choice comes first: at any width it is in view. */
export function rowHtml(r, signedIn, entityType = 'database') {
  const choiceCell = r.publishable
    ? `${selectorHtml(r, signedIn, entityType)}
      <span class="block">${choiceLineHtml(r)}</span>`
    : `<span class="text-provenance text-ink-muted" data-no-publish>${esc(KEPT_WORDS)}</span>${r.choice ? `
      <span class="block">${choiceLineHtml(r)}</span>` : ''}`;
  return `<tr class="border-b border-rule align-top" data-publish-row="${esc(r.locator)}">
    <td class="py-[4px] pr-s2 text-left">${choiceCell}
      ${!r.publishable && (r.why_not_short || r.why_not) ? `<span class="block max-w-[48ch] text-provenance text-ink-muted" data-why-not title="${esc(r.why_not || '')}">${esc(r.why_not_short || r.why_not)}</span>` : ''}
      <span class="block text-provenance text-state-warn" data-choice-feedback></span>${requestActionHtml(r, signedIn, entityType)}</td>
    <td class="py-[4px] pr-s2 text-left">${esc(r.analysis)}${r.rows_band ? `<span class="block text-provenance text-ink-muted" data-rows-band>${esc(r.rows_band)}</span>` : ''}</td>
    <td class="py-[4px] pr-s2 text-left"><span title="${esc(r.measure)}">${measureName(r) ? `${esc(measureName(r))} <span class="text-provenance text-ink-muted">· ${esc(r.unit)}</span>` : esc(r.unit)}</span></td>
    <td class="py-[4px] pr-s2 text-left">${valueHtml(r)}</td>
    <td class="py-[4px] pr-s2 text-left tnum">${r.as_of ? `${esc(when(r.as_of))}<span class="block text-provenance text-ink-muted" data-as-of-label>as of</span>` : '<span class="text-ink-muted">no as-of</span>'}${
      measuredHtml(r)}</td>
    <td class="py-[4px] pr-s2 text-left">${esc((r.confidence && r.confidence.words) || '')}</td>
    <td class="py-[4px] pr-s2 text-left">${esc(r.scope || '—')}</td>
    <td class="py-[4px] pr-s2 text-left">${writesAsHtml(r)}</td>
    <td class="py-[4px] text-left">${stateHtml(r)}</td>
  </tr>`;
}

/** One table of rows. `id` keys the kept column widths: a new column order has a new id, or old widths would land on
 *  other columns. */
function gridHtml(rows, signedIn, entityType, id) {
  return `<div class="min-w-0 max-w-full overflow-x-auto">
      <table class="mt-s2 w-full border-collapse text-caveat" data-rc-id="${id}" data-publish-grid>
        <thead><tr class="border-b border-rule-strong text-caps uppercase tracking-caps text-ink-muted">
          <th class="py-[4px] pr-s2 text-left" style="width:30ch" data-pt-col="choice">Choice</th>
          <th class="py-[4px] pr-s2 text-left">Analysis</th>
          <th class="py-[4px] pr-s2 text-left">Measure</th>
          <th class="py-[4px] pr-s2 text-left" style="width:18ch" data-pt-col="value">Value</th>
          <th class="py-[4px] pr-s2 text-left">As of</th>
          <th class="py-[4px] pr-s2 text-left">Confidence</th>
          <th class="py-[4px] pr-s2 text-left">Scope</th>
          <th class="py-[4px] pr-s2 text-left">Writes as</th>
          <th class="py-[4px] text-left">State</th>
        </tr></thead>
        <tbody>${rows.map((r) => rowHtml(r, signedIn, entityType)).join('')}</tbody>
      </table></div>`;
}

/** The whole table. `table` is the server's answer; null = not read. */
export function publishTableHtml(table, signedIn, entityType = 'database', slugWords = '') {
  const head = `<div class="mb-s1 text-caps uppercase tracking-caps text-ink">${TABLE_HEAD}</div>`;
  if (!table || !Array.isArray(table.rows)) {
    return `${head}<div class="text-caveat" data-publish-table-state="not_read">${cue('unknown', NOT_READ_WORDS)}</div>`;
  }
  if (!table.rows.length) {
    return `${head}<div class="text-caveat text-ink-muted" data-publish-table-state="empty">${esc(NO_ROWS_WORDS)}</div>`;
  }
  const n = Number(table.chosen || 0);
  const shown = table.rows.filter((r) => !nothingToDecide(r));
  const rest = table.rows.filter(nothingToDecide);
  return `${head}
    <div class="text-caveat text-ink-muted" data-publish-table-press>${esc(table.press || '')}
      · <span class="tnum" data-publish-table-chosen>${n}</span> chosen to publish
      ${entityType === 'database' ? '· <button type="button" data-publish-table-goto="curate_contents" class="cursor-pointer bg-transparent p-0 text-accent-ink underline">Contents ›</button>' : ''}
      ${signedIn ? '' : `· <span>${esc(SIGN_IN_WORDS)}</span>`}</div>
    <div data-publish-table-state="read">${shown.length ? gridHtml(shown, signedIn, entityType, 'publish-table-choice-first') : ''}
      ${rest.length ? `<details data-publish-nothing class="mt-s2"><summary class="cursor-pointer text-caveat text-ink-muted">${esc(NOTHING_FOLD(rest.length))}</summary>
      ${gridHtml(rest, signedIn, entityType, 'publish-table-nothing')}</details>` : ''}</div>${entityType === 'filesystem' ? publishChosenHtml(n, signedIn, slugWords) : ''}`;
}

/** The ONE press under a file system's table: Publish chosen measures, and what the last press ended with. */
function publishChosenHtml(chosen, signedIn, said) {
  const off = !signedIn || chosen < 1;
  const why = !signedIn ? SIGN_IN_WORDS : chosen < 1 ? PUBLISH_CHOSEN_NONE : 'Sends the chosen measures to Egeria in Resource Explorer\'s survey report, the same press as the Survey card\'s.';
  return `<div class="mt-s2 flex flex-wrap items-baseline gap-s3">
    <button type="button" data-publish-chosen title="${esc(why)}"${off ? ' disabled' : ''}
      class="cursor-pointer rounded-sm border border-accent bg-transparent px-2 py-[2px] text-caveat text-accent-ink disabled:cursor-default disabled:opacity-60">${esc(PUBLISH_CHOSEN)}</button>
    <span data-publish-chosen-state class="text-provenance text-ink-muted">${esc(said || '')}</span></div>`;
}

/** Draw the table into `el` and bind its selectors. A choice is saved at once; the row redraws from the server's
 *  answer (the saved row), never from the click; a refusal stays under the row in words. Never throws into the pane. */
export async function renderPublishTable(el, slug, entityType = 'database') {
  if (!el) return;
  const signedIn = !!whoAmI();
  let table = null;
  try { table = await getPublishTable(entityType, slug); } catch (_) { table = null; }
  if (!el.isConnected || slug !== state.selectedSlug) return;
  el.innerHTML = publishTableHtml(table, signedIn, entityType, lastPress.get(slug) || '');
  // Every column resizes (colresize.js). Value and Choice START wide (an inline width, which a drag replaces), never a
  // min-width: a floor would stop a person narrowing them (review of #1252).
  el.querySelectorAll('table[data-publish-grid]').forEach((grid) => enhanceTable(grid));
  bindPublishChosen(el, slug);
  const go = el.querySelector('[data-publish-table-goto]');
  if (go) go.onclick = () => openCurate({ tab: go.dataset.publishTableGoto });
  el.querySelectorAll('[data-publish-row]').forEach((tr) => bindRow(el, tr, slug, entityType, table, signedIn));
}

/** Publish chosen measures: who leads is read from the stored reach row (RE's own, no Egeria call), then ONE call, the
 *  one the Survey card makes. The words are the publish's own answer; the table then re-reads its proofs. */
function bindPublishChosen(el, slug) {
  const b = el.querySelector('[data-publish-chosen]');
  if (!b) return;
  b.addEventListener('click', async () => {
    if (b.disabled || b.dataset.pending) return;                 // a second press is ignored
    b.dataset.pending = '1';
    b.disabled = true;
    const said = el.querySelector('[data-publish-chosen-state]');
    said.textContent = 'Publishing…';
    let words;
    try {
      const reach = await getFilesystemReach(slug);
      words = publishOutcomeWords(await publishChosenMeasures(slug, reach && reach.surveyor));
    } catch (err) {
      words = `not published · ${err.message || 'the publish was refused'}`;
    }
    lastPress.set(slug, words);
    if (!el.isConnected) return;
    if (el.isConnected) renderPublishTable(el, slug, 'filesystem').catch(() => {});   // the table says what the proofs now hold
  });
}

function bindRow(el, tr, slug, entityType, table, signedIn) {
  const row = table.rows.find((r) => r.locator === tr.getAttribute('data-publish-row'));
  const ra = tr.querySelector('[data-request-action]');
  if (ra) ra.addEventListener('click', async () => {
    if (ra.dataset.pending) return;                              // a second press is ignored
    ra.dataset.pending = '1';
    const said = tr.querySelector('[data-request-action-feedback]');
    said.textContent = 'Requesting…';
    try {
      said.textContent = requestActionWords(await requestFilesystemFindingAction(slug, ra.dataset.raStep, ra.dataset.raFinding, ra.dataset.raRun));
    } catch (err) {
      said.textContent = `not sent · ${err.message || 'the request was refused'}`;
    } finally {
      delete ra.dataset.pending;
    }
  });
  tr.querySelectorAll('[data-publish-choice]').forEach((b) => b.addEventListener('click', async () => {
    if (b.disabled || b.dataset.pending) return;                 // a second press is ignored
    b.dataset.pending = '1';
    const feedback = tr.querySelector('[data-choice-feedback]');
    feedback.textContent = '';
    try {
      const saved = await setPublishChoice(entityType, slug, row.analysis_id, row.measure, b.dataset.publishChoice);
      if (!el.isConnected) return;
      Object.assign(row, saved);
      table.chosen = table.rows.filter((r) => r.publishable && r.choice && r.choice.choice === 'publish').length;
      const fresh = el.ownerDocument.createElement('tbody');
      fresh.innerHTML = rowHtml(row, signedIn, entityType);
      const next = fresh.firstElementChild;
      tr.replaceWith(next);
      const count = el.querySelector('[data-publish-table-chosen]');
      if (count) count.textContent = String(table.chosen);
      bindRow(el, next, slug, entityType, table, signedIn);
    } catch (err) {
      delete b.dataset.pending;
      feedback.textContent = `not saved · ${err.message || 'the choice was refused'}`;
    }
  }));
}
