/* The "Layout profiles" section of a file system's Survey card (F1 step 2, stage B).
 *
 * What it shows, from RE's own rows only: the layout profiles the owner can choose (GET /layout-profiles), the choice
 * saved for this file system, and the stored result of the `fs_layout_conformance` step (the card's `view.derived`).
 * Nothing here calls Egeria, opens a file or publishes: the step reads the names and sizes on the newest walk's
 * per-file rows. Its result is published only from Curate, and only for a folder Egeria can't survey.
 *
 * Pure rendering plus one small wiring helper. The card (fs-survey.js) owns the section frame, the presses and the reads;
 * this module owns the words. Never a silent zero or a silent pass: every absence is said in the step's own words, a
 * profile that declares no conformance checks is "recognised only" (never conformant, never a score), and a result the
 * card cannot read says so instead of drawing nothing. */

import { plainWords } from '/static/next/format.js';
import { esc } from '/static/next/app.js';

export const LAYOUT_STEP = 'fs_layout_conformance';
/** The most profiles chosen at once (the server's own cap). */
export const LAYOUT_PROFILE_CAP = 5;

export const LAYOUT_WORDS = {
  heading: 'Layout profiles',
  basis: "Checks the names and sizes in the newest file detail against the layout profiles you choose. No file is opened and no content is read. Checking publishes nothing. If Egeria can't survey this folder, the result can be published from Curate.",
  choose: (cap) => `Choose how this file system should be laid out (up to ${cap})`,
  scored: 'checks conformance',
  yours: 'yours',
  yoursHelp: (path) => `one of your own profiles${path ? `: ${path}` : ''}`,
  cannotChoose: 'cannot be chosen',
  removeHelp: 'Chosen earlier. Untick it and save to take it off this file system.',
  uncheckable: (r) => `${r.rule_id} can't be checked: no folder can be given the pattern ${
    (r.patterns || []).map((id, i) => ((r.names || [])[i] ? `${id} (${r.names[i]})` : id)).join(' or ')}`,
  uncheckableNote: 'The score says nothing about these rules. The list of layouts above says how to put them right.',
  recogniseOnly: 'recognises only',
  save: 'Save choice',
  saving: 'Saving…',
  check: 'Check layout',
  checking: 'Checking…',
  saved: (n, date) => `${n} chosen${date ? ` · saved ${date}` : ''}`,
  noneChosen: 'no layout profile chosen',
  // S8e: a stage page's fold over the full list, and the line above it.
  chooseFold: 'Choose layouts…',
  browse: 'Browse all layouts',
  browseHelp: "Opens the Egeria Portal's list: the layouts that come with pyegeria and those published in Egeria. It changes nothing here.",
  chosenAre: (names) => `chosen: ${names.join(', ')}`,
  unsaved: (n) => `${n} selected · not saved yet`,
  signInToSave: 'Save is off: sign in to save a choice',
  saveHelp: 'Stores your choice for this file system. Nothing is checked until you press Check layout.',
  checkHelp: "Checks the newest file detail's names and sizes against the saved profiles. Opens no file; stores the result here; publishes nothing.",
  checkOffNone: 'Check layout is off: choose at least one profile and save the choice',
  checkOffUnsaved: 'Check layout is off: save the choice first',
  checkOffWalk: 'Check layout is off: detail every file first',
  notRun: 'not checked yet',
  notRead: 'the stored result could not be read',
  readFailed: (why) => `the layout profiles could not be read: ${why}`,
  unreadable: 'unreadable',
  recognisedOnly: 'recognised only · this profile sets no conformance checks',
  notHere: "Not checked: this layout doesn't start at this folder",
  startsAt: (n) => (n === 1 ? 'Make it a resource of its own to check it there.' : 'Make one of these a resource of its own to check it there.'),
  startsNowhere: ', and nothing it describes was found below.',
  startsNotSaid: '. This profile does not name anything to look for below, so Resource Explorer cannot say where it starts.',
  startsUnknown: (n) => `. ${n === 1 ? '1 thing' : `${n} things`} it describes ${n === 1 ? 'was' : 'were'} recognised below, but no folder where the layout starts.`,
  startsOrName: "Or, if this is the right folder, check that folder's name.",
  startsNotTried: (n) => `${n} more place${n === 1 ? ' was' : 's were'} not tried.`,
  nothingChecked: 'nothing was checked: this layout covers nothing in this folder',
  contentNote: 'not checked: no file content is read',
  cappedNote: 'the file detail stopped at a limit, so this is the part it reached',
  more: (n) => `and ${n} more`,
  moreGroups: (n) => `and ${n} more finding group${n === 1 ? '' : 's'} not shown`,
};

const num = (n) => (typeof n === 'number' && Number.isFinite(n) ? n.toLocaleString('en-US') : '–');
const pct = (share) => (typeof share === 'number' && Number.isFinite(share) ? `${Math.round(share * 100)}%` : '–');
const dayOf = (v) => { const t = String(v || '').trim(); return /^\d{4}-\d\d-\d\d/.test(t) ? t.slice(0, 10) : ''; };
const STATE_GLYPH = { measured: '●', nothing_found: '○', not_established: '◌', not_applicable: '–' };

/** The stored result's own sentence about reach (the step's value key; the sentence is the step's words, not drawn here). */
const RULES_NOTE_KEY = 'Rules Note';

/** The step's entry in the card's `view.derived`, or null. */
export function layoutStepOf(derived) {
  return ((derived && derived.steps) || []).find((s) => s.step === LAYOUT_STEP || s.analysis_id === LAYOUT_STEP) || null;
}

/** The per-profile blocks stored with the result: `{ blocks }`, or `{ blocks: null }` when the stored JSON cannot be read. */
export function parseBlocks(result) {
  const raw = result && result.values && result.values.Profiles;
  if (raw === undefined || raw === null || raw === '') return { blocks: [] };
  try {
    const blocks = typeof raw === 'string' ? JSON.parse(raw) : raw;
    return Array.isArray(blocks) ? { blocks } : { blocks: null };
  } catch {
    return { blocks: null };
  }
}

const sameSet = (a, b) => a.size === b.size && [...a].every((x) => b.has(x));

/** Is the draft different from the saved choice? */
export function layoutDirty(data, draft) {
  return !!data && !sameSet(new Set(data.chosen || []), draft || new Set());
}

/** Why Check layout is off, as one sentence ('' when it is on). */
export function checkWhyOf({ step, saved, dirty, walkKept }) {
  const W = LAYOUT_WORDS;
  if (!(step && step.installed)) return '';
  return dirty ? W.checkOffUnsaved : !saved ? W.checkOffNone : !walkKept ? W.checkOffWalk : '';
}

/** The one reason line under the presses: signing in first, else why Check layout is off. */
const whyOf = (signedIn, why) => (!signedIn ? LAYOUT_WORDS.signInToSave : why);

/** The section's one-line answer (beside its heading). */
export function layoutAnswer(data, step) {
  if (!data) return '';
  const chosen = (data.chosen || []).length;
  const ran = step && step.installed && step.run ? `checked ${dayOf(step.run)}`.trim() : '';
  return [chosen ? `${chosen} chosen` : LAYOUT_WORDS.noneChosen, ran].filter(Boolean).join(' · ');
}

/** What the section counts toward its start-open rule: the profiles it lists and the result's lines. */
export function layoutRows(data, step) {
  if (!data) return { rows: 0, hasTable: false };
  const blocks = step && step.run && step.results && step.results[0] ? (parseBlocks(step.results[0]).blocks || []).length : 0;
  return { rows: (data.chosen || []).length + blocks, hasTable: false };
}

function profileListHtml(data, draft, signedIn) {
  const W = LAYOUT_WORDS;
  const full = draft.size >= LAYOUT_PROFILE_CAP;
  const rows = (data.available || []).map((p) => {
    const mine = p.source === 'user';
    const yours = mine ? ` <span class="text-provenance text-accent-ink" data-fs-layout-yours title="${esc(W.yoursHelp(p.path))}">${esc(W.yours)}</span>` : '';
    if (p.ok === false) {
      // Never hidden: listed with the recognizer's own reason, with no checkbox, so it cannot be chosen. One that was
      // chosen earlier keeps its checkbox: without it nobody could take it off, and every other save would be refused.
      // Not when a row that can be chosen has the same id: that row has the checkbox.
      const kept = (data.chosen || []).includes(p.id) && !data.available.some((o) => o.id === p.id && o.ok !== false);
      const box = kept ? `<input type="checkbox" data-fs-layout-pick="${esc(p.id)}" aria-label="${esc(p.id)}" title="${esc(W.removeHelp)}"${draft.has(p.id) ? ' checked' : ''}${signedIn ? '' : ' disabled'}> ` : '';
      return `<li class="py-[1px] text-caveat text-ink-muted" data-fs-layout-profile-row="${esc(p.id)}" data-fs-layout-source="${esc(p.source || '')}" data-fs-layout-unavailable>
        ${box}<span>${esc(p.id)}</span>${yours} <span class="text-state-warn">· ${esc(W.cannotChoose)}</span>
        <div class="ml-s3 text-provenance" data-fs-layout-reason>${esc(p.reason || '')}</div></li>`;
    }
    const on = draft.has(p.id);
    const off = !signedIn || (!on && full);
    return `<li class="flex flex-wrap items-baseline gap-x-s2 py-[1px] text-caveat" data-fs-layout-profile-row="${esc(p.id)}" data-fs-layout-source="${esc(p.source || 'shipped')}">
      <label class="flex cursor-pointer flex-wrap items-baseline gap-x-s2">
        <input type="checkbox" data-fs-layout-pick="${esc(p.id)}"${on ? ' checked' : ''}${off ? ' disabled' : ''}>
        <span class="text-ink">${esc(p.id)}${p.version ? ` ${esc(p.version)}` : ''}</span>${yours}
        <span class="text-ink-muted">${esc(p.words || '')}</span>
        <span class="text-provenance text-ink-muted" data-fs-layout-mark="${p.declares_conformance ? 'scored' : 'recognises'}">${esc(p.declares_conformance ? W.scored : W.recogniseOnly)}</span>
      </label>${p.note ? `<div class="basis-full ml-s3 text-provenance text-state-warn" data-fs-layout-note>${esc(p.note)}</div>` : ''}</li>`;
  }).join('');
  return `<ul class="m-0 mt-s2 list-none p-0" data-fs-layout-list>${rows}</ul>`;
}

/** The install's own profiles folder, in words (GET /layout-profiles `profiles_dir`): never an empty list with no words. */
const DIR_WARN = new Set(['missing', 'not_a_folder', 'unreadable']);
export function profilesDirHtml(dir) {
  if (!dir || !dir.words) return '';
  return `<div data-fs-layout-dir="${esc(dir.state || '')}" class="mt-[2px] text-provenance ${DIR_WARN.has(dir.state) ? 'text-state-warn' : 'text-ink-muted'}">${esc(dir.words)}</div>`;
}

/** The Portal's list of every layout, when the install has said where its Portal is. */
export function browseLayoutsHtml(url) {
  if (!url) return '';
  return `<div class="mt-[2px] text-caveat"><a data-fs-layout-browse href="${esc(url)}" target="_blank" rel="noopener" title="${esc(LAYOUT_WORDS.browseHelp)}" class="text-accent-ink underline">${esc(LAYOUT_WORDS.browse)}</a></div>`;
}

const ruleHtml = (r) => `<div class="ml-s3" data-fs-layout-rule="${esc(r.rule_id)}">
    <span class="text-ink">${esc(r.rule_id)}</span> <span class="text-ink-muted">· ${esc(r.kind)} · ${esc(r.status)} · ${num(r.count)}</span>${
  (r.examples || []).length ? `<div class="ml-s3 text-provenance text-ink-muted">${(r.examples || []).map((e) => esc(e)).join(' · ')}${r.more ? ` · ${esc(LAYOUT_WORDS.more(r.more))}` : ''}</div>` : ''}</div>`;

/** A layout that does not start at this folder: no score, and the folders below where it does start. */
function notHereHtml(b, head) {
  const W = LAYOUT_WORDS;
  const at = b.starts_at || [];
  const n = at.length + (Number(b.starts_more) || 0);
  const tail = at.length
    ? `. It was found at: ${at.map((p) => `<code data-fs-layout-start>${esc(p)}</code>`).join(', ')}${b.starts_more ? ` ${esc(W.more(b.starts_more))}` : ''}. ${esc(W.startsAt(n))}`
    : esc(b.units_below ? W.startsUnknown(b.units_below) : b.names_units === false ? W.startsNotSaid : W.startsNowhere);
  const orName = b.unit_directly_below ? ` ${esc(W.startsOrName)}` : '';
  return `<div data-fs-layout-block="${esc(b.profile_id)}" data-fs-layout-state="not_here" class="mt-s2">
    ${head} · <span data-fs-layout-not-here>${esc(W.notHere)}${tail}${orName}${b.starts_not_tried ? ` ${esc(W.startsNotTried(b.starts_not_tried))}` : ''}</span></div>`;
}

/** The rules of a layout that no folder can come under: said beside the score, which is not about them. */
function uncheckableHtml(b) {
  const W = LAYOUT_WORDS;
  const rules = b.uncheckable_rules || [];
  if (!rules.length) return '';
  return `<div class="ml-s3 text-provenance text-state-warn" data-fs-layout-uncheckable>${rules.map((r) => `<div>${esc(W.uncheckable(r))}</div>`).join('')}
      <div class="text-ink-muted">${esc(W.uncheckableNote)}</div></div>`;
}

function blockHtml(b) {
  const W = LAYOUT_WORDS;
  const head = `<span class="font-medium text-ink">${esc(b.profile_id)}${b.version ? ` ${esc(b.version)}` : ''}</span>`;
  if (b.state === 'checked') {
    const rules = (b.rules || []).map(ruleHtml).join('');
    // Zero findings of zero checked entries is no verdict (a result kept before the step said so still reads "100%").
    if (b.checked === 0 && !b.findings_total) {
      return `<div data-fs-layout-block="${esc(b.profile_id)}" data-fs-layout-state="nothing_checked" class="mt-s2">
      ${head} · <span data-fs-layout-headline>${esc(W.nothingChecked)}</span>${b.not_checked_files ? `
      <div class="ml-s3 text-provenance text-ink-muted">${num(b.not_checked_files)} files this profile does not check</div>` : ''}${uncheckableHtml(b)}</div>`;
    }
    const stats = `checked ${num(b.checked)} · conformant ${num(b.conformant)} · findings ${num(b.findings_total)}`;
    return `<div data-fs-layout-block="${esc(b.profile_id)}" data-fs-layout-state="checked" class="mt-s2">
      ${head} · <span data-fs-layout-headline>${esc(b.headline || '')}</span>
      <div class="ml-s3 text-provenance text-ink-muted">${esc(stats)}${b.not_checked_files ? ` · ${num(b.not_checked_files)} files this profile does not check` : ''}</div>
      ${uncheckableHtml(b)}${rules}${b.rules_more ? `<div class="ml-s3 text-provenance text-ink-muted">${esc(W.moreGroups(b.rules_more))}</div>` : ''}
      <div class="ml-s3 text-provenance text-ink-muted">content fields ${esc(b.content_fields || W.contentNote)}</div></div>`;
  }
  if (b.state === 'not_here') return notHereHtml(b, head);
  if (b.state === 'recognised_only') {
    const r = b.recognition || {};
    return `<div data-fs-layout-block="${esc(b.profile_id)}" data-fs-layout-state="recognised_only" class="mt-s2">
      ${head} · ${esc(W.recognisedOnly)}
      <div class="ml-s3 text-provenance text-ink-muted">${esc(`${num(r.files)} files · classified ${pct(r.classified_share)} · hidden ${pct(r.hidden_share)} · unclassified ${pct(r.unclassified_share)}`)}</div></div>`;
  }
  return `<div data-fs-layout-block="${esc(b.profile_id)}" data-fs-layout-state="unreadable" class="mt-s2">
    ${head} · <span class="text-state-warn">${esc(W.unreadable)}</span>${b.reason ? `<div class="ml-s3 text-provenance text-ink-muted">${esc(b.reason)}</div>` : ''}</div>`;
}

/** The stored result: the state and its words, the frame (which walk, capped, reach) and each profile's block. */
export function layoutResultHtml(step, said = '') {
  const W = LAYOUT_WORDS;
  if (!step) return '';
  if (!step.installed) return `<div data-fs-layout-result data-fs-layout-result-state="not_installed" class="mt-s2 text-provenance text-state-warn">${esc(step.missing_reason || '')}</div>`;
  if (!step.run || !(step.results || []).length) {
    return `<div data-fs-layout-result data-fs-layout-result-state="not_run" class="mt-s2 text-provenance text-ink-muted">${esc(W.notRun)}</div>`;
  }
  const r = step.results[0];
  const v = r.values || {};
  const glyph = `<span class="font-glyph" aria-hidden="true">${STATE_GLYPH[r.state] || '?'}</span>`;
  const state = `${glyph} ${esc(r.state_words || '')}`;
  const absent = r.state === 'not_established' || r.state === 'not_applicable' || r.state === 'nothing_found';
  const { blocks } = parseBlocks(r);
  const walk = dayOf(v.asOf);
  const frame = [walk ? `from the file detail of ${walk}` : '', v['Files Walked'] !== undefined && v['Files Walked'] !== '' ? `${num(Number(v['Files Walked']))} files detailed` : '',
    v['Walk Capped'] === 'yes' ? W.cappedNote : '', v['Reach Words'] || '', 'names and sizes only · no file opened · checking publishes nothing']
    .filter(Boolean).join(' · ');
  const told = (x) => !!said && said.includes(plainWords(x));      // the step's closed line says it already
  const summaryLine = r.summary && !told(r.summary) ? `<div data-fs-layout-summary class="ml-s3">${esc(r.summary)}</div>` : '';
  const reason = absent && r.reason && !told(r.reason) ? `<div class="ml-s3 text-ink-muted">${esc(r.reason)}</div>` : '';
  const body = blocks === null
    ? `<div class="ml-s3 text-state-warn" data-fs-layout-unreadable>${esc(W.notRead)}</div>`
    : blocks.map(blockHtml).join('');
  const note = v[RULES_NOTE_KEY] ? `<div class="ml-s3 text-provenance text-ink-muted">${esc(v[RULES_NOTE_KEY])}</div>` : '';
  return `<div data-fs-layout-result data-fs-layout-result-state="${esc(r.state || 'no_envelope')}" class="mt-s2 text-provenance">
    <div>${state}${frame ? ` <span class="text-ink-muted">· ${esc(frame)}</span>` : ''}</div>${summaryLine}${reason}${body}${note}</div>`;
}

/** The section's body. `ui` = { data, error, draft, signedIn, busy, step, walkKept }. `data` is GET /layout-profiles, or
 *  null while it could not be read (then `error` says why and nothing else is drawn but the result). */
/** S8e: on a stage page the full profile list folds under "Choose layouts…"; this line, above it, names the chosen ones. */
function chosenWords(data) {
  const chosen = (data && data.chosen) || [];
  if (!chosen.length) return LAYOUT_WORDS.noneChosen;
  return LAYOUT_WORDS.chosenAre(chosen);   // a profile is named by its id, as in the list
}

export function layoutBodyHtml(ui) {
  const W = LAYOUT_WORDS;
  const { data, error, draft, signedIn, busy, step, walkKept } = ui;
  const basis = `<div class="text-provenance text-ink-muted">${esc(W.basis)}</div>`;
  if (!data) {
    return `<div data-fs-layout>${basis}<div data-fs-layout-error class="mt-s2 text-provenance text-state-warn">${esc(W.readFailed(error || 'unreadable'))}</div>${layoutResultHtml(step, ui.said)}${unitsHtml(ui.units, ui.unitsError)}${driftHtml(ui.drift, ui.driftError)}</div>`;
  }
  const dirty = layoutDirty(data, draft);
  const saved = (data.chosen || []).length;
  // W2b part 3 (F-3): with nothing chosen, the section's answer says "no layout profile chosen" ONCE, and the body is the
  // choice and its Save: the parts that answer for a chosen profile (the check, units, drift, publish, compare) are not
  // drawn, each of which said the same absence its own way.
  const none = !saved && !dirty;
  const status = dirty ? W.unsaved(draft.size) : saved ? W.saved(saved, dayOf(data.changed_at)) : '';
  const saveOn = !busy && signedIn && dirty;
  const installed = !!(step && step.installed);
  const checkWhy = checkWhyOf({ step, saved, dirty, walkKept });
  const checkOn = !busy && installed && !checkWhy;
  const btn = (act, label, on, help) => `<button type="button" data-fs-act="${act}" ${on ? '' : 'disabled'} title="${esc(help)}"
    class="shrink-0 cursor-pointer rounded-sm border ${on ? 'border-accent text-accent-ink' : 'border-rule-strong text-ink-muted'} bg-transparent px-2 py-[2px] text-caveat disabled:cursor-default">${esc(label)}</button>`;
  return `<div data-fs-layout>${basis}
    ${suggestionsHtml(ui)}
    ${ui.foldList ? `${none ? '' : `<div data-fs-layout-chosen class="mt-s2 text-caveat text-ink">${esc(chosenWords(data))}</div>`}
    <details data-fs-layout-choose class="mt-[2px]"><summary class="cursor-pointer text-provenance text-ink-muted">${esc(W.chooseFold)}</summary>` : ''}
    <div class="mt-s2 text-caveat text-ink">${esc(W.choose(LAYOUT_PROFILE_CAP))}</div>
    ${browseLayoutsHtml(data.browse_url)}
    ${profilesDirHtml(data.profiles_dir)}
    ${profileListHtml(data, draft, signedIn)}${ui.foldList ? '</details>' : ''}
    <div class="mt-s2 flex flex-wrap items-baseline gap-s2">
      <span data-fs-layout-status class="text-caveat text-ink-muted">${esc(status)}</span>
      <span data-fs-layout-save ${dirty || busy === 'layout-save' ? '' : 'hidden'}>${btn('layout-save', busy === 'layout-save' ? W.saving : W.save, saveOn, W.saveHelp)}</span>
      ${none ? '' : btn('layout-check', busy === 'layout-check' ? W.checking : W.check, checkOn, W.checkHelp)}
    </div>
    <div data-fs-layout-why class="mt-[2px] text-provenance text-ink-muted">${esc(whyOf(signedIn, none ? '' : checkWhy))}</div>
    ${error ? `<div data-fs-layout-error class="mt-[2px] text-provenance text-state-warn">${esc(error)}</div>` : ''}
    ${none ? '' : `${layoutResultHtml(step, ui.said)}
    ${unitsHtml(ui.units, ui.unitsError)}${driftHtml(ui.drift, ui.driftError)}
    ${layoutPublishHtml(ui)}`}<div data-fs-links-slot>${folderLinksHtml(ui)}</div>${none ? '' : layoutCompareHtml(ui)}</div>`;
}

// ── RE layout L4: publish a chosen profile to Egeria and bind the root folder (GET/POST /layout-publish) ───────────────

export const PUBLISH_WORDS = {
  heading: 'Publish to Egeria',
  basis: "writes to Egeria: the profile's layout and a layout-standard rule, and binds this file system's root folder to it, so Egeria's "
    + 'folder survey checks the folder against it · only the patterns go, never the paths',
  readFailed: (why) => `what is published could not be read: ${why}`,
  publish: 'Publish to Egeria', publishing: 'Publishing…',
  withdraw: 'Withdraw', withdrawing: 'Withdrawing…',
  publishHelp: 'Writes to Egeria: the layout, the layout-standard rule and the binding listed here, each only if it is not there already',
  withdrawHelp: 'Writes to Egeria: detaches this folder from the layout-standard rule. The layout and the layout-standard rule stay for other folders; nothing is deleted or deprecated',
  signIn: 'sign in to publish',
  modeLabel: 'mode',
  modes: { advisory: 'advisory', enforced: 'enforced' },
  notCarried: 'Egeria will not check',
  willWrite: (w) => `will write: the layout ${w.layout} (${num(w.segments)} segments; zones: ${zonesWords(w.layout_zones)}) `
    + `and a layout-standard rule for the chosen mode (zones: ${zonesWords(w.rule_zones)})`,
  runSurvey: "Egeria checks the folder against it in its next folder survey: Compare with Egeria below offers to run that survey first",
};
const zonesWords = (z) => (Array.isArray(z) ? (z.length ? z.join(', ') : 'none, so every Egeria user can read it') : 'not read');
const TWO = 'two layout-standard rules';
const CAN_PUBLISH = new Set(['not published', 'published', 'withdrawn', TWO, 'partly published']);
const CAN_WITHDRAW = new Set(['published', TWO]);

function publishRowHtml(p, { signedIn, busy, modes, defaultMode, blocked = false }) {
  const W = PUBLISH_WORDS;
  const id = p.profile_id || '';
  const warn = ['not publishable', 'could not read', TWO, 'partly published'].includes(p.state);
  const carried = (p.not_carried || []).length
    ? `<div class="ml-s3 text-provenance text-ink-muted" data-fs-publish-not-carried="${esc(id)}">${esc(W.notCarried)}:
        <ul class="ml-s3 list-disc">${p.not_carried.map((w) => `<li>${esc(w)}</li>`).join('')}</ul></div>` : '';
  const will = p.will_write ? `<div class="ml-s3 text-provenance text-ink-muted" data-fs-publish-will="${esc(id)}">${esc(W.willWrite(p.will_write))}</div>` : '';
  const warning = p.warning ? `<div class="ml-s3 text-provenance text-state-warn" data-fs-publish-warning="${esc(id)}">${esc(p.warning)}</div>` : '';
  let controls = '';
  if (blocked ? CAN_WITHDRAW.has(p.state) : CAN_PUBLISH.has(p.state)) {
    const on = signedIn && !busy;
    const mine = p.mode || defaultMode;
    const select = `<label class="text-caveat text-ink-muted">${esc(W.modeLabel)}
      <select data-fs-layout-mode="${esc(id)}" ${on ? '' : 'disabled'} class="rounded-sm border border-rule bg-transparent px-2 py-[2px] text-caveat text-ink">${modes.map((m) => `<option value="${esc(m)}"${m === mine ? ' selected' : ''}>${esc(W.modes[m] || m)}</option>`).join('')}</select></label>`;
    const btn = (act, label, help, enabled) => `<button type="button" data-fs-act="${act}" data-fs-layout-publish="${esc(id)}" ${enabled ? '' : 'disabled'} title="${esc(help)}"
      class="shrink-0 cursor-pointer rounded-sm border ${enabled ? 'border-accent text-accent-ink' : 'border-rule-strong text-ink-muted'} bg-transparent px-2 py-[2px] text-caveat disabled:cursor-default">${esc(label)}</button>`;
    controls = `<div class="ml-s3 mt-[2px] flex flex-wrap items-baseline gap-s2">${blocked ? '' : `${select}
      ${btn('layout-publish', busy === `layout-publish:${id}` ? W.publishing : W.publish, W.publishHelp, on)}`}
      ${CAN_WITHDRAW.has(p.state) ? btn('layout-withdraw', busy === `layout-withdraw:${id}` ? W.withdrawing : W.withdraw, W.withdrawHelp, on) : ''}
      ${signedIn ? '' : `<span class="text-provenance text-ink-muted">${esc(W.signIn)}</span>`}</div>`;
  }
  const after = p.state === 'published' && !blocked ? `<div class="ml-s3 text-provenance text-ink-muted">${esc(W.runSurvey)}</div>` : '';
  return `<div data-fs-publish-row="${esc(id)}" data-fs-publish-state="${esc(p.state || '')}" class="mt-[2px]">
    <span class="text-caveat text-ink">${esc(id)} ${esc(p.version || '')}</span>
    <span class="text-provenance ${warn ? 'text-state-warn' : 'text-ink-muted'}" data-fs-publish-words> · ${esc(p.state || '')} · ${esc(p.words || '')}</span>
    ${will}${carried}${warning}${controls}${after}</div>`;
}

/** The "Publish to Egeria" part of the layout section: one row per chosen profile, with what it will write and what
 *  Egeria will not check said BEFORE the press, and its state after. Nothing is written until the press. */
export function layoutPublishHtml(ui) {
  const W = PUBLISH_WORDS;
  const pub = ui.publish;
  const head = `<div class="mt-s3 text-caveat text-ink">${esc(W.heading)}</div><div class="text-provenance text-ink-muted">${esc(W.basis)}</div>`;
  const err = ui.publishError ? `<div data-fs-publish-error class="mt-[2px] text-provenance text-state-warn">${esc(ui.publishError)}</div>` : '';
  if (!pub) return ui.publishReadError
    ? `<div data-fs-publish>${head}<div data-fs-publish-read-failed class="mt-[2px] text-provenance text-state-warn">${esc(W.readFailed(ui.publishReadError))}</div></div>` : '';
  if (!(pub.profiles || []).length) return '';
  const opts = { signedIn: ui.signedIn, busy: ui.publishBusy || '', modes: pub.modes || ['advisory', 'enforced'], defaultMode: pub.default_mode || 'advisory' };
  if (pub.blocked) {      // no Publish; what Egeria already holds (or could not say) stays, so it can be withdrawn
    const there = pub.profiles.filter((p) => CAN_WITHDRAW.has(p.state) || p.state === 'could not read');
    return `<div data-fs-publish data-fs-publish-blocked>${head}<div class="mt-[2px] text-provenance text-state-warn">${esc(pub.blocked)}</div>${
      there.map((p) => publishRowHtml(p, { ...opts, blocked: true })).join('')}${err}</div>`;
  }
  return `<div data-fs-publish>${head}${pub.profiles.map((p) => publishRowHtml(p, opts)).join('')}${err}</div>`;
}

// ── Nested folders: whether Egeria's survey of the outer folder also checks the inner one (GET/POST /folder-links) ─────

export const LINK_WORDS = {
  heading: 'Folders inside folders',
  otherKind: 'not checked for this kind of store',
  readFailed: (why) => `The links couldn't be read: ${why}`,
  link: 'Link the folders', linking: 'Linking…', add: 'Add these to Egeria', cancel: 'Cancel',
  linkHelp: 'Shows what would be added to Egeria first. Nothing is written until you agree.',
  addHelp: 'Writes to Egeria: exactly the entries and links listed here',
  signIn: 'sign in to link the folders',
  planning: 'Reading what would be added…',
  found: (path, name) => `Already in Egeria, and will be used: ${path} (${name})`,
  will: (inner, outer) => `To link ${inner} to ${outer}, this will be added to Egeria:`,
  nothing: 'The folders are already linked. Nothing needs to be added.',
  entry: (path, zones) => `an entry for the folder ${path} (zones: ${zonesWords(zones)})`,
  linkStep: (path, parent) => `a link from ${parent} to ${path}`,
  surveyed: (when) => `Egeria's survey of this folder on ${when}:`,
  notSurveyed: "Egeria's survey of this folder hasn't been read yet, so it isn't known which folders inside it were checked.",
  hidden: (n) => `${num(n)} more inside it can't be shown to you`,
};

/** The list shown before anything is written, with its two presses. */
function linkPlanHtml(plan, { signedIn, busy }) {
  const W = LINK_WORDS;
  const on = signedIn && !busy;
  const steps = plan.steps || [];
  const press = (act, label, help, enabled) => `<button type="button" data-fs-act="${act}" data-fs-link="${esc(plan.slug)}" ${enabled ? '' : 'disabled'} title="${esc(help)}"
    class="shrink-0 cursor-pointer rounded-sm border ${enabled ? 'border-accent text-accent-ink' : 'border-rule-strong text-ink-muted'} bg-transparent px-2 py-[2px] text-caveat disabled:cursor-default">${esc(label)}</button>`;
  if (!steps.some((s) => s.kind !== 'found')) return `<div data-fs-link-plan class="ml-s3 text-provenance text-ink-muted">${esc(W.nothing)}</div>`;
  const found = steps.filter((s) => s.kind === 'found');
  return `<div data-fs-link-plan="${esc(plan.slug)}" class="ml-s3 mt-[2px] text-provenance text-ink">${esc(W.will(plan.inner, plan.outer))}
    <ul class="ml-s3 list-disc">${steps.filter((s) => s.kind !== 'found').map((s) => `<li data-fs-link-step="${esc(s.kind)}">${esc(s.kind === 'entry' ? W.entry(s.path, plan.zones) : W.linkStep(s.path, s.parent))}</li>`).join('')}</ul>
    ${found.map((s) => `<div data-fs-link-found>${esc(W.found(s.path, s.name))}</div>`).join('')}
    <div class="text-ink-muted">${esc(plan.note || '')}</div>
    <div class="mt-[2px] flex flex-wrap items-baseline gap-s2">${press('links-add', busy ? W.linking : W.add, W.addHelp, on)}${press('links-cancel', W.cancel, '', !busy)}</div></div>`;
}

/** Whether this folder and the registered ones it is inside, or that are inside it, are linked in Egeria. "" when there
 *  are none. A read that failed is said as that, never as "not linked". */
export function folderLinksHtml(ui) {
  const W = LINK_WORDS;
  const head = `<div class="mt-s3 text-caveat text-ink">${esc(W.heading)}</div>`;
  const line = (words, warn, attr) => `<div ${attr} class="mt-[2px] text-provenance ${warn ? 'text-state-warn' : 'text-ink-muted'}">${esc(words)}</div>`;
  const err = ui.linksError ? line(ui.linksError, true, 'data-fs-links-error') : '';
  const said = ui.linksSaid ? line(ui.linksSaid, false, 'data-fs-links-said') : '';
  const links = ui.links;
  if (!links) return ui.linksReadError ? `<div data-fs-links>${head}${line(W.readFailed(ui.linksReadError), true, 'data-fs-links-read-failed')}${err}</div>` : '';
  if (links.checked_kind === false) return `<div data-fs-links>${head}${line(W.otherKind, false, 'data-fs-links-other-kind')}</div>`;
  if (links.blocked) return `<div data-fs-links>${head}${line(links.blocked, true, 'data-fs-links-blocked')}</div>`;
  const rows = [links.inside, ...(links.nested || [])].filter(Boolean);
  if (!rows.length) return '';
  const opts = { signedIn: ui.signedIn, busy: ui.linksBusy || '' };
  const rowHtml = (r, inner) => {
    const on = opts.signedIn && !opts.busy;
    const planned = r.link_slug && ui.linksPlan && ui.linksPlan.slug === r.link_slug;
    const btn = r.link_slug && !planned ? ` <button type="button" data-fs-act="links-plan" data-fs-link="${esc(r.link_slug)}" ${on ? '' : 'disabled'} title="${esc(W.linkHelp)}"
      class="cursor-pointer rounded-sm border ${on ? 'border-accent text-accent-ink' : 'border-rule-strong text-ink-muted'} bg-transparent px-2 py-[2px] text-caveat disabled:cursor-default">${esc(W.link)}</button>${opts.signedIn ? '' : ` ${esc(W.signIn)}`}` : '';
    return `<div data-fs-link-state="${esc(r.state)}" class="mt-[2px] text-provenance ${r.state === 'linked' ? 'text-ink-muted' : 'text-state-warn'}">${inner && r.name ? `${esc(r.name)}: ` : ''}${esc(r.words)}${btn}</div>${planned ? linkPlanHtml(ui.linksPlan, opts) : ''}${r.link_slug && ui.linksPlanning === r.link_slug ? line(W.planning, false, 'data-fs-links-planning') : ''}`;
  };
  const sv = links.survey;
  let survey = '';
  if (sv && sv.error) survey = line(sv.error, true, 'data-fs-links-survey-error');
  else if (sv && !sv.at) survey = line(W.notSurveyed, false, 'data-fs-links-not-surveyed');
  else if (sv && ((sv.folders || []).length || sv.hidden)) {
    survey = `<div data-fs-links-survey class="mt-[2px] text-provenance text-ink-muted">${esc(W.surveyed(String(sv.at).slice(0, 10)))}
      <ul class="ml-s3 list-disc">${sv.folders.map((f) => `<li data-fs-links-checked="${f.checked ? 'yes' : 'no'}">${esc(f.name)}: ${esc(f.words)}</li>`).join('')}${sv.hidden ? `<li>${esc(W.hidden(sv.hidden))}</li>` : ''}</ul></div>`;
  }
  return `<div data-fs-links>${head}${links.inside ? rowHtml(links.inside, false) : ''}${(links.nested || []).map((r) => rowHtml(r, true)).join('')}${survey}${said}${err}</div>`;
}

// ── RE layout L5: Egeria's layout findings beside Resource Explorer's (GET/POST /layout-compare) ──────────────────────

export const COMPARE_WORDS = {
  heading: 'Compare with Egeria',
  basis: "compares Egeria's newest folder survey of this folder with Resource Explorer's own check of the same layout · reads "
    + "only what Resource Explorer holds and reads the folder's names · writes nothing to Egeria · paths stay here",
  readFailed: (why) => `the comparison could not be read: ${why}`,
  compare: 'Compare with Egeria', comparing: 'Comparing…',
  compareHelp: "Reads Egeria's newest folder survey report as Resource Explorer stored it, reads the folder's names, and compares the "
    + 'findings. Writes nothing to Egeria.',
  signIn: 'sign in to compare',
  asOf: (when, report) => `as of ${when || 'a time not recorded'}${report ? ` · Egeria's survey of ${report}` : ''} · a past result, not the folder now`,
  egeriaOnly: { incomplete: 'Only Egeria reports this: the published layout is incomplete',
    hidden: 'Only Egeria reports this: this layout tells Resource Explorer to leave it out',
    content: "Only Egeria reports this: Resource Explorer doesn't look inside files here" },
  agree: 'Agree', knownGap: 'Known gap', disagreement: 'Disagreement',
  show: (n) => `show ${num(n)}`,
  egeriaScore: (s) => `Egeria's score ${s.score == null ? '–' : num(s.score)} (${num(s.checked)} checked, ${s.unchecked == null ? '' : `${num(s.unchecked)} not checked, `}${num(s.violations)} violations)`,
  reScore: (s) => `Resource Explorer's parity score ${s.score == null ? '–' : num(s.score)} (${num(s.checked)} checked, ${num(s.violations)} violations)`,
  /** RE's own check (its profile's own rules), which neither score above is: said beside them so the two screens'
   *  numbers are not read as one. Only from a kept run that checked this profile; never a zero filled in. */
  ownCheck: (profile, c, gaps, caught) => `Resource Explorer's own check (${profile} rules): ${num(c.percent)}%, `
    + `${num(c.findings_total)} finding${c.findings_total === 1 ? '' : 's'}`
    + (gaps || caught ? `; ${[gaps ? `the ${num(gaps)} known gap${gaps === 1 ? '' : 's'}` : '',
      caught ? `the ${num(caught)} caught under another layout-standard rule` : ''].filter(Boolean).join(' and ')} `
      + `${gaps + caught === 1 ? 'is' : 'are'} not counted in either score above` : ''),
  /** Beside the two scores when Resource Explorer's own check did not apply, so neither reads as a verdict on the data. */
  scoresNotHere: "This layout doesn't start at this folder, so neither score says how well the data follows it.",
  caught: 'Caught by Egeria under another layout-standard rule',
  caughtBy: (c) => `${c.rule || 'a rule not named'} on ${c.folder || 'a folder not named'}`,
  /** Egeria's eight kinds of violation, in words. A kind not listed here is shown as Egeria wrote it. */
  kinds: { MISSING_REQUIRED: 'missing', UNEXPECTED_FILE: 'unexpected file', UNEXPECTED_DIRECTORY: 'unexpected folder',
    TOO_MANY: 'more of these than the layout allows', MISNAMED: 'misnamed', MISSING_CONTENT_FIELD: 'a required field is missing in the file',
    INVALID_CONTENT_VALUE: "a value in the file isn't allowed", UNREADABLE_CONTENT: 'the file could not be read' },
  missingUnnamed: 'something required is missing here; its name was not recorded',
  thisFolder: 'this folder',
  only: { egeria: 'Egeria only', resource_explorer: 'Resource Explorer only' },
  fromCheck: (when) => `from Resource Explorer's check of ${when}`,
  runSurvey: "Run Egeria's folder survey (on Scouting) with layout analysis and change detection on, then compare again",
  /** The press's input is missing (step_prerequisites): said beside it; the press then asks before running it first. */
  prereqLine: (why) => `${why} · Compare offers to run Egeria's folder survey first`,
  prereqTitle: (words) => `${String(words).replace(/ · \d+ steps$/, '')}?`,
  prereqAsk: (why) => `${why}. Egeria's folder survey runs first, then Resource Explorer waits for its report (usually a few `
    + 'minutes) and compares. Egeria writes a new survey report; Compare writes nothing to Egeria.',
  prereqYes: 'Survey, then compare',
  /** Egeria's 0583 model, when it could not be compared: its findings on their own. "Conforms" is said only of a survey that checked a layout and found
   *  nothing; "no layout" (nothing bound, or no layout check) has its own words and is never a score. */
  specConforms: (s) => `Egeria: conforms · no violations in ${num(s.checked)} checks`
    + (s.unchecked ? ` (${num(s.unchecked)} not checked)` : ''),
  specViolations: (s, n) => `Egeria: ${num(n)} violation${n === 1 ? '' : 's'} in ${num(s.checked)} checks · score ${s.score == null ? '–' : num(s.score)}`
    + (s.unchecked ? ` (${num(s.unchecked)} not checked)` : ''),
  /** Egeria counts every violation but lists only the first ones (its survey's maxPathViolations, 100 by default). */
  listedOf: (n, m) => (n ? `Egeria lists the first ${num(n)} of its ${num(m)} violations; the rest are not shown here`
    : `Egeria's result lists none of its ${num(m)} violations (the survey was set to list none)`),
  specNoCount: "Egeria's result records no count of violations, so it does not say whether the folder conforms",
  specByTypeOf: (n) => `By kind, of the first ${num(n)} listed`,
  notListed: "Not in Egeria's list, which is cut short: Egeria may have found these too",
  specByType: 'By kind', specFindings: 'Egeria found',
  specLayout: (qn) => `checked against ${qn}`,
};
/** The states in which running Egeria's folder survey again is what helps. */
/** Not two_layout_checks: since Egeria #9507 every survey checks each rule on the folder, so surveying again never clears it. */
export const COMPARE_SURVEY_STATES = new Set(['no_survey', 'no_layout_check', 'no_fingerprint', 'changed']);
const whenOf = (v) => { const t = String(v || '').trim(); return /^\d{4}-\d\d-\d\dT\d\d:\d\d/.test(t) ? `${t.slice(0, 10)} ${t.slice(11, 16)} UTC` : dayOf(t); };

/** A layout's name pattern as a person reads it: `sub-{sub:[a-z]{2}}` is `sub-{sub}`. */
export function readablePattern(pattern) {
  let out = '';
  let depth = 0;                                 // braces open now; the part after a colon may have its own
  let skip = false;                              // past the colon of a {name:regex}
  const s = String(pattern || '');
  for (let i = 0; i < s.length; i += 1) {
    const c = s[i];
    if (skip && c === '\\') { i += 1; continue; }  // an escaped brace opens and closes nothing
    if (c === '{') depth += 1;
    if (c === '}' && depth) { depth -= 1; if (!depth) skip = false; }
    if (depth === 1 && c === ':') skip = true;
    if (!skip) out += c;
  }
  return out;
}

/** What a compared finding is about, and its kind in words. For a missing item Egeria gives the folder it is missing from
 *  (empty for the surveyed folder itself) and, apart from it, the name it expected there. */
function findingWords(r) {
  const W = COMPARE_WORDS;
  const path = r.offendingPath != null ? r.offendingPath : (r.path || '');
  const words = W.kinds[r.violationType] || r.violationType || r.kind || '';
  if (r.violationType !== 'MISSING_REQUIRED') return { path: path || (r.violationType ? W.thisFolder : ''), words };
  const of = (f) => (f && f.expectedPattern) || '';
  const name = readablePattern(of(r) || of(r.egeria) || of(r.resource_explorer));
  if (name) return { path: path ? `${path}/${name}` : name, words };
  const own = (r.resource_explorer && r.resource_explorer.path) || '';
  return own ? { path: own, words } : { path: path || W.thisFolder, words: W.missingUnnamed };
}

function compareListHtml(kind, label, rows, from = '') {
  const W = COMPARE_WORDS;
  const n = (rows || []).length;
  const fromHtml = from ? ` <span class="text-ink-muted" data-fs-compare-from>· ${esc(from)}</span>` : '';
  if (!n) return `<div data-fs-compare-count="${kind}"><span class="text-ink">${esc(label)}</span> ${num(0)}${fromHtml}</div>`;
  const li = rows.map((r) => {
    const { path, words } = findingWords(r);
    const tail = [words, r.only ? W.only[r.only] || r.only : '', r.gap ? `gap ${r.gap} · ${r.owner || ''}` : '',
      r.hint ? `looks like a misnamed ${r.hint.looks_like || ''}` : '', r.note || ''].filter(Boolean).join(' · ');
    return `<li>${esc(path)}${tail ? ` <span class="text-ink-muted">· ${esc(tail)}</span>` : ''}</li>`;
  }).join('');
  return `<details data-fs-compare-count="${kind}"><summary class="cursor-pointer"><span class="text-ink">${esc(label)}</span> ${num(n)}${fromHtml}
    <span class="text-ink-muted">· ${esc(W.show(n))}</span></summary><ul class="ml-s3 list-none" data-fs-compare-list="${kind}">${li}</ul></details>`;
}

/** Known gap: a count only when Resource Explorer's own check ran for this profile, labelled with that check's time (it
 *  is not tied to the tree Egeria fingerprinted); otherwise the check's own words, never "0". */
function knownGapHtml(r) {
  const W = COMPARE_WORDS;
  const basis = r.re_check;
  const known = r.counts ? r.counts.known_gap != null : true;
  if (basis && (basis.state !== 'checked' || !known)) {
    return `<div data-fs-compare-count="known_gap" data-fs-compare-gap-unknown><span class="text-ink">${esc(W.knownGap)}</span>
      <span class="text-ink-muted">· ${esc(basis.words || '')}</span></div>`;
  }
  return compareListHtml('known_gap', W.knownGap, r.known_gap, basis && basis.run_id ? W.fromCheck(whenOf(basis.run_id)) : '');
}

/** Known gaps Egeria's own report caught under another rule on a nested folder (Egeria #9507): drawn only when there
 *  are some, each naming the rule and its folder; neither score takes them in. */
function caughtHtml(r) {
  const W = COMPARE_WORDS;
  const rows = r.caught_elsewhere || [];
  if (!rows.length || !r.counts || r.counts.caught_elsewhere == null) return '';
  const li = rows.map((c) => `<li>${esc(c.path || '')} <span class="text-ink-muted">· ${esc([c.kind, c.status].filter(Boolean).join(' '))} · ${esc(W.caughtBy(c.caught_by || {}))}</span></li>`).join('');
  return `<details data-fs-compare-count="caught_elsewhere"><summary class="cursor-pointer"><span class="text-ink">${esc(W.caught)}</span> ${num(rows.length)}
    <span class="text-ink-muted">· ${esc(W.show(rows.length))}</span></summary><ul class="ml-s3 list-none" data-fs-compare-list="caught_elsewhere">${li}</ul></details>`;
}

/** What both engines found on the published layout and Resource Explorer's full check did not: never in Agree, one list per
 *  reason, drawn only when there are some. When the full check could not run, its words say what Agree then means. */
function egeriaOnlyHtml(r) {
  const full = r.full_check || {};
  if (full.state === 'not_run') return `<div class="text-state-warn" data-fs-compare-full-not-run>${esc(full.words || '')}</div>`;
  return Object.entries(COMPARE_WORDS.egeriaOnly).map(([why, label]) => {
    const rows = (r.egeria_only || []).filter((x) => (x.why in COMPARE_WORDS.egeriaOnly ? x.why : 'incomplete') === why).map(({ only, ...x }) => x);
    return rows.length ? compareListHtml(`egeria_only_${why}`, label, rows) : '';
  }).join('');
}

/** Egeria's list was cut short: how much of it there is, and what Resource Explorer found that is not in it (drawn apart
 *  from Disagreement, since Egeria may have found those too). */
function notListedHtml(r) {
  const W = COMPARE_WORDS;
  const c = r.counts || {};
  if (c.egeria_listed == null) return '';
  const rows = (r.not_listed || []).map(({ only, ...x }) => x);
  return `<div class="text-state-warn" data-fs-compare-listed-of>${esc(W.listedOf(c.egeria_listed, ((r.scores || {}).egeria || {}).violations))}</div>
    ${rows.length ? compareListHtml('not_listed', W.notListed, rows) : ''}`;
}

function compareRowHtml(p, { signedIn, busy }) {
  const W = COMPARE_WORDS;
  const id = p.profile_id || '';
  const r = p.result || {};
  const on = signedIn && !busy;
  const pre = p.prerequisite || null;
  const preAttrs = pre ? ` data-fs-compare-prereq="${esc(pre.words || '')}" data-fs-compare-why="${esc(pre.why || '')}"` : '';
  const btn = `<button type="button" data-fs-act="layout-compare" data-fs-layout-compare="${esc(id)}"${preAttrs} ${on ? '' : 'disabled'} title="${esc(W.compareHelp)}"
      class="shrink-0 cursor-pointer rounded-sm border ${on ? 'border-accent text-accent-ink' : 'border-rule-strong text-ink-muted'} bg-transparent px-2 py-[2px] text-caveat disabled:cursor-default">${esc(busy === `layout-compare:${id}` ? W.comparing : W.compare)}</button>`;
  const preLine = pre ? `<div class="ml-s3 text-provenance text-state-warn" data-fs-compare-prereq-line>${esc(W.prereqLine(pre.why || ''))}</div>` : '';
  const controls = `${preLine}<div class="ml-s3 mt-[2px] flex flex-wrap items-baseline gap-s2">${btn}${signedIn ? '' : `<span class="text-provenance text-ink-muted">${esc(W.signIn)}</span>`}</div>`;
  const head = `<span class="text-caveat text-ink">${esc(id)}${p.profile_version ? ` ${esc(p.profile_version)}` : ''}</span>`;
  if (!p.stored) {
    return `<div data-fs-compare-row="${esc(id)}" data-fs-compare-state="${esc(p.state || '')}" class="mt-[2px]">${head}
      <span class="text-provenance text-ink-muted" data-fs-compare-words> · ${esc(p.words || '')}</span>${controls}</div>`;
  }
  const asOf = `<div class="ml-s3 text-provenance text-ink-muted" data-fs-compare-as-of>${esc(W.asOf(whenOf(p.compared_at), whenOf(p.report_time)))}</div>`;
  if (p.state === 'specification') return specificationRowHtml(p, r, head, asOf, controls);
  if (!r.compared) {
    const again = COMPARE_SURVEY_STATES.has(p.state) ? `<div class="ml-s3 text-provenance text-ink-muted" data-fs-compare-run-survey>${esc(W.runSurvey)}</div>` : '';
    return `<div data-fs-compare-row="${esc(id)}" data-fs-compare-state="${esc(p.state || '')}" class="mt-[2px]">${head}
      <span class="text-provenance text-state-warn" data-fs-compare-words> · ${esc(r.words || p.state || '')}</span>${asOf}${again}${controls}</div>`;
  }
  const scores = r.scores || {};
  const formula = (s) => (s && s.formula ? ` <span class="text-ink-muted">· ${esc(s.formula)}</span>` : '');
  const check = r.re_check && r.re_check.state === 'checked' ? r.re_check.check : null;
  const ownCheck = check && typeof check.percent === 'number' && typeof check.findings_total === 'number'
    ? `<div class="text-ink-muted" data-fs-compare-score="own_check">${esc(W.ownCheck(p.profile_id, check, (r.counts || {}).known_gap || 0,
      (r.counts || {}).caught_elsewhere || 0))}</div>` : '';
  const notHere = r.re_check && r.re_check.state === 'not_here'
    ? `<div class="text-state-warn" data-fs-compare-scores-not-here>${esc(W.scoresNotHere)}</div>` : '';
  const scoreLines = `<div class="ml-s3 text-provenance" data-fs-compare-scores>${notHere}
      <div data-fs-compare-score="egeria">${esc(W.egeriaScore(scores.egeria || {}))}${formula(scores.egeria)}</div>
      ${scores.resource_explorer_parity ? `<div data-fs-compare-score="resource_explorer">${esc(W.reScore(scores.resource_explorer_parity))}${formula(scores.resource_explorer_parity)}</div>` : ''}${ownCheck}
      ${r.looked_note ? `<div class="text-state-warn" data-fs-compare-note="looked_note">${esc(r.looked_note)}</div>` : ''}
      ${r.layout_specification ? `<div class="text-ink-muted" data-fs-compare-spec-layout>${esc(W.specLayout(r.layout_specification))}</div>` : ''}</div>`;
  const notes = ['layout_note', 'count_note', 'cross_check_note'].filter((k) => r[k])
    .map((k) => `<div class="ml-s3 text-provenance text-state-warn" data-fs-compare-note="${k}">${esc(r[k])}</div>`).join('');
  const lists = `<div class="ml-s3 text-provenance" data-fs-compare-lists>
      ${compareListHtml('agree', W.agree, r.agree)}${egeriaOnlyHtml(r)}${knownGapHtml(r)}${caughtHtml(r)}${compareListHtml('disagreement', W.disagreement, r.disagreement)}${notListedHtml(r)}</div>`;
  return `<div data-fs-compare-row="${esc(id)}" data-fs-compare-state="${esc(p.state || '')}" class="mt-[2px]">${head}${asOf}${lists}${scoreLines}${notes}${controls}</div>`;
}

/** A survey of Egeria's folder layout specification (0583) that could not be compared: Egeria's findings alone, and the
 *  words say why. Every kind is listed with its count, 0 included,
 *  since such a survey checks each one. */
function specificationRowHtml(p, r, head, asOf, controls) {
  const W = COMPARE_WORDS;
  const s = (r.scores || {}).egeria || {};
  const findings = r.findings || [];
  // Egeria's own count, never the length of its list: the list can be cut short, or be empty under a count of 40.
  const total = s.violations != null ? s.violations : (findings.length || null);
  const capped = total != null && findings.length < total;
  const verdict = total == null ? `<div class="text-state-warn" data-fs-compare-spec-verdict="not_recorded">${esc(W.specNoCount)}</div>`
    : total ? `<div class="text-state-warn" data-fs-compare-spec-verdict="violations">${esc(W.specViolations(s, total))}</div>`
    : `<div class="text-ink" data-fs-compare-spec-verdict="conforms">${esc(W.specConforms(s))}</div>`;
  const byType = Object.entries(r.by_violation_type || {}).filter(([, n]) => n || !capped)
    .map(([k, n]) => `<li data-fs-compare-spec-type="${esc(k)}">${esc(W.kinds[k] || k)} <span class="text-ink-muted">· ${num(n)}</span></li>`).join('');
  const rows = findings.map((f) => ({ ...f, note: f.ruleId ? `rule ${f.ruleId}` : '' }));
  return `<div data-fs-compare-row="${esc(p.profile_id || '')}" data-fs-compare-state="specification" class="mt-[2px]">${head}${asOf}
    <div class="ml-s3 text-provenance" data-fs-compare-spec>${verdict}
      ${r.layout_specification ? `<div class="text-ink-muted" data-fs-compare-spec-layout>${esc(W.specLayout(r.layout_specification))}</div>` : ''}
      ${capped ? `<div class="text-state-warn" data-fs-compare-listed-of>${esc(W.listedOf(findings.length, total))}</div>` : ''}
      ${byType && total != null ? `<details data-fs-compare-spec-types><summary class="cursor-pointer"><span class="text-ink">${esc(capped ? W.specByTypeOf(findings.length) : W.specByType)}</span></summary><ul class="ml-s3 list-none">${byType}</ul></details>` : ''}
      ${findings.length || total === 0 ? compareListHtml('egeria_findings', W.specFindings, rows) : ''}
      <div class="text-ink-muted" data-fs-compare-words>${esc(r.words || '')}</div>
      ${COMPARE_SURVEY_STATES.has(r.reason_state) ? `<div class="text-ink-muted" data-fs-compare-run-survey>${esc(W.runSurvey)}</div>` : ''}</div>${controls}</div>`;
}

/** The "Compare with Egeria" part of the layout section: one row per chosen profile, from the STORED comparison (as of
 *  when it ran, never the folder now). Counts first, lists on demand, both scores with their formulas and never blended,
 *  and each absence state in its own words, never "0 disagreements". Nothing is drawn when no profile is chosen. */
export function layoutCompareHtml(ui) {
  const W = COMPARE_WORDS;
  const cmp = ui.compare;
  const head = `<div class="mt-s3 text-caveat text-ink">${esc(W.heading)}</div><div class="text-provenance text-ink-muted">${esc(W.basis)}</div>`;
  const err = ui.compareError ? `<div data-fs-compare-error class="mt-[2px] text-provenance text-state-warn">${esc(ui.compareError)}</div>` : '';
  if (!cmp) return ui.compareReadError
    ? `<div data-fs-compare>${head}<div data-fs-compare-read-failed class="mt-[2px] text-provenance text-state-warn">${esc(W.readFailed(ui.compareReadError))}</div></div>` : '';
  if (!(cmp.profiles || []).length) return '';
  const opts = { signedIn: ui.signedIn, busy: ui.compareBusy || '' };
  return `<div data-fs-compare>${head}${cmp.profiles.map((p) => compareRowHtml(p, opts)).join('')}${err}</div>`;
}

// ── The units the newest check recognised (GET /layout-units) ─────────────────────────────────────────────────────────

export const UNITS_WORDS = {
  heading: 'Units recognised',
  readFailed: (why) => `the recognised units could not be read: ${why}`,
  show: (n) => `show ${num(n)}`,
  more: (n) => `and ${num(n)} more`,
  from: (walk) => `from the file detail of ${walk}`,
  notChosen: 'no longer chosen',
  basis: 'from names only · stays in Resource Explorer · nothing published',
};
/** How many units of each profile the card asks for and draws; the counts are always whole. */
export const UNITS_SHOWN = 200;

function unitHtml(u) {
  const values = Object.entries(u.tokens || {}).map(([k, v]) => `${k} ${v}`).join(', ');
  return `<li data-fs-unit="${esc(u.kind || '')}"${u.part_of ? ' class="ml-s3"' : ''}>${esc(u.path || '')} <span class="text-ink-muted">· ${esc([u.label, values].filter(Boolean).join(' · '))}</span></li>`;
}

function unitsProfileHtml(p) {
  const W = UNITS_WORDS;
  const head = `<span class="text-ink">${esc(p.profile_id || '')}</span>${p.version ? ` <span class="text-ink-muted">${esc(p.version)}</span>` : ''}`;
  const warn = !['recognised', 'none', 'profile_not_run'].includes(p.state);
  const note = [p.walk_run ? W.from(dayOf(p.walk_run)) : '', p.chosen === false ? W.notChosen : ''].filter(Boolean).join(' · ');
  const line = `${head} · <span data-fs-units-words class="${warn ? 'text-state-warn' : 'text-ink'}">${esc(p.words || '')}</span>${note ? ` <span class="text-ink-muted">· ${esc(note)}</span>` : ''}`;
  const open = `data-fs-units-profile="${esc(p.profile_id || '')}" data-fs-units-state="${esc(p.state || '')}" class="mt-[2px]"`;
  const units = p.units || [];
  if (!units.length) return `<div ${open}>${line}</div>`;
  return `<details ${open}><summary class="cursor-pointer">${line} <span class="text-ink-muted">· ${esc(W.show(units.length))}</span></summary>
    <ul class="ml-s3 list-none">${units.map(unitHtml).join('')}${p.more ? `<li class="text-ink-muted" data-fs-units-more>${esc(W.more(p.more))}</li>` : ''}</ul></details>`;
}

/** One line per profile ("2 campaigns, 66 design points recognised") with the list folded under it, or in the route's
 *  words why there is nothing to list. `units` = GET /layout-units, or null when it could not be read (`error` says why). */
export function unitsHtml(units, error) {
  const W = UNITS_WORDS;
  if (!units || !units.state) return error ? `<div data-fs-units data-fs-units-state="unreadable" class="mt-s2 text-provenance text-state-warn">${esc(W.readFailed(error))}</div>` : '';
  const top = units.words ? `<div data-fs-units-words class="ml-s3 text-ink-muted">${esc(units.words)}</div>` : '';
  return `<div data-fs-units data-fs-units-state="${esc(units.state)}" class="mt-s2 text-provenance">
    <div class="text-caveat text-ink">${esc(W.heading)}</div><div class="text-ink-muted">${esc(W.basis)}</div>${top}<div class="ml-s3">${(units.profiles || []).map(unitsProfileHtml).join('')}</div></div>`;
}

// ── RE layout L3: drift between the two newest kept checks (GET /layout-drift) ────────────────────────────────────────

export const DRIFT_WORDS = {
  heading: 'Since the earlier check',
  readFailed: (why) => `drift could not be read: ${why}`,
  more: (n) => `and ${num(n)} more`,
  newLabel: 'new', resolvedLabel: 'resolved', changedLabel: 'changed',
  basis: 'this comparison stays in Resource Explorer',
};
/** How many entries of each list the card draws; the route caps at 200 and the counts are always whole. */
export const DRIFT_SHOWN = 20;

function driftListHtml(label, items, more, kind) {
  const W = DRIFT_WORDS;
  if (!(items || []).length) return '';
  const shown = items.slice(0, DRIFT_SHOWN);
  const rest = (items.length - shown.length) + (Number(more) || 0);
  const li = shown.map((f) => `<li>${esc(f.path || '')}${f.rule_id ? ` <span class="text-ink-muted">· ${esc(f.rule_id)}</span>` : ''}${f.status ? ` <span class="text-ink-muted">· ${esc(f.status)}</span>` : ''}</li>`).join('');
  return `<div data-fs-drift-list="${kind}" class="ml-s3"><span class="text-ink">${esc(label)}</span>
    <ul class="ml-s3 list-none">${li}${rest > 0 ? `<li class="text-ink-muted" data-fs-drift-more>${esc(W.more(rest))}</li>` : ''}</ul></div>`;
}

/** One profile's drift row: its id, version and words; for a compared profile with changes, the new, resolved and changed
 *  lists. The words come from the route and name each reason the two checks were not compared. */
export function driftProfileHtml(p) {
  const W = DRIFT_WORDS;
  const head = `<span class="text-ink">${esc(p.profile_id || '')}</span>${p.version ? ` <span class="text-ink-muted">${esc(p.version)}</span>` : ''}`;
  const warn = p.state !== 'compared' && p.state !== 'first' && p.state !== 'recognised_only';
  const words = `<span class="${warn ? 'text-state-warn' : 'text-ink-muted'}">${esc(p.words || '')}</span>`;
  const lists = p.state === 'compared'
    ? driftListHtml(W.newLabel, p.new, p.new_more, 'new') + driftListHtml(W.resolvedLabel, p.resolved, p.resolved_more, 'resolved')
      + driftListHtml(W.changedLabel, p.changed_items, 0, 'changed')
    : '';
  return `<div data-fs-drift-profile="${esc(p.profile_id || '')}" data-fs-drift-state="${esc(p.state || '')}" class="mt-[2px]">${head} · ${words}${lists}</div>`;
}

/** The drift block under the stored result. `drift` = GET /layout-drift, or null when it could not be read (`error` says
 *  why). Never an empty block with no words. */
export function driftHtml(drift, error) {
  const W = DRIFT_WORDS;
  if (!drift) {
    if (!error) return '';
    return `<div data-fs-drift data-fs-drift-state="unreadable" class="mt-s2 text-provenance text-state-warn">${esc(W.readFailed(error))}</div>`;
  }
  const when = [drift.earlier_run ? `the check of ${dayOf(drift.earlier_run)}` : '', drift.latest_run ? `the check of ${dayOf(drift.latest_run)}` : '']
    .filter(Boolean).join(' to ');
  const frame = [when, drift.retention || '', W.basis].filter(Boolean).join(' · ');
  const top = drift.words ? `<div data-fs-drift-words class="ml-s3 ${drift.state === 'first' ? 'text-ink-muted' : 'text-state-warn'}">${esc(drift.words)}</div>` : '';
  const rows = (drift.profiles || []).map(driftProfileHtml).join('');
  return `<div data-fs-drift data-fs-drift-state="${esc(drift.state || '')}" class="mt-s2 text-provenance">
    <div class="text-caveat text-ink">${esc(W.heading)}</div><div class="text-ink-muted">${esc(frame)}</div>${top}<div class="ml-s3">${rows}</div></div>`;
}

/** Wire the checkboxes inside `host`: a change updates `draft` (a Set, mutated), the cap, the status words and the Save and
 *  Check buttons in place, with no repaint (the card keeps its scroll and focus). `walkKept` and `step` are as in
 *  layoutBodyHtml. */
export function wireLayoutPicks(host, { data, draft, signedIn, step, walkKept }) {
  const W = LAYOUT_WORDS;
  const picks = [...host.querySelectorAll('[data-fs-layout-pick]')];
  const refresh = () => {
    const full = draft.size >= LAYOUT_PROFILE_CAP;
    picks.forEach((p) => { p.disabled = !signedIn || (!draft.has(p.dataset.fsLayoutPick) && full); });
    const dirty = layoutDirty(data, draft);
    const saved = (data.chosen || []).length;
    const status = host.querySelector('[data-fs-layout-status]');
    if (status) status.textContent = dirty ? W.unsaved(draft.size) : saved ? W.saved(saved, dayOf(data.changed_at)) : '';   // W2b F-3: the answer says it
    const save = host.querySelector('[data-fs-act="layout-save"]');
    if (save) { save.disabled = !(signedIn && dirty); save.parentElement.hidden = !dirty; }
    const check = host.querySelector('[data-fs-act="layout-check"]');
    const why = checkWhyOf({ step, saved, dirty, walkKept });
    if (check) check.disabled = !(step && step.installed && !why);
    const line = host.querySelector('[data-fs-layout-why]');
    if (line) line.textContent = whyOf(signedIn, why);
  };
  picks.forEach((p) => p.addEventListener('change', () => {
    if (p.checked) draft.add(p.dataset.fsLayoutPick); else draft.delete(p.dataset.fsLayoutPick);
    refresh();
  }));
}

/* ── RE layout L2: profiles suggested from the walk's names (the `fs_layout_suggest` step) ──────────────────────────────
 *
 * Shown above the chooser. Nothing is chosen until the owner presses Choose, and Choose saves through the same
 * PUT /layout-profiles as Save (the same choice event, the same validation). The words say "suggested from names", never
 * "detected" or "is a"; the generic fallback is never offered as a fit; building blocks never appear (the step drops
 * them). Profiles a pyegeria without `search_dirs` cannot rank are named as "not suggested yet", never left out. */

export const SUGGEST_STEP = 'fs_layout_suggest';

export const SUGGEST_WORDS = {
  heading: 'Suggested from names',
  press: 'Suggest from names',
  pressing: 'Suggesting…',
  pressHelp: "Ranks the layout profiles against the newest file detail's names. Opens no file; chooses nothing; publishes nothing.",
  pressOffWalk: 'Suggest is off: detail every file first',
  notRun: 'not suggested yet: press Suggest from names',
  notRead: 'the stored suggestions could not be read',
  namesRead: (date) => `names read from the file detail of ${date}`,
  choose: 'Choose',
  chosen: 'chosen',
  chooseHelp: (ids) => `Add ${ids.join(' and ')} to this file system's saved choice (nothing else changes)`,
  chooseOffSignIn: 'sign in to choose',
  chooseOffFull: (cap) => `at most ${cap} profiles can be chosen; remove one below first`,
  fit: (word) => `fit: ${word}`,
  composition: 'together',
  yours: 'yours',
  trellis: 'trellis',
  fallback: (id) => `${id} is the fallback, not a fit`,
  notYetYours: (ids) => `your own profiles are not suggested yet (${ids.join(', ')}): choose them by hand below`,
  notLoaded: (id, why) => `not ranked: ${id} · ${why}`,
};

const FIT_BARS = { strong: '▮▮▮', some: '▮▮▯', weak: '▮▯▯' };

/** The step's entry in the card's `view.derived`, or null. */
export function suggestStepOf(derived) {
  return ((derived && derived.steps) || []).find((s) => s.step === SUGGEST_STEP || s.analysis_id === SUGGEST_STEP) || null;
}

const parseJson = (raw, empty) => {
  if (raw === undefined || raw === null || raw === '') return empty;
  try { return typeof raw === 'string' ? JSON.parse(raw) : raw; } catch { return undefined; }
};

/** The stored suggestions: { suggestions, fallback, notYet, notLoaded }, or null when any part cannot be read. */
export function parseSuggestions(result) {
  const v = (result && result.values) || {};
  const out = { suggestions: parseJson(v.Suggestions, []), fallback: parseJson(v.Fallback, null),
    notYet: parseJson(v['Not Suggested Yet'], {}), notLoaded: parseJson(v['Not Loaded'], []) };
  if (!Array.isArray(out.suggestions) || !Array.isArray(out.notLoaded) || out.notYet === undefined || out.fallback === undefined) return null;
  return out;
}

function suggestionHtml(s, chosen, signedIn, busy) {
  const W = SUGGEST_WORDS;
  const ids = Array.isArray(s.choose) ? s.choose : [];
  const already = ids.length && ids.every((i) => chosen.has(i));
  const adds = ids.filter((i) => !chosen.has(i)).length;
  const full = chosen.size + adds > LAYOUT_PROFILE_CAP;
  const off = !!busy || already || !signedIn || full || !ids.length;
  const why = already ? '' : !signedIn ? W.chooseOffSignIn : full ? W.chooseOffFull(LAYOUT_PROFILE_CAP) : W.chooseHelp(ids);
  const badge = s.source === 'yours' ? W.yours : s.source === 'trellis' ? W.trellis : s.kind === 'composition' ? W.composition : '';
  const version = s.version ? ` ${s.version}` : '';
  return `<li class="py-[1px] text-caveat" data-fs-suggest-row="${esc(s.profile_id)}" data-fs-suggest-kind="${esc(s.kind || 'profile')}" data-fs-suggest-source="${esc(s.source || '')}">
    <span class="font-glyph text-accent-ink" aria-hidden="true">${esc(FIT_BARS[s.fit] || '▯▯▯')}</span>
    <span class="text-ink">${esc(s.profile_id)}${esc(version)}</span>${badge ? ` <span class="text-provenance text-accent-ink" data-fs-suggest-badge>${esc(badge)}</span>` : ''}
    <span class="text-provenance text-ink-muted" data-fs-suggest-fit>${esc(W.fit(s.fit || 'weak'))}</span>
    <button type="button" data-fs-act="layout-choose" data-fs-layout-choose="${esc(ids.join(','))}" ${off ? 'disabled' : ''} title="${esc(why)}"
      class="ml-s2 shrink-0 cursor-pointer rounded-sm border ${off ? 'border-rule-strong text-ink-muted' : 'border-accent text-accent-ink'} bg-transparent px-2 py-[1px] text-caveat disabled:cursor-default">${esc(already ? W.chosen : W.choose)}</button>
    <div class="ml-s3 text-provenance text-ink-muted" data-fs-suggest-reasons>${(s.reasons || []).map((r) => esc(r)).join(' · ')}</div></li>`;
}

/** The suggestions block. `ui` = { suggest (the step's derived entry), data (GET /layout-profiles), signedIn, busy,
 *  suggestWalkKept (a walk has kept rows the step can read) }. */
export function suggestionsHtml(ui) {
  const W = SUGGEST_WORDS;
  const { suggest: step, data, signedIn, busy } = ui || {};
  const walkKept = ui && ui.suggestWalkKept !== undefined ? ui.suggestWalkKept : !!(ui && ui.walkKept);
  if (!step) return '';
  const pressOn = !busy && step.installed && walkKept;
  const press = `<button type="button" data-fs-act="layout-suggest" ${pressOn ? '' : 'disabled'} title="${esc(walkKept ? W.pressHelp : W.pressOffWalk)}"
    class="shrink-0 cursor-pointer rounded-sm border ${pressOn ? 'border-accent text-accent-ink' : 'border-rule-strong text-ink-muted'} bg-transparent px-2 py-[2px] text-caveat disabled:cursor-default">${esc(busy === 'layout-suggest' ? W.pressing : W.press)}</button>`;
  const head = `<div class="flex flex-wrap items-baseline gap-s2"><span class="text-caveat text-ink">${esc(W.heading)}</span>${press}</div>`;
  let body;
  if (!step.installed) {
    body = `<div class="text-provenance text-state-warn" data-fs-suggest-state="not_installed">${esc(step.missing_reason || '')}</div>`;
  } else if (!step.run || !(step.results || []).length) {
    body = `<div class="text-provenance text-ink-muted" data-fs-suggest-state="not_run">${esc(walkKept ? W.notRun : W.pressOffWalk)}</div>`;
  } else {
    const r = step.results[0];
    const v = r.values || {};
    const parsed = parseSuggestions(r);
    const when = dayOf(v.asOf);
    const frame = `<div class="text-provenance text-ink-muted" data-fs-suggest-frame>${esc([ui.suggestHasRow && r.state !== 'measured' ? '' : plainWords(r.summary || ''), when ? W.namesRead(when) : '',
      v['Walk Capped'] === 'yes' ? LAYOUT_WORDS.cappedNote : ''].filter(Boolean).join(' · '))}</div>`;
    if (r.state === 'not_established' || r.state === 'not_applicable') {
      body = `<div data-fs-suggest-state="${esc(r.state)}">${frame}${r.reason && !ui.suggestHasRow ? `<div class="ml-s3 text-provenance text-ink-muted">${esc(r.reason)}</div>` : ''}</div>`;
    } else if (parsed === null) {
      body = `<div data-fs-suggest-state="unreadable">${frame}<div class="text-provenance text-state-warn">${esc(W.notRead)}</div></div>`;
    } else {
      const chosen = new Set((data && data.chosen) || []);
      const list = parsed.suggestions.length
        ? `<ul class="m-0 list-none p-0" data-fs-suggest-list>${parsed.suggestions.map((s) => suggestionHtml(s, chosen, signedIn, busy)).join('')}</ul>` : '';
      const fb = !parsed.suggestions.length && parsed.fallback
        ? `<div class="ml-s3 text-provenance text-ink-muted" data-fs-suggest-fallback>${esc(W.fallback(parsed.fallback.profile_id))}</div>` : '';
      const ny = parsed.notYet || {};
      // W2b part 5 (F-4): trellis's own profiles are trellis's business, not the folder's: only the person's own are said.
      const notYet = [(ny.yours || []).length ? W.notYetYours(ny.yours) : '']
        .filter(Boolean).map((t) => `<div class="ml-s3 text-provenance text-state-warn" data-fs-suggest-not-yet>${esc(t)}</div>`).join('');
      const gone = parsed.notLoaded.map((x) => `<div class="ml-s3 text-provenance text-ink-muted" data-fs-suggest-not-loaded="${esc(x.profile_id)}">${esc(W.notLoaded(x.profile_id, x.reason || ''))}</div>`).join('');
      body = `<div data-fs-suggest-state="${esc(r.state)}">${frame}${list}${fb}${notYet}${gone}</div>`;
    }
  }
  return `<div class="mt-s2" data-fs-suggest>${head}${body}</div>`;
}
