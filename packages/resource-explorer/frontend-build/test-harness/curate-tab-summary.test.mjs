/** Behavior: T71-6 S1 and S2, each Curate tab opens on one summary line; Describe's folds (2026-12-12). Real app.js and router, the shared
 *  T71-6 stub servers (curate-kinds-kit.mjs). What is pinned:
 *    - on every tab of every kind there is exactly ONE summary line, and it is the first thing on the tab;
 *    - it carries at most three counts, and every count that was read links to where that work is done (a zero on
 *      Contents or Structure is words: there is nothing to do there);
 *    - pressing a count lands on its tab and section, with the section open (a <details> section, and the database
 *      scope's own fold);
 *    - Describe leads with the publish state the band shows and its ONE press (S2), which presses the band's own
 *      control; Findable and What people say are folded behind one line each that says what they hold (S2);
 *    - Contents and Structure say the same numbers as their tab labels (one source: curate-counts.js);
 *    - a read that did not arrive says "not read", never 0, and is not a link. */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { wait, KINDS, mount, curateTabs, panelOf } from './curate-kinds-kit.mjs';

const norm = (el) => el.textContent.replace(/\s+/g, ' ').trim();
const summaryOf = (document, id) => panelOf(document, id).querySelector('[data-curate-tab-summary]');
const links = (line) => [...line.querySelectorAll('[data-curate-summary-goto]')];
const counts = (line) => [...line.querySelectorAll('[data-count-state]')];

async function onTab(kind, id, opts) {
  const r = await mount(kind, opts);
  if (r.app.state.subTab !== id) { r.document.querySelector(`[data-subtab="${id}"]`).click(); await wait(400); }
  return r;
}

test('every tab of every kind opens on exactly one summary line, with at most three counts, each read count a link', async () => {
  for (const kind of Object.keys(KINDS)) {
    const tabs = curateTabs((await mount(kind)).app);
    for (const id of tabs) {
      const { document } = await onTab(kind, id);
      const panel = panelOf(document, id);
      const lines = panel.querySelectorAll('[data-curate-tab-summary]');
      assert.equal(lines.length, 1, `${kind} ${id}: one summary line`);
      assert.equal(panel.firstElementChild, lines[0], `${kind} ${id}: the line is the first thing on the tab`);
      assert.equal(lines[0].dataset.curateTabSummary, id);
      const cs = counts(lines[0]);
      assert.ok(cs.length <= 3, `${kind} ${id}: at most three counts (${cs.length})`);
      for (const c of cs) {
        const zero = /^(\S+ )?(0 |none )/.test(norm(c));
        const shouldLink = c.dataset.countState === 'count' && (id === 'curate_describe' || !zero);
        if (shouldLink) assert.ok(c.matches('[data-curate-summary-goto]'), `${kind} ${id}: "${norm(c)}" links to where it is done`);
        else assert.ok(!c.matches('button'), `${kind} ${id}: "${norm(c)}" is words only`);
      }
    }
  }
});

test('Describe leads with the publish state and its one press (S2); what Findable and What people say hold is on their folded lines', async () => {
  const want = { repository: /^in Egeria/, database: /\S/, file_system: /^not in Egeria yet · Publish adds it$/ };
  const press = { repository: '[data-publish-go]', database: null, file_system: '[data-fs-publish-go]' };
  for (const kind of Object.keys(KINDS)) {
    const { document } = await onTab(kind, 'curate_describe');
    const line = summaryOf(document, 'curate_describe');
    const state = line.querySelector('[data-summary-state]');
    assert.ok(state, `${kind}: the line has a state`);
    assert.match(norm(state), want[kind], `${kind}: state "${norm(state)}"`);
    assert.doesNotMatch(norm(state), /Contents ›/, `${kind}: the state carries no link of its own`);
    assert.equal(links(line).length, 0, `${kind}: Describe carries no counts (they are on the folded lines)`);
    const p = line.querySelector('[data-summary-press]');
    if (press[kind]) {
      assert.ok(p, `${kind}: the press is on the line`);
      assert.equal(p.dataset.summaryPress, press[kind]);
      const own = panelOf(document, 'curate_describe').querySelector(`[data-curate-band="publish"] ${press[kind]}`);
      // A file system's press is also beside its messages at the end of the page: two places, one handler.
      assert.ok(own && own.hidden === (kind !== 'file_system'), `${kind}: the band's own press is ${kind === 'file_system' ? 'shown too' : 'there, hidden (one press on screen)'}`);
      assert.equal(norm(p), norm(own), `${kind}: the same words`);
    } else {
      assert.equal(p, null, `${kind}: a database's press is the commit on Contents, not here`);
    }
    assert.equal(norm(document.querySelector('[data-fold-line="findable"]')), '· 2 tags · no group', kind);   // the kit's resources are in no group
    assert.equal(norm(document.querySelector('[data-fold-line="people"]')), '· 1 rating · 2 notes', kind);   // one journal entry and one earlier curator note
    for (const f of ['findable', 'people']) {
      const d = document.getElementById(`curate-fold-${f}`);
      assert.equal(d.tagName, 'DETAILS'); assert.equal(d.open, false, `${kind}: ${f} starts folded`);
      assert.ok(d.querySelector(`[data-curate-band="${f}"]`), `${kind}: the band is inside its fold (nothing removed)`);
    }
  }
});

test('the line\'s press is the band\'s press: one request, the same one', async () => {
  const { document } = await onTab('repository', 'curate_describe');
  const calls = [];
  const was = globalThis.fetch;
  globalThis.fetch = async (url, opts = {}) => { calls.push({ url: String(url), method: opts.method || 'GET' }); return was(url, opts); };
  summaryOf(document, 'curate_describe').querySelector('[data-summary-press]').click();
  await wait(400);
  const posts = calls.filter((c) => c.method === 'POST');
  // T71-6 S3b: the press asks the server to run the one Publish first; this fake server does not queue it, so the
  // page runs the report itself, as before. One press, one request of each, nothing else.
  assert.deepEqual(posts.map((c) => c.url.replace(/^.*\/api\//, '/api/')),
    ['/api/egeria/egeria_git/publish-all', '/api/egeria/egeria_git/publish-report']);
});

test('a fold opens from a jump and remembers being opened', async () => {
  const { document, app } = await onTab('database', 'curate_describe');
  app.openCurate({ tab: 'curate_describe', section: 'curate-fold-people' });
  await wait(300);
  assert.equal(document.getElementById('curate-fold-people').open, true);
  assert.equal(globalThis.localStorage.getItem('re.curate.collapsed.curate-fold-people'), '0', 'opened is remembered for this viewer');
  const findable = document.getElementById('curate-fold-findable');
  findable.open = true; findable.dispatchEvent(new findable.ownerDocument.defaultView.Event('toggle'));
  assert.equal(globalThis.localStorage.getItem('re.curate.collapsed.curate-fold-findable'), '0', 'a person opening it is remembered');
});

test('Contents: a repository\'s count opens what it holds; a database\'s opens the scope, unfolded', async () => {
  {
    const { document, app } = await onTab('repository', 'curate_contents');
    // the fixture has 0 chosen (words) and 5 undecided (a link): the undecided rows are decided in what it holds
    const line = summaryOf(document, 'curate_contents');
    assert.match(norm(line), /0 chosen/);
    const [undecided] = links(line);
    assert.match(norm(undecided), /5 undecided/);
    assert.equal(undecided.dataset.curateSummaryGoto, 'curate-sec-what-holds');
    undecided.click(); await wait(400);
    assert.equal(app.state.subTab, 'curate_contents');
    assert.equal(document.getElementById('curate-sec-what-holds').open, true, 'the section is open');
  }
  {
    const { document, app } = await onTab('database', 'curate_contents');
    const fold = () => document.querySelector('#curate-db-scope [data-scope-collapse]');
    assert.equal(fold().getAttribute('aria-expanded'), 'false', 'the scope starts folded');
    const chosen = links(summaryOf(document, 'curate_contents')).find((b) => /chosen/.test(norm(b)));
    assert.ok(chosen, 'a database\'s chosen count links');
    assert.equal(chosen.dataset.curateSummaryGoto, 'curate-db-scope');
    chosen.click(); await wait(400);
    assert.equal(app.state.subTab, 'curate_contents');
    assert.equal(fold().getAttribute('aria-expanded'), 'true', 'the scope is unfolded');
  }
});

test('Structure: a repository\'s "awaiting you" opens what it is made of; a file system\'s "to review" its proposals', async () => {
  {
    const { document, app } = await onTab('repository', 'curate_structure');
    const [awaiting] = links(summaryOf(document, 'curate_structure'));
    assert.match(norm(awaiting), /3 awaiting you/);
    awaiting.click(); await wait(400);
    assert.equal(app.state.subTab, 'curate_structure');
    assert.equal(document.getElementById('curate-sec-made-of').open, true);
  }
  {
    const { document } = await onTab('file_system', 'curate_structure');
    const [review] = links(summaryOf(document, 'curate_structure'));
    assert.match(norm(review), /4 to review/);
    assert.equal(review.dataset.curateSummaryGoto, 'curate-fs-review');
    assert.ok(document.getElementById('curate-fs-review').querySelector('[data-fs-review-line]'), 'the target holds the proposals');
  }
});

test('a count pressed from another tab switches to its tab first (the targets are in TAB_OF_SECTION)', async () => {
  const { TAB_OF_SECTION } = await import('/static/next/stages/stage-tabs.js');
  const { SUMMARY_TARGETS } = await import('/static/next/stages/curate-tabs.js');
  for (const [tab, targets] of Object.entries(SUMMARY_TARGETS)) {
    for (const id of Object.values(targets)) assert.equal(TAB_OF_SECTION[id], tab, `${id} lives on ${tab}`);
  }
  // what the link runs, from another tab: it switches tab, then opens the section
  const { document, app } = await onTab('repository', 'curate_describe');
  app.openCurate({ tab: 'curate_contents', section: 'curate-sec-what-holds' });
  await wait(400);
  assert.equal(app.state.subTab, 'curate_contents');
  assert.equal(document.getElementById('curate-sec-what-holds').open, true);
});

test('Contents and Structure say the same numbers as their tab labels', async () => {
  for (const [kind, id] of [['repository', 'curate_contents'], ['database', 'curate_contents'], ['repository', 'curate_structure'], ['file_system', 'curate_structure']]) {
    const { document } = await onTab(kind, id);
    const rail = document.querySelector('[data-subtab-rail]');
    const labelCounts = [...rail.querySelectorAll('[data-tab-counts]')].map(norm);
    const line = counts(summaryOf(document, id)).map(norm).join(' · ');
    assert.ok(labelCounts.includes(line), `${kind} ${id}: line "${line}" is a label's counts (${labelCounts.join(' | ')})`);
  }
});

test('a read that did not arrive says "not read", never 0', async () => {
  const { document } = await onTab('database', 'curate_describe', { fail: ['/api/curate/tags-detail/', '/api/curate/feedback/'] });
  assert.match(norm(document.querySelector('[data-fold-line="findable"]')), /tags not read/);
  assert.match(norm(document.querySelector('[data-fold-line="people"]')), /ratings not read/);
  assert.doesNotMatch(norm(panelOf(document, 'curate_describe').querySelector('summary').parentElement.parentElement), /\b0 tags|\b0 ratings/);
});

/** Reviewer, #1232: the band's handlers disable and relabel its (hidden) button while a publish or a re-survey runs,
 *  without a redraw. The summary's press must follow, so it shows the run and cannot be pressed twice. */
async function gated(route) {
  const r = await mount('repository');
  const inner = globalThis.fetch;
  const posts = [];
  let release = null;
  globalThis.fetch = async (url, opts = {}) => {
    const u = String(url);
    if ((opts.method || 'GET') === 'POST' && u.includes(route)) {
      posts.push(route);
      await new Promise((res) => { release = res; });
      return { ok: true, status: 200, json: async () => ({ ok: true }) };
    }
    return inner(url, opts);
  };
  const press = () => summaryOf(r.document, 'curate_describe').querySelector('[data-summary-press]');
  return { ...r, posts, press, release: () => release && release() };
}

test('the summary press shows a publish running, and a second press sends nothing', async () => {
  const { press, posts, release } = await gated('/publish-report');
  const idle = norm(press());
  assert.equal(press().disabled, false);
  press().click();
  await wait(50);
  assert.equal(press().disabled, true, 'held while the publish runs');
  assert.match(norm(press()), /…$/, 'its label says it is running, as the band button does');
  press().click();
  await wait(50);
  assert.deepEqual(posts, ['/publish-report'], 'one publish only');
  release();
  await wait(400);
  assert.equal(press().disabled, false, 'free again after the re-read');
  assert.equal(norm(press()), idle);
});

test('the summary press is held while a re-survey runs', async () => {
  const { document, press, release } = await gated('/resurvey');
  panelOf(document, 'curate_describe').querySelector('[data-resurvey-go]').click();
  await wait(50);
  assert.equal(press().disabled, true, 'no publish of a half-kept survey');
  release();
  await wait(400);
  assert.equal(press().disabled, false);
});
