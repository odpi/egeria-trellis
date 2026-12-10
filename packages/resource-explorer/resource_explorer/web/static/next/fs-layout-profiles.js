/* The "Layout profiles" section of a file system's Survey card (F1 step 2, stage B).
 *
 * What it shows, from RE's own rows only: the layout profiles the owner can choose (GET /layout-profiles), the choice
 * saved for this file system, and the stored result of the `fs_layout_conformance` step (the card's `view.derived`).
 * Nothing here calls Egeria, opens a file or publishes: the step reads the names and sizes on the newest walk's
 * per-file rows, and its example paths stay in Resource Explorer.
 *
 * Pure rendering plus one small wiring helper. The card (fs-survey.js) owns the section frame, the presses and the reads;
 * this module owns the words. Never a silent zero or a silent pass: every absence is said in the step's own words, a
 * profile that declares no conformance checks is "recognised only" (never conformant, never a score), and a result the
 * card cannot read says so instead of drawing nothing. */

import { esc } from '/static/next/app.js';

export const LAYOUT_STEP = 'fs_layout_conformance';
/** The most profiles chosen at once (the server's own cap). */
export const LAYOUT_PROFILE_CAP = 5;

export const LAYOUT_WORDS = {
  heading: 'Layout profiles',
  basis: "Checks the names and sizes on the newest walk against the layout profiles you choose. No file is opened and no content is read; the result stays here and is never published.",
  choose: (cap) => `Choose how this file system should be laid out (up to ${cap})`,
  scored: 'checks conformance',
  yours: 'yours',
  yoursHelp: (path) => `one of your own profiles${path ? `: ${path}` : ''}`,
  cannotChoose: 'cannot be chosen',
  recogniseOnly: 'recognises only',
  save: 'Save choice',
  saving: 'Saving…',
  check: 'Check layout',
  checking: 'Checking…',
  saved: (n, date) => `${n} chosen${date ? ` · saved ${date}` : ''}`,
  noneChosen: 'none chosen',
  unsaved: (n) => `${n} selected · not saved yet`,
  signInToSave: 'Save is off: sign in to save a choice',
  saveHelp: 'Stores your choice for this file system. Nothing is checked until you press Check layout.',
  checkHelp: "Checks the newest walk's file names and sizes against the saved profiles. Opens no file; stores the result here; publishes nothing.",
  checkOffNone: 'Check layout is off: choose at least one profile and save the choice',
  checkOffUnsaved: 'Check layout is off: save the choice first',
  checkOffWalk: 'Check layout is off: no walk has kept its per-file rows yet',
  notRun: 'not checked yet',
  notRead: 'the stored result could not be read',
  readFailed: (why) => `the layout profiles could not be read: ${why}`,
  unreadable: 'unreadable',
  recognisedOnly: 'recognised only · this profile sets no conformance checks',
  contentNote: 'not checked: no file content is read',
  cappedNote: 'the walk was capped, so this is the walked part only',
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
      // Never hidden: listed with the recognizer's own reason, with no checkbox, so it cannot be chosen.
      return `<li class="py-[1px] text-caveat text-ink-muted" data-fs-layout-profile-row="${esc(p.id)}" data-fs-layout-source="${esc(p.source || '')}" data-fs-layout-unavailable>
        <span>${esc(p.id)}</span>${yours} <span class="text-state-warn">· ${esc(W.cannotChoose)}</span>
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

const ruleHtml = (r) => `<div class="ml-s3" data-fs-layout-rule="${esc(r.rule_id)}">
    <span class="text-ink">${esc(r.rule_id)}</span> <span class="text-ink-muted">· ${esc(r.kind)} · ${esc(r.status)} · ${num(r.count)}</span>${
  (r.examples || []).length ? `<div class="ml-s3 text-provenance text-ink-muted">${(r.examples || []).map((e) => esc(e)).join(' · ')}${r.more ? ` · ${esc(LAYOUT_WORDS.more(r.more))}` : ''}</div>` : ''}</div>`;

function blockHtml(b) {
  const W = LAYOUT_WORDS;
  const head = `<span class="font-medium text-ink">${esc(b.profile_id)}${b.version ? ` ${esc(b.version)}` : ''}</span>`;
  if (b.state === 'checked') {
    const rules = (b.rules || []).map(ruleHtml).join('');
    const stats = `checked ${num(b.checked)} · conformant ${num(b.conformant)} · findings ${num(b.findings_total)}`;
    return `<div data-fs-layout-block="${esc(b.profile_id)}" data-fs-layout-state="checked" class="mt-s2">
      ${head} · <span data-fs-layout-headline>${esc(b.headline || '')}</span>
      <div class="ml-s3 text-provenance text-ink-muted">${esc(stats)}${b.not_checked_files ? ` · ${num(b.not_checked_files)} files this profile does not check` : ''}</div>
      ${rules}${b.rules_more ? `<div class="ml-s3 text-provenance text-ink-muted">${esc(W.moreGroups(b.rules_more))}</div>` : ''}
      <div class="ml-s3 text-provenance text-ink-muted">content fields ${esc(b.content_fields || W.contentNote)}</div></div>`;
  }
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
export function layoutResultHtml(step) {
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
  const frame = [walk ? `from the walk of ${walk}` : '', v['Files Walked'] !== undefined && v['Files Walked'] !== '' ? `${num(Number(v['Files Walked']))} files walked` : '',
    v['Walk Capped'] === 'yes' ? W.cappedNote : '', v['Reach Words'] || '', 'names and sizes only · no file opened · nothing published']
    .filter(Boolean).join(' · ');
  const summaryLine = r.summary ? `<div data-fs-layout-summary class="ml-s3">${esc(r.summary)}</div>` : '';
  const reason = absent && r.reason ? `<div class="ml-s3 text-ink-muted">${esc(r.reason)}</div>` : '';
  const body = blocks === null
    ? `<div class="ml-s3 text-state-warn" data-fs-layout-unreadable>${esc(W.notRead)}</div>`
    : blocks.map(blockHtml).join('');
  const note = v[RULES_NOTE_KEY] ? `<div class="ml-s3 text-provenance text-ink-muted">${esc(v[RULES_NOTE_KEY])}</div>` : '';
  return `<div data-fs-layout-result data-fs-layout-result-state="${esc(r.state || 'no_envelope')}" class="mt-s2 text-provenance">
    <div>${state}${frame ? ` <span class="text-ink-muted">· ${esc(frame)}</span>` : ''}</div>${summaryLine}${reason}${body}${note}</div>`;
}

/** The section's body. `ui` = { data, error, draft, signedIn, busy, step, walkKept }. `data` is GET /layout-profiles, or
 *  null while it could not be read (then `error` says why and nothing else is drawn but the result). */
export function layoutBodyHtml(ui) {
  const W = LAYOUT_WORDS;
  const { data, error, draft, signedIn, busy, step, walkKept } = ui;
  const basis = `<div class="text-provenance text-ink-muted">${esc(W.basis)}</div>`;
  if (!data) {
    return `<div data-fs-layout>${basis}<div data-fs-layout-error class="mt-s2 text-provenance text-state-warn">${esc(W.readFailed(error || 'unreadable'))}</div>${layoutResultHtml(step)}</div>`;
  }
  const dirty = layoutDirty(data, draft);
  const saved = (data.chosen || []).length;
  const status = dirty ? W.unsaved(draft.size) : saved ? W.saved(saved, dayOf(data.changed_at)) : W.noneChosen;
  const saveOn = !busy && signedIn && dirty;
  const installed = !!(step && step.installed);
  const checkWhy = checkWhyOf({ step, saved, dirty, walkKept });
  const checkOn = !busy && installed && !checkWhy;
  const btn = (act, label, on, help) => `<button type="button" data-fs-act="${act}" ${on ? '' : 'disabled'} title="${esc(help)}"
    class="shrink-0 cursor-pointer rounded-sm border ${on ? 'border-accent text-accent-ink' : 'border-rule-strong text-ink-muted'} bg-transparent px-2 py-[2px] text-caveat disabled:cursor-default">${esc(label)}</button>`;
  return `<div data-fs-layout>${basis}
    <div class="mt-s2 text-caveat text-ink">${esc(W.choose(LAYOUT_PROFILE_CAP))}</div>
    ${profilesDirHtml(data.profiles_dir)}
    ${profileListHtml(data, draft, signedIn)}
    <div class="mt-s2 flex flex-wrap items-baseline gap-s2">
      <span data-fs-layout-status class="text-caveat text-ink-muted">${esc(status)}</span>
      ${btn('layout-save', busy === 'layout-save' ? W.saving : W.save, saveOn, W.saveHelp)}
      ${btn('layout-check', busy === 'layout-check' ? W.checking : W.check, checkOn, W.checkHelp)}
    </div>
    <div data-fs-layout-why class="mt-[2px] text-provenance text-ink-muted">${esc(whyOf(signedIn, checkWhy))}</div>
    ${error ? `<div data-fs-layout-error class="mt-[2px] text-provenance text-state-warn">${esc(error)}</div>` : ''}
    ${layoutResultHtml(step)}</div>`;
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
    if (status) status.textContent = dirty ? W.unsaved(draft.size) : saved ? W.saved(saved, dayOf(data.changed_at)) : W.noneChosen;
    const save = host.querySelector('[data-fs-act="layout-save"]');
    if (save) save.disabled = !(signedIn && dirty);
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
