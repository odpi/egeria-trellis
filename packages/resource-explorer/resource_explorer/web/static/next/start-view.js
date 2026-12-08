/* Start: the landing page (T71-4 slice b). One card per resource in scope, and "Add a resource".
 *
 * The page reads two endpoints (web/routes/start.py): the list, which is cheap and draws at once, then each card's
 * own detail, which fills that card when it comes back (rule C3: nothing waits for the slowest number). A card whose
 * read fails says so on that card; the others still fill.
 *
 * Each card: what it is (name, kind, owner, when it was last looked at); up to 3 numbers, where "none found", "not
 * surveyed yet" and "not counted yet" read differently and none of them is a bare 0; one muted survey line; up to 3
 * "needs you" lines, each a link to where that work is done; one primary button; and "Open in the workbench".
 *
 * The primary button runs nothing new. "Get a quick overview" is the Scouting press itself: for a file system the
 * same stage survey fs-stage-survey.js runs, for a repository the queued Scouting Scan. Review and Publish go to the
 * Curate section where that is done. While a run is in flight the card says so and updates itself (TR-70): the cards
 * in flight are read again on a timer, and the list is read again on a slower one, so a resource added elsewhere
 * appears without a reload.
 *
 * app.js owns navigation: `mountStart(host, deps)` is given `onOpen(link)` (open the workbench at a link) and
 * `onAdd(kind)` (open that kind's existing register flow). Pure functions are exported for the tests. */
import { getStartCards, getStartCard, queueRepoScoutingScan, getFolderSurvey, checkFilesystemReach,
  queueFilesystemPress, runFilesystemAnalysis, pollActivity, activityFailure, failureText } from '/static/re-api.js';
import { kindNoun, kindTitle } from '/static/next/kind-names.js';
import { STAGE_SURVEY_WORDS, stagePlanOf, asksFirst, runStageSurvey } from '/static/next/fs-stage-survey.js';
import { QUEUE_WORDS, pressLineOf, followPress } from '/static/next/fs-press-queue.js';
import { inPageConfirm } from '/static/next/confirm-dialog.js';
import { ago } from '/static/next/format.js';

const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

/** Placeholder words, in one table, for the wording pass (slice c). */
export const START_WORDS = {
  title: 'Start',
  scope: (words) => `Showing ${words}.`,
  add: 'Add a resource',
  addKind: (kind) => `Add ${kind === 'open_data' ? 'open data' : `a ${kindNoun(kind)}`}`,
  open: 'Open in the workbench',
  reading: 'Reading…',
  readFailed: (why) => `This card could not be read: ${why}`,
  listFailed: (why) => `The resources could not be listed: ${why}`,
  none: 'No resources here yet. Add one to get started.',
  owner: (words) => words,
  lookedAt: (iso) => (iso ? `last looked at ${ago(iso)}` : 'not looked at yet'),
  inFlight: (words) => `Running now: ${words}`,
  runFailed: (why) => `the quick overview did not start: ${why}`,
  started: 'started; this card updates when it finishes',
  noNeeds: 'Nothing needs you right now.',
  // A card that has never been surveyed: one line saying what a survey would count, not three "not surveyed yet".
  notSurveyed: (labels, canOverview) => `Not surveyed yet. ${canOverview ? 'Get a quick overview' : 'Survey it in the workbench'} to count ${labels}.`,
};

/** "a, b and c". */
const listWords = (xs) => (xs.length < 2 ? xs.join('') : `${xs.slice(0, -1).join(', ')} and ${xs[xs.length - 1]}`);

/** The survey line from the server's parts: each with its time as "2d ago", read when the card is drawn. */
export function statusLine(card) {
  const parts = Array.isArray(card.status) && card.status.length && typeof card.status[0] === 'object' ? card.status : null;
  if (!parts) return card.status_words || '';
  return parts.map((x) => (x.at ? `${x.words} ${ago(x.at) || String(x.at).slice(0, 16).replace('T', ' ')}` : x.words)).join(' · ');
}

/** The URL params that name a place in the workbench. Start is the default only when the URL names none of them. */
export const PLACE_PARAMS = ['type', 'resource', 'stage', 'tab', 'table', 'worklist', 'perspectives'];

/** Does this URL ask for Start? Yes for `view=start`, and for a URL that names nothing; a deep link (`stage=`, `tab=`,
 *  a resource, a work list) opens where it points. */
export function startRequested(search) {
  const p = new URLSearchParams(search || '');
  if (p.get('view') === 'start') return true;
  if (p.get('view')) return false;
  return !PLACE_PARAMS.some((k) => p.has(k));
}

/** Where each "needs you" section is on Curate › Describe and publish: the first of these the pane draws. */
export const SECTION_SELECTORS = {
  'data-classes': '[data-review-list], [data-fs-send-classes], [data-db-send-classes], [data-db-review-feedback]',
  description: '[data-curate-describe-head]',
  publish: '[data-publish-status]',
};

/** Wait for a section to be drawn (the pane loads its parts on their own), then bring it into view. Gives up quietly
 *  after `tries`: the person is already on the right tab. Resolves whether it was found. */
export async function scrollToSection(doc, section, { tries = 20, intervalMs = 250 } = {}) {
  const sel = SECTION_SELECTORS[section];
  if (!sel) return false;
  for (let i = 0; i < tries; i += 1) {
    const el = doc.querySelector(sel);
    if (el) { el.scrollIntoView?.({ behavior: 'smooth', block: 'start' }); return true; }
    await new Promise((r) => setTimeout(r, intervalMs));
  }
  return false;
}

const linkAttr = (link) => esc(JSON.stringify(link || {}));

/** One number. Counted: the figure then its label. Anything else: the label then its state words, muted, never 0. */
export function numberHtml(n) {
  const label = esc(n.label);
  if (n.state === 'counted') {
    const shown = n.value === 1 && n.label_one ? esc(n.label_one) : label;
    return `<div data-start-number="${label}" data-number-state="counted" class="text-answer"><span class="tnum text-ink">${esc(n.words)}</span> <span class="text-ink-muted">${shown}</span></div>`;
  }
  return `<div data-start-number="${label}" data-number-state="${esc(n.state)}" class="text-answer"><span class="text-ink-muted">${label}:</span> <span class="${n.state === 'could_not_read' ? 'text-state-warn' : 'text-ink-muted'}">${esc(n.words)}</span></div>`;
}

/** One "needs you" line: a link to where it is done. */
export function needHtml(need) {
  return `<li><button type="button" data-start-need data-start-link="${linkAttr(need.link)}"
    class="cursor-pointer bg-transparent p-0 text-left text-caveat text-accent-ink underline">${esc(need.words)}</button></li>`;
}

/** The card's one primary button, from the server's `button` (start_summary.button). */
export function buttonHtml(b) {
  if (!b) return '';
  const on = !!b.enabled;
  const attrs = b.state === 'overview' && b.run ? `data-start-run="${esc(b.run)}"`
    : b.link ? `data-start-link="${linkAttr(b.link)}"` : '';
  const why = b.why ? ` title="${esc(b.why)}"` : '';
  return `<button type="button" data-start-button="${esc(b.state)}" ${attrs} ${on ? '' : 'disabled'}${why}
    class="shrink-0 cursor-pointer rounded-sm border ${on ? 'border-accent text-accent-ink' : 'border-rule-strong text-ink-muted'} bg-transparent px-2 py-[2px] text-caveat disabled:cursor-default">${esc(b.words)}</button>`;
}

/** What a card is, from the list: drawn before its detail arrives. */
export function cardHeadHtml(head) {
  return `<div class="flex flex-wrap items-baseline gap-s2">
      <span data-start-name class="font-heading text-subtab font-semibold text-ink">${esc(head.name)}</span>
      <span data-start-kind class="text-caps uppercase tracking-caps text-ink-muted">${esc(kindNoun(head.kind))}</span></div>
    <div data-start-what class="mt-[2px] text-provenance text-ink-muted">${esc(START_WORDS.owner(head.owner_words || 'no owner recorded'))} · <span data-start-looked>${esc(START_WORDS.lookedAt(head.last_looked_at))}</span></div>`;
}

/** The detail part of a card. `ui` = { line, error } from a press this page started. */
export function cardBodyHtml(card, ui = {}) {
  const nums = (card.numbers || []).slice(0, 3);
  const never = nums.length && nums.every((n) => n.state === 'not_surveyed');
  const numbers = never
    ? `<div data-start-not-surveyed class="text-answer text-ink-muted">${esc(START_WORDS.notSurveyed(listWords(nums.map((n) => n.label)), !!(card.button && card.button.run)))}</div>`
    : nums.map(numberHtml).join('');
  const line = statusLine(card);
  const needs = (card.needs_you || []).slice(0, 3);
  const flight = card.in_flight ? `<div data-start-inflight class="mt-s1 text-provenance text-ink">${esc(START_WORDS.inFlight(card.in_flight_words || 'running'))}</div>` : '';
  const why = card.button && card.button.why && !never ? `<div data-start-why class="mt-[2px] text-provenance text-ink-muted">${esc(card.button.why)}</div>` : '';
  return `<div data-start-numbers class="mt-s2">${numbers}</div>
    ${line && !never ? `<div data-start-status class="mt-s1 text-provenance text-ink-muted">${esc(line)}</div>` : ''}
    <ul data-start-needs class="mt-s2">${needs.length ? needs.map(needHtml).join('') : `<li class="text-caveat text-ink-muted">${esc(START_WORDS.noNeeds)}</li>`}</ul>
    ${flight}
    ${ui.line ? `<div data-start-line class="mt-s1 text-provenance text-ink-muted">${esc(ui.line)}</div>` : ''}
    ${ui.error ? `<div data-start-error class="mt-s1 text-provenance text-state-warn">${esc(ui.error)}</div>` : ''}
    <div class="mt-s2 flex flex-wrap items-baseline gap-s2">${buttonHtml(card.button)}
      <button type="button" data-start-open class="cursor-pointer bg-transparent p-0 text-caveat text-accent-ink underline">${esc(START_WORDS.open)}</button></div>
    ${why}`;
}

/** A card before (or without) its detail: the head, "Reading…" or the read's failure, and the way to the workbench. */
export function cardShellHtml(head, { error = '' } = {}) {
  return `<article data-start-card="${esc(head.kind)}/${esc(head.slug)}" data-start-kind-id="${esc(head.kind)}" data-start-slug="${esc(head.slug)}"
      class="min-w-0 rounded-sm border border-rule-strong bg-paper p-s3">
    ${cardHeadHtml(head)}
    <div data-start-body>${error
      ? `<div data-start-error class="mt-s2 text-provenance text-state-warn">${esc(START_WORDS.readFailed(error))}</div>
         <div class="mt-s2"><button type="button" data-start-open class="cursor-pointer bg-transparent p-0 text-caveat text-accent-ink underline">${esc(START_WORDS.open)}</button></div>`
      : `<div class="mt-s2 text-provenance text-ink-muted">${esc(START_WORDS.reading)}</div>`}</div>
  </article>`;
}

/** The "Add a resource" control: one entry per kind, each opening that kind's existing register flow. */
export function addMenuHtml() {
  const kinds = ['repo', 'db', 'filesystem', 'open_data'];
  return `<details data-start-add class="relative">
    <summary class="cursor-pointer rounded-sm border border-accent bg-transparent px-2 py-[2px] text-caveat text-accent-ink">${esc(START_WORDS.add)}</summary>
    <div class="absolute z-50 mt-s1 flex flex-col gap-s1 rounded-sm border border-rule-strong bg-paper p-s2 shadow-lg">
      ${kinds.map((k) => `<button type="button" data-start-add-kind="${k}" title="${esc(kindTitle(k))}"
        class="cursor-pointer whitespace-nowrap bg-transparent p-0 text-left text-caveat text-accent-ink">${esc(START_WORDS.addKind(k))}</button>`).join('')}
    </div></details>`;
}

/** The page frame: heading, scope, Add a resource, any kinds that could not be listed, then the cards. */
export function startPageHtml(list) {
  const cards = (list && list.cards) || [];
  const unread = (list && list.unread_words) || [];
  return `<section data-start-page class="min-w-0">
    <div class="flex flex-wrap items-baseline gap-s3">
      <h1 class="font-heading text-subtab font-semibold text-ink">${esc(START_WORDS.title)}</h1>
      <span data-start-scope class="text-caveat text-ink-muted">${esc(START_WORDS.scope((list && list.scope_words) || 'every resource you can see'))}</span>
      ${addMenuHtml()}
    </div>
    ${unread.map((w) => `<div data-start-unread class="mt-s1 text-provenance text-state-warn">${esc(w)}</div>`).join('')}
    <div data-start-cards class="mt-s3 grid gap-s3" style="grid-template-columns: repeat(auto-fill, minmax(18rem, 1fr));">
      ${cards.length ? cards.map((c) => cardShellHtml(c)).join('') : `<p data-start-empty class="text-answer text-ink-muted">${esc(START_WORDS.none)}</p>`}
    </div></section>`;
}

const cardKey = (kind, slug) => `${kind}/${slug}`;

/** A file system's quick overview: the Scouting stage survey, the same steps and calls as the workbench press. */
async function fileSystemOverview(slug, onLine) {
  const view = await getFolderSurvey(slug);
  const p = stagePlanOf(view && view.stage_surveys, 'scouting');
  if (!p) throw new Error('this file system has no Scouting survey to run');
  if (asksFirst(p)) {
    const ok = await inPageConfirm({ title: STAGE_SURVEY_WORDS.askTitle(p.label),
      message: STAGE_SURVEY_WORDS.ask(p.estimate.words, (view.stage_surveys || {}).threshold_minutes), confirmLabel: STAGE_SURVEY_WORDS.askYes });
    if (!ok) return { cancelled: true, failed: [] };
  }
  return runStageSurvey(p, {
    check: (chain) => checkFilesystemReach(slug, chain),
    queue: (act, body) => queueFilesystemPress(slug, act, body),
    follow: async (id) => {
      const { entry, unclaimed } = await followPress(id, { onTick: (e) => onLine(pressLineOf(e)) });
      if (unclaimed) return QUEUE_WORDS.unclaimed;
      const f = activityFailure(entry);
      return f ? failureText(f) : '';
    },
    analysis: (id, chain) => runFilesystemAnalysis(slug, id, { chain }),
    poll: (id) => pollActivity(id, { intervalMs: 500 }),
    failureOf: (entry) => { const f = activityFailure(entry); return f ? failureText(f) : ''; },
    onLine,
  });
}

/** Run a card's quick overview. Repositories queue their Scouting Scan and return at once (the card follows the
 *  activity row on its own timer); file systems run the stage survey's steps in turn. */
export async function runOverview(kind, slug, onLine = () => {}) {
  if (kind === 'repo') {
    const out = await queueRepoScoutingScan(slug);
    onLine(START_WORDS.started);
    return { failed: [], activity_id: out && out.activity_id };
  }
  if (kind === 'filesystem') return fileSystemOverview(slug, onLine);
  throw new Error(`no quick overview for a ${kindNoun(kind)} yet`);
}

/** Mount Start into `host`. `deps` = { investigation, onOpen(link), onAdd(kind), flightMs, listMs, concurrency }.
 *  Returns { ready, refreshCard, refreshFlights, refreshList, stop }: `ready` settles once every card's first read has
 *  come back. Timers stop by themselves once `host` no longer holds this page. */
export function mountStart(host, deps = {}) {
  const { investigation = '', onOpen = () => {}, onAdd = () => {}, flightMs = 10000, listMs = 30000, concurrency = 4 } = deps;
  const heads = new Map();      // key -> list row
  const details = new Map();    // key -> card detail
  const ui = new Map();         // key -> { line, error, busy }
  const timers = [];
  let page = null;
  const alive = () => !!page && page.isConnected && host.contains(page);
  const stop = () => { while (timers.length) clearInterval(timers.pop()); };
  const cardEl = (key) => page && [...page.querySelectorAll('[data-start-card]')].find((el) => el.dataset.startCard === key);

  const paint = (key) => {
    const el = cardEl(key);
    const card = details.get(key);
    if (!el) return;
    const body = el.querySelector('[data-start-body]');
    const head = heads.get(key);
    if (card && card.error) { el.outerHTML = cardShellHtml(head, { error: card.error }); bindCard(key); return; }
    if (!card) return;
    // The card's own read of the activity log is newer than the list's, when it has one.
    if (card.last_activity_at) {
      const looked = el.querySelector('[data-start-looked]');
      if (looked) looked.textContent = START_WORDS.lookedAt(card.last_activity_at);
    }
    const u = ui.get(key) || {};
    body.innerHTML = cardBodyHtml(u.busy ? { ...card, in_flight: true, in_flight_words: card.in_flight_words || u.line || 'running',
      button: { ...card.button, enabled: false } } : card, u);
    bindCard(key);
  };

  const readCard = async (key) => {
    const head = heads.get(key);
    if (!head) return;
    try { details.set(key, await getStartCard(head.kind, head.slug)); } catch (e) { details.set(key, { error: (e && e.message) || String(e) }); }
    if (alive()) paint(key);
  };

  const press = async (key) => {
    const head = heads.get(key);
    const u = { line: STAGE_SURVEY_WORDS.running, error: '', busy: true };
    ui.set(key, u);
    paint(key);
    try {
      const out = await runOverview(head.kind, head.slug, (words) => { u.line = words; if (alive()) paint(key); });
      if (out && out.failed && out.failed.length) u.error = out.failed.join(' · ');
    } catch (e) {
      u.error = START_WORDS.runFailed((e && e.message) || String(e));
    }
    u.busy = false;
    await readCard(key);
  };

  function bindCard(key) {
    const el = cardEl(key);
    if (!el) return;
    const head = heads.get(key);
    el.querySelectorAll('[data-start-open]').forEach((b) => b.addEventListener('click', () => onOpen({ type: head.kind, resource: head.slug })));
    el.querySelectorAll('[data-start-link]').forEach((b) => b.addEventListener('click', () => {
      let link = null;
      try { link = JSON.parse(b.dataset.startLink); } catch { link = null; }
      if (link) onOpen(link);
    }));
    el.querySelector('[data-start-run]')?.addEventListener('click', () => press(key));
  }

  const readAll = async (keys) => {
    const queue = [...keys];
    const worker = async () => { while (queue.length && alive()) await readCard(queue.shift()); };
    await Promise.all(Array.from({ length: Math.max(1, concurrency) }, worker));
  };

  const bindPage = () => {
    page.querySelectorAll('[data-start-add-kind]').forEach((b) => b.addEventListener('click', () => {
      b.closest('details')?.removeAttribute('open');
      onAdd(b.dataset.startAddKind);
    }));
    for (const key of heads.keys()) bindCard(key);
  };

  const drawList = (list) => {
    heads.clear();
    for (const c of (list.cards || [])) heads.set(cardKey(c.kind, c.slug), c);
    host.innerHTML = startPageHtml(list);
    page = host.querySelector('[data-start-page]');
    bindPage();
    for (const key of heads.keys()) if (details.has(key)) paint(key);
  };

  /** Read the list again: new resources get a card (and a read), gone ones leave. Cards already read keep their detail. */
  const refreshList = async () => {
    let list;
    try { list = await getStartCards(investigation); } catch { return; }   // the page keeps what it shows
    if (!alive()) return;
    const before = new Set(heads.keys());
    const after = (list.cards || []).map((c) => cardKey(c.kind, c.slug));
    // The same resources: leave the page as it is (an open menu, the scroll), so the timer is never felt.
    if (after.length === before.size && after.every((k) => before.has(k))) return;
    drawList(list);
    const fresh = [...heads.keys()].filter((k) => !before.has(k));
    await readAll(fresh);
  };

  /** Read again every card with a run in flight (and not one this page is running itself: that one reads at its end). */
  const refreshFlights = async () => {
    const keys = [...details.entries()].filter(([k, d]) => d && d.in_flight && !(ui.get(k) || {}).busy).map(([k]) => k);
    await readAll(keys);
  };

  const ready = (async () => {
    host.innerHTML = `<div data-start-page class="text-answer text-ink-muted">${esc(START_WORDS.reading)}</div>`;
    page = host.querySelector('[data-start-page]');
    let list;
    try { list = await getStartCards(investigation); } catch (e) {
      host.innerHTML = `<section data-start-page><div data-start-list-error class="text-answer text-state-warn">${esc(START_WORDS.listFailed((e && e.message) || String(e)))}</div>
        <div class="mt-s2">${addMenuHtml()}</div></section>`;
      page = host.querySelector('[data-start-page]');
      bindPage();
      return;
    }
    if (!alive()) return;
    drawList(list);
    await readAll([...heads.keys()]);
  })();

  if (flightMs) timers.push(setInterval(() => { if (alive()) refreshFlights(); else stop(); }, flightMs));
  if (listMs) timers.push(setInterval(() => { if (alive()) refreshList(); else stop(); }, listMs));

  return { ready, refreshCard: readCard, refreshFlights, refreshList, stop, key: cardKey };
}
