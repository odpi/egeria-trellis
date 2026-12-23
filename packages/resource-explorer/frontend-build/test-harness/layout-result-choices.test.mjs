/** The layout check's row on the publish table: three choices of its own, in the server's words. */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { makeDomEnvironment, ensureLoaderRegistered } from './dom-harness.mjs';

ensureLoaderRegistered();
makeDomEnvironment();
globalThis.fetch = async () => ({ ok: true, status: 200, json: async () => ({}) });
const { rowHtml, nothingToDecide } = await import('/static/next/stages/publish-table.js');

const CHOICES = [
  { value: 'publish', label: 'Summary', help: 'the score and the counts, with no file names' },
  { value: 'paths', label: 'Findings with paths', help: 'also up to 100 problems, with their paths' },
  { value: 'keep', label: 'Keep in RE', help: 'nothing goes to Egeria' }];
const row = (over = {}) => ({
  analysis_id: 'fs_layout_conformance', analysis: 'Layout check', measure: 'fs_layout_conformance',
  locator: 'fs_layout_conformance/fs_layout_conformance', unit: '%', state: 'measured', as_of: '2026-12-23T08:30:00',
  confidence: { form: 'measured', words: 'measured' }, scope: 'resource', value: 97, value_words: '97%', result_kind: 'measure',
  writes_as: { route: 'native', type: 'DirectoryStructureAnnotation', words: 'DirectoryStructureAnnotation', writable: true, why: '' },
  publishable: true, why_not: '', choice: null, default: { choice: 'publish', why: '' }, goes: true, choices: CHOICES,
  choice_note: '', published: { state: 'local', words: 'local · not published' }, ...over });
const chosen = (html) => [...html.matchAll(/●<\/span> ([^<]+)</g)].map((m) => m[1]);

test('untouched, Summary is the one marked, with what it sends', () => {
  const html = rowHtml(row(), true, 'filesystem');
  assert.deepEqual(chosen(html), ['Summary']);
  for (const c of CHOICES) assert.ok(html.includes(c.label), c.label);
  assert.match(html, /data-choice-help>the score and the counts, with no file names</);
  assert.match(html, /will publish/);
  assert.doesNotMatch(html, /Goes to Egeria/);
  assert.doesNotMatch(html, /data-choice-note/);
});

test('a choice says who made it, and the note about earlier publishes shows', () => {
  const html = rowHtml(row({ choice: { choice: 'paths', by: 'erin', at: '2026-12-23T09:00:00' }, choice_note: 'one result <b>' }), true, 'filesystem');
  assert.deepEqual(chosen(html), ['Findings with paths']);
  assert.match(html, /erin/);
  assert.match(html, /data-choice-note>one result &lt;b&gt;</);
});

test('paths that cannot go leave the choices usable and say why', () => {
  const r = row({ goes: false, publishable: false, why_not: 'the findings were not kept', choice: { choice: 'paths', by: 'erin', at: '2026-12-23T09:00:00' } });
  const html = rowHtml(r, true, 'filesystem');
  assert.equal(nothingToDecide(r), false);
  assert.match(html, /nothing goes/);
  assert.match(html, /data-why-not[^>]*>the findings were not kept</);
  assert.doesNotMatch(html, /role="group"[\s\S]*?<button[^>]* disabled>/);
});

test('signed out, no choice can be pressed', () => {
  const html = rowHtml(row(), false, 'filesystem');
  assert.equal([...html.matchAll(/<button[^>]* disabled>/g)].length, 3);
});

test('a folder Egeria surveys has nothing to decide, and says why', () => {
  const r = row({ publishable: false, goes: false, choices: undefined, why_not: "Egeria surveys this folder, so the layout result there is Egeria's own" });
  assert.equal(nothingToDecide(r), true);
  assert.match(rowHtml(r, true, 'filesystem'), /the layout result there is Egeria/);
});
