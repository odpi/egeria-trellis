/** Behavior: W2c Home rows (H2, H3, H5, H6, H7). SYNTHETIC data only. */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { makeDomEnvironment, ensureLoaderRegistered } from './dom-harness.mjs';

const text = (el) => (el ? el.textContent.replace(/\s+/g, ' ').trim() : null);
const AT = '2026-10-01T10:00:00Z';
const link = (section) => ({ type: 'filesystem', resource: 'tree', stage: 'curate', tab: 'curate_describe', section });
const need = (words, section, extra = {}) => ({ count: null, words, counts: true, link: link(section), ...extra });
const card = (extra = {}) => ({ kind: 'filesystem', slug: 'tree', numbers: [{ label: 'files', state: 'counted', value: 3, words: '3' }],
  status: [{ words: 'surveyed', at: AT }, { words: 'data classes matched', at: AT }], needs_you: [], in_flight: false, published: true, surveyed_at: AT,
  can_check: true, needs_attention: true, stale: { stale: false, counts: false }, button: { state: 'up_to_date', words: 'Up to date', enabled: false }, ...extra });
async function draw(c, layout = 'list') {
  const { document } = makeDomEnvironment(); ensureLoaderRegistered();
  const sv = await import('/static/next/start-view.js');
  const host = document.createElement('div');
  host.innerHTML = sv.cardBodyHtml(c, {}, { layout });
  return { host, sv, document };
}
const STALE = { stale: true, fix: 'survey', why: 'surveyed 81 days ago', limit_days: 30 };

test('H2: a resource nobody has taken on is listed for its real reason, not for its age', async () => {
  const needs = [need('not published yet', 'publish', { not_published: true, counts: false }), need('no description yet', 'description')];
  const attend = { state: 'attend', words: 'Add a description', enabled: true, link: link('description') };
  const { host, sv } = await draw(card({ stale: { ...STALE, counts: false }, needs_you: needs, button: attend }));
  assert.equal(text(host.querySelector('[data-start-reason]')), 'no description yet +2 more');
  assert.equal(text(host.querySelector('[data-start-press]')), 'Add a description');
  const taken = sv.cardReasons(card({ stale: { ...STALE, counts: true }, needs_you: [{ ...needs[0], counts: true }, needs[1]] }));
  assert.deepEqual(taken.map((r) => r.kind), ['stale', 'not_published', 'no_description'], 'taken on: its age comes first');
});

test('H3: type, decision and dates are one line, and the age is said without its limit', async () => {
  const { host, sv, document } = await draw(card({ stale: { ...STALE, counts: true }, button: { state: 'survey_again', words: 'Survey again', enabled: true, run: 'r' } }));
  const why = host.querySelector('[data-start-reason]');
  assert.equal(text(why), 'stale: surveyed 81 days ago');
  assert.match(why.title, /30 days/, 'the limit is in the hover');
  const head = document.createElement('div');
  assert.equal(sv.lookedWords({ surveyed_at: AT, last_looked_at: AT }), '', 'the same time is not said twice');
  head.innerHTML = sv.cardHeadHtml({ kind: 'filesystem', slug: 'tree', name: 'Tree', disposition: 'using', surveyed_at: AT, owner: '', owner_words: 'no owner recorded' });
  assert.equal(head.children.length, 2, 'the name, then one line');
  assert.match(text(head.querySelector('[data-start-what]')), /File system.*using.*surveyed .*last activity|File system.*using.*surveyed .*no activity yet/i);
});

test('H5: "more" holds only what the row does not say', async () => {
  const { host } = await draw(card({ needs_you: [need('no description yet', 'description'), need('2 classes to review', 'data-classes')],
    button: { state: 'review', words: 'Review', enabled: true, link: link('data-classes') } }));
  const fold = host.querySelector('[data-start-more]');
  assert.equal(text(host.querySelector('[data-start-reason]')), '2 classes to review +1 more');
  assert.doesNotMatch(text(fold), /2 classes to review/);
  assert.match(text(fold), /no description yet/);
  assert.doesNotMatch(text(fold), /\bsurveyed\b/, 'the row has the survey date');
  assert.match(text(fold), /data classes matched/);
});

test('H5: a reason the press does not answer is itself the way there', async () => {
  const { host } = await draw(card({ needs_you: [need('no description yet', 'description')],
    button: { state: 'publish', words: 'Publish', enabled: true, link: link('publish') } }));
  assert.deepEqual(JSON.parse(host.querySelector('[data-start-reason] [data-start-need]').dataset.startLink), link('description'));
});

test('H6: the workbench and Check for changes are small links under the press; the workbench is offered once', async () => {
  for (const layout of ['list', 'cards']) {
    const { host } = await draw(card(), layout);
    const under = host.querySelector('[data-start-press-links]');
    assert.ok(under.querySelector('[data-start-open]') && under.querySelector('[data-start-check-changes]'), layout);
    assert.equal(host.querySelector('[data-start-more] [data-start-open]'), null);
  }
  const { host } = await draw(card({ button: { state: 'could_not_read', words: 'x', enabled: false, why: 'Part could not be read.' } }));
  assert.equal(host.querySelectorAll('[data-start-open]').length, 1);
});

test('H7: with no perspective chosen the row is one line until it is opened', async () => {
  const { document, window } = makeDomEnvironment(); ensureLoaderRegistered();
  globalThis.location = window.location; globalThis.history = window.history;
  globalThis.fetch = async () => ({ ok: true, status: 200, json: async () => [] });
  document.body.innerHTML = readFileSync(new URL('../../resource_explorer/web/static/next/index.html', import.meta.url), 'utf8')
    .split(/<body[^>]*>/)[1].split('</body>')[0].replace(/<script[\s\S]*?<\/script>/g, '');
  const app = await import('/static/next/app.js');
  Object.assign(app.state, { perspectives: ['Steward', 'Privacy'], activePerspectives: new Set(), perspectivesOpen: false });
  app.renderPerspectiveRow();
  const row = document.getElementById('perspective-row');
  assert.match(text(row), /^Perspective · none chosen · choose from 2$/);
  row.querySelector('button').click();
  assert.equal(row.querySelectorAll('[data-persp]').length, 2);
  Object.assign(app.state, { activePerspectives: new Set(['Privacy']), perspectivesOpen: false });
  app.renderPerspectiveRow();
  assert.equal(row.querySelectorAll('[data-persp]').length, 2, 'one chosen: the chips show');
  app.state.activePerspectives = new Set();
});
