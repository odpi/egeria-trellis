/** A completed server survey names the databases it has no result for: always something on screen (missing, none
 *  missing, or could not check), read once per report however often the rows repaint. */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { makeDomEnvironment, ensureLoaderRegistered } from './dom-harness.mjs';

makeDomEnvironment();
ensureLoaderRegistered();
const ns = await import('/static/next/stages/native-surveys.js');

const row = (over = {}) => ({ discovered: [], run: { state: 'complete', report_guid: 'rep-1' }, ...over });
const AT = '2026-12-22T10:00:00+00:00';
const text = (html) => { const d = document.createElement('div'); d.innerHTML = html; return d.textContent.replace(/\s+/g, ' '); };
const answer = (body, status = 200) => { let n = 0;
  globalThis.fetch = async () => { n += 1; return { ok: status < 400, status, statusText: 'x', json: async () => body }; };
  return () => n; };
const host = (guid) => { const d = document.createElement('div'); d.innerHTML = ns.discoveredDatabasesHtml(row({ run: { state: 'complete', report_guid: guid } })); return d; };

test('the check is on a completed server survey only, even when it found no database', () => {
  assert.match(ns.discoveredDatabasesHtml(row()), /data-native-without-result="rep-1"/);
  assert.equal(ns.discoveredDatabasesHtml(row({ run: { state: 'running', report_guid: 'rep-1' } })), '');
  assert.equal(ns.discoveredDatabasesHtml(row({ run: { state: 'report_incomplete', report_guid: 'rep-1' } })), '');
  assert.equal(ns.discoveredDatabasesHtml(row({ discovered: undefined })), '');
});

test('registered databases are named and the others are a number, with no reason claimed', () => {
  const html = ns.withoutResultHtml({ compared_with: 'server', compared: 5, read_at: AT,
    missing: ['orders', '<b>x'], unregistered_missing: 3 });
  const t = text(html);
  assert.match(t, /orders no result/);
  assert.match(t, /<b>x no result/);
  assert.match(t, /3 more not registered here/);
  assert.match(t, /Egeria did not report why/);
  assert.doesNotMatch(t, /couldn't check/);
});

test('only unregistered ones missing is still said, never "every database has a result"', () => {
  const t = text(ns.withoutResultHtml({ compared_with: 'server', compared: 5, read_at: AT, missing: [], unregistered_missing: 1 }));
  assert.match(t, /1 not registered here/);
  assert.doesNotMatch(t, /every database/);
});

test('none missing is said, not drawn as nothing', () => {
  assert.match(text(ns.withoutResultHtml({ compared_with: 'server', missing: [], read_at: AT })), /every database on the server's list has a result/);
});

test('a database Egeria could not survey has its reason, and nothing claims Egeria gave none', () => {
  const t = text(ns.withoutResultHtml({ compared_with: 'server', compared: 3, read_at: AT, missing: ['orders'],
    reasons: { orders: "the login the survey used can't open it" }, unregistered_missing: 2, unexplained: 0 }));
  assert.match(t, /orders no result · the login the survey used can't open it/);
  assert.match(t, /2 more not registered here/);
  assert.doesNotMatch(t, /did not report why|every database/);
});

test('a mix says how many Egeria gave no reason for', () => {
  const t = text(ns.withoutResultHtml({ compared_with: 'server', compared: 3, read_at: AT, missing: ['orders', 'sales'],
    reasons: { orders: 'the survey of it failed' }, unregistered_missing: 0, unexplained: 1 }));
  assert.match(t, /For 1 of these, Egeria did not report why/);
});

test('a database surveyed only in part says so beside it', () => {
  const found = [{ name: 'a', re_slug: '', state: 'found', control: '', note: 'partly surveyed: some of its information could not be read' },
    { name: 'b', re_slug: '', state: 'found', control: '', note: '' }];
  const d = document.createElement('div'); d.innerHTML = ns.discoveredDatabasesHtml(row({ discovered: found }));
  assert.equal(d.querySelectorAll('[data-native-db-note]').length, 1);
});

test('the report says how many annotations it leaves out, and nothing when it leaves out none', () => {
  assert.match(text(ns.notShownHtml({ annotations_not_shown: 1 })), /1 annotation is not shown/);
  assert.equal(ns.notShownHtml({ annotations_not_shown: 0 }), '');
});

test('a list that could not be read says so, and what it compared with instead', () => {
  const t = text(ns.withoutResultHtml({ compared_with: 'registered', compared: 2, not_read: 'refused', missing: [], read_at: AT }));
  assert.match(t, /couldn't check whether any database is missing/);
  assert.match(t, /refused/);
  assert.match(t, /the 2 registered here each have a result/);
  assert.doesNotMatch(t, /every database/);
});

test('repaints share one read of the server', async () => {
  const reads = answer({ applies: true, compared_with: 'server', missing: [], read_at: AT });
  const [a, b] = [host('rep-shared'), host('rep-shared')];
  await Promise.all([ns.fillWithoutResult(a, 'db'), ns.fillWithoutResult(b, 'db')]);
  await ns.fillWithoutResult(host('rep-shared'), 'db');
  assert.equal(reads(), 1);
  assert.match(b.textContent, /every database/);
});

test('a failed check says so and is asked again next time', async () => {
  const reads = answer({ detail: 'Sign in to compare this survey with the server\'s databases.' }, 401);
  const h = host('rep-fail');
  await ns.fillWithoutResult(h, 'db');
  assert.match(h.textContent, /couldn't check whether any database is missing/);
  await ns.fillWithoutResult(host('rep-fail'), 'db');
  assert.equal(reads(), 2);
});
