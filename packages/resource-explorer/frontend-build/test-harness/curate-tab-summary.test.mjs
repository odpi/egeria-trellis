/** Behavior: T71-6 S1, each Curate tab opens on one summary line (2026-12-12). Real app.js and router, the shared
 *  T71-6 stub servers (curate-kinds-kit.mjs). What is pinned:
 *    - on every tab of every kind there is exactly ONE summary line, and it is the first thing on the tab;
 *    - it carries at most three counts, and every count that was read links to where that work is done (a zero on
 *      Contents or Structure is words: there is nothing to do there);
 *    - pressing a count lands on its tab and section, with the section open (a <details> section, and the database
 *      scope's own fold);
 *    - Describe leads with the publish state the band shows, then the tags and ratings counts;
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

test('Describe leads with the publish state, then the tags and ratings counts', async () => {
  const want = { repository: /^in Egeria/, database: /\S/, file_system: /^root folder/ };
  for (const kind of Object.keys(KINDS)) {
    const { document } = await onTab(kind, 'curate_describe');
    const line = summaryOf(document, 'curate_describe');
    const state = line.querySelector('[data-summary-state]');
    assert.ok(state, `${kind}: the line has a state`);
    assert.match(norm(state), want[kind], `${kind}: state "${norm(state)}"`);
    assert.doesNotMatch(norm(state), /Contents ›/, `${kind}: the state carries no link of its own`);
    assert.deepEqual(links(line).map(norm).map((w) => w.replace(/^\S+ /, '')), ['2 tags', '1 rating'], kind);
  }
});

test('a count lands on its section: tags on Findable, ratings on What people say', async () => {
  const { document, app } = await onTab('database', 'curate_describe');
  const [tags, ratings] = links(summaryOf(document, 'curate_describe'));
  assert.equal(tags.dataset.curateSummaryGoto, 'curate-band-findable');
  assert.equal(ratings.dataset.curateSummaryGoto, 'curate-band-people');
  assert.ok(document.getElementById('curate-band-findable'), 'the Findable band is the target');
  assert.ok(document.getElementById('curate-band-people'), 'the What people say band is the target');
  tags.click(); await wait(200);
  assert.equal(app.state.subTab, 'curate_describe');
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

test('a read that did not arrive says "not read", never 0, and is not a link', async () => {
  const { document } = await onTab('database', 'curate_describe', { fail: ['/api/curate/tags-detail/', '/api/curate/feedback/'] });
  const line = summaryOf(document, 'curate_describe');
  assert.match(norm(line), /tags not read/);
  assert.match(norm(line), /ratings not read/);
  assert.doesNotMatch(norm(line), /\b0 tags|\b0 ratings/);
  assert.equal(links(line).length, 0, 'nothing to link to');
});
