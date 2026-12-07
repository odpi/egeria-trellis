/** Behaviour: the Pele diagram-renderer trial (re-api.js, renderMermaidSvg). Off unless a browser opts in with
 *  `?diagrams=pele`; then Pele draws in the browser and the diagram route is not asked; a source Pele cannot
 *  draw still goes to the route; `?diagrams=kroki` turns it off again. Real module; fetch and Pele are stubbed. */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { makeDomEnvironment, ensureLoaderRegistered } from './dom-harness.mjs';

const SOURCE = 'flowchart LR\n  a --> b';

async function setUp(search, peleRender) {
  const { window } = makeDomEnvironment();
  window.history.replaceState(null, '', `/next/${search}`);
  globalThis.location = window.location;
  const asked = [];
  globalThis.fetch = async (url, init) => {
    asked.push({ url: String(url), source: JSON.parse(init.body).source });
    return { ok: true, status: 200, text: async () => '<svg data-from="kroki"></svg>' };
  };
  globalThis.pele = peleRender ? { render: peleRender } : undefined;
  ensureLoaderRegistered();
  const api = await import('/static/re-api.js');
  return { api, asked, window };
}

const drawn = (src) => ({ svg: `<svg data-from="pele" data-chars="${src.length}"></svg>` });

test('without opting in, the diagram route draws it and Pele is not called', async () => {
  let called = 0;
  const { api, asked } = await setUp('', (src) => { called += 1; return drawn(src); });
  assert.equal(api.diagramRenderer(), 'kroki');
  assert.equal(await api.renderMermaidSvg(SOURCE), '<svg data-from="kroki"></svg>');
  assert.deepEqual(asked, [{ url: '/api/diagrams/mermaid', source: SOURCE }]);
  assert.equal(called, 0);
});

test('opted in, Pele draws it, the route is not asked, and the choice is kept', async () => {
  const { api, asked, window } = await setUp('?diagrams=pele', drawn);
  assert.equal(await api.renderMermaidSvg(SOURCE), `<svg data-from="pele" data-chars="${SOURCE.length}"></svg>`);
  assert.deepEqual(asked, []);
  window.history.replaceState(null, '', '/next/');
  assert.equal(api.diagramRenderer(), 'pele');
  assert.match(await api.renderMermaidSvg(SOURCE), /data-from="pele"/);
});

test('opted in, a source Pele cannot draw goes to the route', async () => {
  const { api, asked } = await setUp('?diagrams=pele', () => { throw new Error('Parse error on line 2'); });
  const info = console.info;
  const said = [];
  console.info = (m) => said.push(m);
  try {
    assert.equal(await api.renderMermaidSvg(SOURCE), '<svg data-from="kroki"></svg>');
  } finally {
    console.info = info;
  }
  assert.deepEqual(asked, [{ url: '/api/diagrams/mermaid', source: SOURCE }]);
  assert.match(said[0], /Pele could not draw this diagram; using the diagram service \(Parse error on line 2\)/);
});

test('?diagrams=kroki turns the trial off again', async () => {
  const { api, asked, window } = await setUp('?diagrams=pele', drawn);
  assert.equal(api.diagramRenderer(), 'pele');
  window.history.replaceState(null, '', '/next/?diagrams=kroki');
  assert.equal(await api.renderMermaidSvg(SOURCE), '<svg data-from="kroki"></svg>');
  assert.equal(asked.length, 1);
  window.history.replaceState(null, '', '/next/');
  assert.equal(api.diagramRenderer(), 'kroki');
});
