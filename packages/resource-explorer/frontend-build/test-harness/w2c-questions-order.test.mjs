/** W2c D1, D2, D4 and A6: the checklist opens with what is answered, what Resource Explorer can't answer is one closed
 *  line, no builder's note is drawn, and stored sizes and times read as sizes and times. */
import test from 'node:test';
import assert from 'node:assert/strict';
import { makeDomEnvironment, loadAppModule } from './dom-harness.mjs';

const known = (headline) => ({ answerable: true, facts: [{ analysis_id: 'a', is_known: true, state: 'measured', headline }] });
const QUESTIONS = [
  { question: 'Gap?', kind: 'gap', note: 'GAP: design §16.5 reads pg_settings', answering_mechanism: 'Track 1' },
  { question: 'Held?', kind: 'direct', note: 'N/A — direct field (Project.description)' },
  { question: 'Unrun?', kind: 'analysis', analysis_ids: ['a'] },
  { question: 'Empty?', kind: 'analysis', analysis_ids: ['a'] },
  { question: 'Size?', kind: 'analysis', analysis_ids: ['a'] },
];

async function setup() {
  const { document } = makeDomEnvironment();
  const app = await loadAppModule();
  Object.assign(app.state, { questions: QUESTIONS, answers: new Map(), resourceType: 'filesystem', enrichment: {} });
  const host = document.createElement('div');
  host.innerHTML = app.questionListHtml();
  document.body.append(host);
  const names = (sel) => [...host.querySelector(sel).children].map((r) => QUESTIONS[Number(r.dataset.questionRow)].question);
  return { app, host, names };
}

test('answered first, what cannot be answered under one closed line with its count', async () => {
  const { app, host, names } = await setup();
  app.placeQuestionRows();
  assert.deepEqual(names('[data-questions-cannot-rows]'), ['Gap?'], 'a gap is known before any answer is back');
  assert.match(host.querySelector('summary').textContent, /^1 question Resource Explorer/);

  app.state.answers.set('Gap?', { answerable: false, facts: [] });
  app.state.answers.set('Held?', { answerable: false, facts: [] });
  app.state.answers.set('Unrun?', { answerable: false, facts: [] });
  app.state.answers.set('Empty?', { answerable: true, facts: [{ analysis_id: 'a', is_known: true, state: 'nothing_found' }] });
  app.state.answers.set('Size?', known('40,670,512,103 bytes'));
  app.placeQuestionRows({ sort: true });
  assert.deepEqual(names('[data-questions-main]'), ['Size?', 'Empty?', 'Unrun?'], 'an answer, then a look that found nothing, then what has not run');
  assert.deepEqual(names('[data-questions-cannot-rows]'), ['Gap?', 'Held?']);
  const fold = host.querySelector('[data-questions-cannot]');
  assert.equal(fold.open, false);
  assert.match(host.querySelector('summary').textContent, /^2 questions Resource Explorer can't answer yet$/);

  app.state.answers.set('Held?', known('it is a data lake'));
  app.placeQuestionRows();
  assert.deepEqual(names('[data-questions-main]').sort(), ['Empty?', 'Held?', 'Size?', 'Unrun?'], 'an answer that arrives later comes out of the fold');
});

test("a row draws the server's reason, never the catalog's own note", async () => {
  const { app } = await setup();
  for (const q of QUESTIONS.slice(0, 2)) {
    for (const env of [{ answerable: false, facts: [], blocked_reason: 'No survey reads this.' }, { answerable: false, facts: [] }]) {
      assert.doesNotMatch(app.rowInner(q, 0, env), /GAP|§|pg_settings|Track 1|Project\.description/);
    }
  }
});

test('stored sizes, counts and times read as a person writes them', async () => {
  makeDomEnvironment();
  await loadAppModule();
  const { plainWords, measureLabel } = await import('/static/trellis-ui/format.js');
  const { scalarMeasures } = await import('/static/trellis-ui/envelope.js');
  assert.equal(plainWords('newest 2026-12-14T15:23:18.010398+00:00 · 40,670,512,103 bytes'), 'newest 2026-12-14 15:23 · 40.7 GB');
  assert.equal(plainWords('grew by +12,288 bytes'), 'grew by +12.3 KB');
  assert.equal(plainWords('17% of the bytes, 12 bytes'), '17% of the bytes, 12 bytes');
  assert.equal(scalarMeasures({ entry_count: 31071, total_size_bytes: 40670512103 }), 'files and folders 31,071 · total size 40.7 GB');
  assert.equal(measureLabel('table_count'), 'table count');
});
