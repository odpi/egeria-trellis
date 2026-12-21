/* Home's "Needs you", grouped by what to do, and the one press for a whole group (W2c H4).
 *
 * A group is the cards whose own press says the same thing ("Survey again", "Publish"). Two of them can be started
 * together: Survey again and Match data classes (project owner, 2026-12-21). The press opens a window that lists each
 * resource with a tick box and what its run takes; nothing starts until the person confirms. The page then starts them
 * one at a time, each by the card's own press, and says what it did with every one. Publish stays one at a time.
 *
 * Pure functions and the window; start-view.js owns the cards and starts each run. */
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

/** A group shows this many rows, then "Show all N". */
export const GROUP_LIMIT = 6;
export const FOLDS_KEY = 're.start.groups.closed';
/** The two presses that can start a whole group. */
export const GROUP_PRESSES = { survey_again: 'Survey again', match: 'Match data classes' };

const n = (x) => Number(x).toLocaleString('en-US');
const minutes = (s) => (s < 60 ? 'under a minute' : `about ${n(Math.round(s / 60))} minute${Math.round(s / 60) === 1 ? '' : 's'}`);
export const GROUP_WORDS = {
  choose: (words) => `${words}: choose resources…`,
  chooseHelp: 'Lists each one with what it takes. Nothing starts until you confirm.',
  running: 'A group is running. Wait for it to end, or stop it above.',
  title: (words) => `${words}: which resources?`,
  how: 'They run one at a time. Stay on this page: if you leave it, the ones not started yet are not started.',
  reading: 'reading what it takes…',
  signIn: 'sign in to survey it',
  unread: (why) => `could not be read, so it is left out: ${why}`,
  asks: 'takes long or its time is not known, so it is not ticked',
  start: (words, count) => (count ? `${words}: start ${n(count)}` : 'Nothing ticked'),
  total: (seconds, timed, count) => (!count ? '' : !timed ? 'None of these has been timed here yet.'
    : timed === count ? `${minutes(seconds)[0].toUpperCase()}${minutes(seconds).slice(1)} in all.`
      : `${minutes(seconds)[0].toUpperCase()}${minutes(seconds).slice(1)} for the ${n(timed)} that could be timed; ${n(count - timed)} not timed yet.`),
  cancel: 'Cancel',
  progress: (words, i, count, name) => `${words}: ${n(i)} of ${n(count)} · ${name}`,
  stop: 'Stop after this one',
  stopping: 'Stopping after this one',
  ended: (words, done, failed, skipped, left) => `${words}: ${[`${n(done)} done`, failed ? `${n(failed)} failed` : '',
    skipped ? `${n(skipped)} skipped` : '', left ? `${n(left)} not started` : ''].filter(Boolean).join(' · ')}`,
  close: 'Close',
  noLonger: 'it no longer needs this',
  already: 'a run is already going',
  changed: 'what it needs has changed since you chose it',
};

const ORDER = ['review', 'overview', 'survey_again', 'reimport', 'match', 'publish'];
const WORDS = { review: 'Review', overview: 'Get a quick overview', survey_again: 'Survey again', reimport: 'Re-import', match: 'Match data classes', publish: 'Publish',
  could_not_read: 'Could not read' };

/** The group a card is in: { id, words }. Its one press names it, so a group's heading and its rows' presses agree. */
export function groupOf(card) {
  const act = ((card && card.last_run_problem) || {}).action || null;
  if (card && card.last_run_failed && !card.in_flight && act && (act.kind === 'take_out' || act.kind === 'accept_source')) {
    return { id: act.kind, words: act.words };
  }
  const b = (card && card.button) || {};
  if (WORDS[b.state]) return { id: b.state, words: WORDS[b.state] };
  return b.state === 'attend' ? { id: `attend:${b.words}`, words: b.words } : { id: 'other', words: 'Something else' };
}

/** `items` (in their order) as [{ id, words, items }]: the fixed order first, then the others, largest first. */
export function groupItems(items, cardOf) {
  const by = new Map();
  for (const it of items) {
    const g = groupOf(cardOf(it.key));
    if (!by.has(g.id)) by.set(g.id, { ...g, items: [] });
    by.get(g.id).items.push(it);
  }
  const rank = (g) => { const i = ORDER.indexOf(g.id); return i < 0 ? ORDER.length : i; };
  return [...by.values()].sort((a, b) => rank(a) - rank(b) || b.items.length - a.items.length || a.words.localeCompare(b.words));
}

/** The groups this browser's person closed; every other one is open. */
export function storedClosed() {
  try { return new Set(JSON.parse(globalThis.localStorage?.getItem(FOLDS_KEY) || '[]')); } catch { return new Set(); }
}
export function storeClosed(set) {
  try { globalThis.localStorage?.setItem(FOLDS_KEY, JSON.stringify([...set])); } catch { /* private mode: open again next time */ }
}

const pressHtml = (attrs, words, { off = false, title = '' } = {}) => `<button type="button" ${attrs} ${off ? 'disabled aria-disabled="true"' : ''} ${title ? `title="${esc(title)}"` : ''}
  class="${off ? 'cursor-default opacity-60' : 'cursor-pointer'} rounded-sm border border-accent bg-transparent px-2 py-[2px] text-caveat text-accent-ink">${esc(words)}</button>`;
const linkHtml = (attrs, words) => `<button type="button" ${attrs} class="cursor-pointer bg-transparent p-0 text-caveat text-accent-ink underline">${esc(words)}</button>`;

/** One group: a fold with its heading and count, the group press where there is one, then its rows (`rowsHtml`). */
export function groupHtml(g, rowsHtml, { open = true, shown = 0, running = false } = {}) {
  const press = GROUP_PRESSES[g.id] && g.items.length > 1
    ? `<div class="mt-s1">${pressHtml(`data-start-group-press="${esc(g.id)}"`, GROUP_WORDS.choose(g.words), { off: running, title: running ? GROUP_WORDS.running : GROUP_WORDS.chooseHelp })}</div>` : '';
  return `<details data-start-group="${esc(g.id)}" class="mt-s2" ${open ? 'open' : ''}>
    <summary class="cursor-pointer text-answer font-semibold text-ink">${esc(g.words)} · <span class="tnum">${n(g.items.length)}</span></summary>
    ${press}${rowsHtml}
    ${g.items.length > shown ? `<div class="mt-s2">${linkHtml(`data-start-show-all="needs:${esc(g.id)}"`, `Show all ${n(g.items.length)}`)}</div>` : ''}
  </details>`;
}

/** The strip over the sections while a group runs, and what it did once it has ended. */
export function runHtml(r) {
  if (!r) return '';
  const count = (what) => r.results.filter((x) => x.what === what).length;
  const told = r.results.filter((x) => x.what !== 'done').map((x) => `<li data-start-group-told="${esc(x.what)}">${esc(x.name)}: ${esc(x.what)}, ${esc(x.why)}</li>`).join('');
  const head = r.over ? GROUP_WORDS.ended(r.words, count('done'), count('failed'), count('skipped'), r.total - r.results.length)
    : GROUP_WORDS.progress(r.words, r.results.length + 1, r.total, r.name || '');
  return `<div data-start-group-run class="mt-s2 rounded-sm border border-rule-strong p-s2 text-caveat text-ink" role="status">
    <div class="flex flex-wrap items-baseline gap-s2"><span data-start-group-said>${esc(head)}</span>${r.over
    ? linkHtml('data-start-group-close', GROUP_WORDS.close)
    : r.stop ? `<span class="text-ink-muted">${esc(GROUP_WORDS.stopping)}</span>`
      : linkHtml('data-start-group-stop', GROUP_WORDS.stop)}</div>
    ${told ? `<ul class="ml-s3 mt-s1 list-disc text-provenance">${told}</ul>` : ''}</div>`;
}

/** The window: each resource with a tick box and what its run takes. `read(key)` answers start_press's plan for one.
 *  Resolves the chosen [{ key, plan }], or null on Cancel, Escape or a click outside. */
export function chooseResources({ words, items, read, concurrency = 4 }) {
  const doc = document;
  doc.querySelectorAll('[data-start-group-dialog]').forEach((x) => (x.__done ? x.__done(null) : x.remove()));
  const back = doc.activeElement;
  return new Promise((resolve) => {
    const plans = new Map();
    const box = doc.createElement('div');
    box.setAttribute('data-start-group-dialog', '1');
    box.setAttribute('role', 'dialog');
    box.setAttribute('aria-modal', 'true');
    box.setAttribute('aria-label', GROUP_WORDS.title(words));
    box.className = 'fixed inset-0 z-50 flex items-start justify-center overflow-auto bg-black/40 p-s4';
    box.innerHTML = `<div class="mt-[6vh] w-full max-w-[560px] rounded bg-paper p-s4 text-caveat text-ink shadow-lg">
      <div class="text-answer text-ink">${esc(GROUP_WORDS.title(words))}</div>
      <p class="mt-s1 text-ink-muted">${esc(GROUP_WORDS.how)}</p>
      <ul class="mt-s2" style="max-height: 50vh; overflow: auto;">${items.map((it) => `<li class="border-t border-rule py-s1"><label class="flex items-baseline gap-s2">
        <input type="checkbox" data-start-group-tick="${esc(it.key)}" disabled><span class="min-w-0"><span class="break-words text-ink">${esc(it.name)}</span>
        <span data-start-group-cost class="block text-provenance text-ink-muted">${esc(GROUP_WORDS.reading)}</span></span></label></li>`).join('')}</ul>
      <div data-start-group-total class="mt-s2 text-ink-muted" aria-live="polite"></div>
      <div class="mt-s3 flex flex-wrap gap-s3"><button type="button" data-start-group-cancel class="cursor-pointer rounded-sm border border-rule-strong bg-transparent px-2 py-[2px] text-caveat text-ink">${esc(GROUP_WORDS.cancel)}</button>
        ${pressHtml('data-start-group-go', GROUP_WORDS.start(words, 0), { off: true })}</div></div>`;
    const ticks = [...box.querySelectorAll('[data-start-group-tick]')];
    const go = box.querySelector('[data-start-group-go]');
    let open = true;
    const done = (v) => { open = false; doc.removeEventListener('keydown', onKey); box.remove(); back?.focus?.(); resolve(v); };
    const onKey = (e) => {
      if (e.key === 'Escape') { done(null); return; }
      if (e.key !== 'Tab') return;                      // the keyboard stays in the window
      const stops = [...box.querySelectorAll('input, button')].filter((x) => !x.disabled);
      const [first, last] = [stops[0], stops[stops.length - 1]];
      if (e.shiftKey && doc.activeElement === first) { e.preventDefault(); last.focus(); }
      else if (!e.shiftKey && doc.activeElement === last) { e.preventDefault(); first.focus(); }
    };
    const chosen = () => ticks.filter((t) => t.checked).map((t) => ({ key: t.dataset.startGroupTick, plan: plans.get(t.dataset.startGroupTick) }));
    const say = () => {
      const c = chosen();
      const timed = c.filter((x) => x.plan.seconds != null);
      go.disabled = !c.length;
      go.removeAttribute('aria-disabled');
      go.classList.toggle('opacity-60', !c.length);
      go.classList.toggle('cursor-default', !c.length);
      go.classList.toggle('cursor-pointer', !!c.length);
      go.textContent = GROUP_WORDS.start(words, c.length);
      box.querySelector('[data-start-group-total]').textContent = GROUP_WORDS.total(timed.reduce((s, x) => s + x.plan.seconds, 0), timed.length, c.length);
    };
    box.__done = done;
    box.addEventListener('click', (e) => { if (e.target === box) done(null); });
    box.addEventListener('change', say);
    box.querySelector('[data-start-group-cancel]').addEventListener('click', () => done(null));
    go.addEventListener('click', () => { const c = chosen(); if (c.length) done(c); });
    doc.addEventListener('keydown', onKey);
    doc.body.appendChild(box);
    box.querySelector('[data-start-group-cancel]').focus();
    const queue = [...ticks];
    const worker = async () => {
      while (queue.length && open) {
        const t = queue.shift();
        const cost = t.closest('label').querySelector('[data-start-group-cost]');
        try {
          const p = await read(t.dataset.startGroupTick);
          plans.set(t.dataset.startGroupTick, p);
          t.disabled = !p.may;
          t.checked = !!p.may && !p.ask;
          cost.textContent = p.may ? [p.words, p.ask ? GROUP_WORDS.asks : ''].filter(Boolean).join(' · ') : p.why;
        } catch (e) { cost.textContent = e && e.status === 401 ? GROUP_WORDS.signIn : GROUP_WORDS.unread((e && e.message) || String(e)); }
        if (open) say();
      }
    };
    Promise.all(Array.from({ length: concurrency }, worker));
  });
}

/** Run the chosen ones in turn. `io` = { card(key) (read again now), name(key), press(key, run) → { failed: '', refused, waiting }, alive(),
 *  draw() }. `r` is the strip's state. Each card is read again before its turn: one that no longer needs it, is already
 *  running, or needs something other than what was agreed to is skipped with its reason. */
export async function runGroup(r, chosen, groupId, io) {
  for (const { key, plan } of chosen) {
    if (r.stop || !io.alive()) break;
    r.name = io.name(key);
    io.draw();
    const card = await io.card(key);
    if (r.stop || !io.alive()) break;
    const b = (card && card.button) || {};
    const skip = !card || card.error ? (card && card.error) || 'it could not be read' : card.in_flight ? GROUP_WORDS.already
      : groupOf(card).id !== groupId ? GROUP_WORDS.noLonger : !b.enabled ? b.why || GROUP_WORDS.noLonger
        : b.run !== plan.run || !!b.prerequisites !== !!plan.prerequisites ? GROUP_WORDS.changed : '';
    if (skip) { r.results.push({ key, name: r.name, what: 'skipped', why: skip }); io.draw(); continue; }
    const out = await io.press(key, b.run);
    r.results.push({ key, name: r.name, what: out.refused ? 'skipped' : out.failed ? 'failed' : 'done', why: out.failed || '' });
    io.draw();
    if (out.waiting) break;      // nothing is picking runs up: starting more would only pile them up
  }
  r.over = true;
  io.draw();
  return r;
}
