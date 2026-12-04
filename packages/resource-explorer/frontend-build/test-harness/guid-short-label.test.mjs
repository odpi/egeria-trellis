/** Short GUID labels: a GUID led by an Egeria type name ("FileFolder-<uuid>") keeps its type name and the first
 *  8 characters of its uuid; anything else is cut to 8 characters exactly as before. The pinned strings below are
 *  what each label site rendered before the shared helper, for a bare GUID and for an empty value. */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { makeDomEnvironment, ensureLoaderRegistered } from './dom-harness.mjs';

ensureLoaderRegistered();

const U = '3f2a1b4c-5d6e-4f70-8a9b-0c1d2e3f4a5b';

// Rendered by each site before the helper existed.
const BEFORE = {
  "fs-survey.published": { bare: "published · report 3f2a1b4c",
    empty: "published" },
  "fs-survey.derivedPublished": { bare: "in Egeria · report 3f2a1b4c",
    empty: "in Egeria · report " },
  "publish-table.requestActionWords": { bare: "requested · RFA 3f2a1b4c",
    empty: "requested · RFA " },
  "curate.curateWritesHtml": { bare: "<div class=\"text-caveat text-ink\"><span class=\"tnum\">0</span> entities</div><div class=\"text-caveat text-ink\"><span class=\"tnum\">0</span> contained assets you chose (files and folders)</div><div class=\"text-caveat text-ink\">no authored classifications — nothing set on the Enrichment pane yet</div><div class=\"text-caveat text-ink\">Owner · the person who publishes, as interim</div><div class=\"text-caveat text-ink\">License · not confirmed on the Enrichment pane</div><div class=\"text-caveat text-ink\"><span class=\"tnum\">0</span> survey reports already linked, not copied · <span class=\"font-mono\">3f2a1b4c…</span> is the asset</div>",
    empty: "<div class=\"text-caveat text-ink\"><span class=\"tnum\">0</span> entities</div><div class=\"text-caveat text-ink\"><span class=\"tnum\">0</span> contained assets you chose (files and folders)</div><div class=\"text-caveat text-ink\">no authored classifications — nothing set on the Enrichment pane yet</div><div class=\"text-caveat text-ink\">Owner · the person who publishes, as interim</div><div class=\"text-caveat text-ink\">License · not confirmed on the Enrichment pane</div><div class=\"text-caveat text-ink\"><span class=\"tnum\">0</span> survey reports already linked, not copied · <span class=\"font-mono\">null…</span> is the asset</div>" },
  "curate.blueprintRowHtml": { bare: "<div class=\"border-b border-rule py-s2\" data-blueprint=\"p::c\">\n    <div class=\"flex flex-wrap items-baseline gap-x-s2 gap-y-[2px]\">\n      <span class=\"font-mono text-answer text-ink\">c</span>\n      \n      \n      <span class=\"text-provenance text-ink-muted\">· <button data-blueprint-members=\"p::c\"\n        class=\"cursor-pointer bg-transparent p-0 text-accent-ink underline\"><span class=\"tnum\">0</span> of <span class=\"tnum\">0</span> members accepted<svg width=\"12\" height=\"12\" class=\"inline-block shrink-0 align-[-2px] \"\n    aria-hidden=\"true\" \n    ><use href=\"#i-chevron-right\"/></svg></button></span>\n    </div>\n    <div class=\"mt-[2px] flex flex-wrap items-baseline gap-x-s3 text-provenance\">\n      <span><span class=\"text-ink\">accepted</span></span>\n      \n      <button data-blueprint-verdict=\"accepted\" data-key=\"p::c\" class=\"cursor-pointer bg-transparent p-0 text-accent-ink underline\">change</button>\n      <button data-blueprint-verdict=\"rejected\" data-key=\"p::c\" class=\"cursor-pointer bg-transparent p-0 text-ink-muted underline\">reject</button>\n    </div>\n    <div class=\"mt-[2px] text-caveat text-ink\" data-in-egeria=\"yes\"><span class=\"text-state-ok\" data-cue=\"measured\" title=\"measured\"><span class=\"font-glyph\" aria-hidden=\"true\">✓</span> in Egeria</span> Solution Blueprint · <span class=\"font-mono\">3f2a1b4c…</span></div>\n             <div class=\"text-caveat text-ink-muted\">its members are not yet linked — none of its proposed members are in Egeria as their own elements yet, so there is nothing to link</div>\n  </div>",
    empty: "<div class=\"border-b border-rule py-s2\" data-blueprint=\"p::c\">\n    <div class=\"flex flex-wrap items-baseline gap-x-s2 gap-y-[2px]\">\n      <span class=\"font-mono text-answer text-ink\">c</span>\n      \n      \n      <span class=\"text-provenance text-ink-muted\">· <button data-blueprint-members=\"p::c\"\n        class=\"cursor-pointer bg-transparent p-0 text-accent-ink underline\"><span class=\"tnum\">0</span> of <span class=\"tnum\">0</span> members accepted<svg width=\"12\" height=\"12\" class=\"inline-block shrink-0 align-[-2px] \"\n    aria-hidden=\"true\" \n    ><use href=\"#i-chevron-right\"/></svg></button></span>\n    </div>\n    <div class=\"mt-[2px] flex flex-wrap items-baseline gap-x-s3 text-provenance\">\n      <span><span class=\"text-ink\">accepted</span></span>\n      \n      <button data-blueprint-verdict=\"accepted\" data-key=\"p::c\" class=\"cursor-pointer bg-transparent p-0 text-accent-ink underline\">change</button>\n      <button data-blueprint-verdict=\"rejected\" data-key=\"p::c\" class=\"cursor-pointer bg-transparent p-0 text-ink-muted underline\">reject</button>\n    </div>\n    <div class=\"mt-[2px] text-caveat text-ink\" data-in-egeria=\"yes\"><span class=\"text-state-ok\" data-cue=\"measured\" title=\"measured\"><span class=\"font-glyph\" aria-hidden=\"true\">✓</span> in Egeria</span> Solution Blueprint · <span class=\"font-mono\">…</span></div>\n             <div class=\"text-caveat text-ink-muted\">its members are not yet linked — none of its proposed members are in Egeria as their own elements yet, so there is nothing to link</div>\n  </div>" },
  "curate-scope.reanchorConfirmText": { bare: "Add DataContentForDataSet from 3f2a1b4c to each of the pack's 2 schemas.\nOnly adding: the pack's elements are not changed and nothing is deleted.\nAfter the press: 3 members.\nEvery relationship added is listed by its GUID, so each can be removed on its own.",
    empty: "Add DataContentForDataSet from undefine to each of the pack's 2 schemas.\nOnly adding: the pack's elements are not changed and nothing is deleted.\nAfter the press: 3 members.\nEvery relationship added is listed by its GUID, so each can be removed on its own." },
  "curate-scope.reanchorPlanHtml": { bare: "<div data-scope-endpoint-plan data-pairs=\"1\" class=\"mb-s1 text-caveat text-ink-muted\">\n    <div data-scope-endpoint-words>w</div>\n    <ul class=\"m-0 list-none p-0\"><li data-scope-plan-row=\"s\" data-re-guid=\"3f2a1b4c-5d6e-4f70-8a9b-0c1d2e3f4a5b\" data-pack-guid=\"3f2a1b4c-5d6e-4f70-8a9b-0c1d2e3f4a5b\" class=\"text-provenance\">\n      <span class=\"text-ink\">s</span> · RE <span class=\"font-mono\">3f2a1b4c</span> → <span class=\"font-mono\">3f2a1b4c</span> under 'f'\n      <div class=\"text-ink-muted\">rw · on RE's copy: 1 annotation naming it · 0 published rules · catalog target <span class=\"font-mono\">3f2a1b4c</span></div></li></ul></div>",
    empty: "<div data-scope-endpoint-plan data-pairs=\"1\" class=\"mb-s1 text-caveat text-ink-muted\">\n    <div data-scope-endpoint-words>w</div>\n    <ul class=\"m-0 list-none p-0\"><li data-scope-plan-row=\"s\" data-re-guid=\"\" data-pack-guid=\"\" class=\"text-provenance\">\n      <span class=\"text-ink\">s</span> · RE — → none\n      <div class=\"text-ink-muted\">rw · on RE's copy: 1 annotation naming it · 0 published rules · catalog target none</div></li></ul></div>" },
  "work-list-delete.deleteConfirmMessage": { bare: "Removes 'List' from Resource Explorer. Its 2 databases stay registered. The Egeria Collection it published stays in Egeria (3f2a1b4c). This cannot be undone.",
    empty: "Removes 'List' from Resource Explorer. Its 2 databases stay registered. It was never published to Egeria. This cannot be undone." },
};

async function load() {
  makeDomEnvironment();
  delete globalThis.localStorage;
  globalThis.fetch = async () => ({ ok: true, status: 200, json: async () => ({}) });
  const t = Math.random();
  const [label, fs, pt, cu, cs, wd] = await Promise.all([
    import(`/static/next/guid-label.js?t=${t}`),
    import('/static/next/fs-survey.js'),
    import('/static/next/stages/publish-table.js'),
    import('/static/next/stages/curate.js'),
    import('/static/next/stages/curate-scope.js'),
    import('/static/next/work-list-delete.js'),
  ]);
  return { shortGuid: label.shortGuid, fs, pt, cu, cs, wd };
}

/** The eight label sites, each called the way its pane calls it, with the GUID under test in the label's place. */
function sites({ fs, pt, cu, cs, wd }) {
  const W = fs.FOLDER_SURVEY_WORDS;
  return {
    'fs-survey.published': ['SurveyReport', (g) => W.published(g, '')],
    'fs-survey.derivedPublished': ['SurveyReport', (g) => W.derivedPublished(g)],
    'publish-table.requestActionWords': ['Annotation', (g) => pt.requestActionWords({ annotation_guid: g })],
    'curate.curateWritesHtml': ['FileFolder', (g) => cu.curateWritesHtml({ writes: { catalogued: true, asset_guid: g } }, [], 0)],
    'curate.blueprintRowHtml': ['SolutionBlueprint', (g) => cu.blueprintRowHtml({ perspective: 'p', cluster_name: 'c',
      verdict: { verdict: 'accepted' }, members: [], member_status: [], materialized: { guid: g } })],
    'curate-scope.reanchorConfirmText': ['RelationalDatabase', (g) => cs.reanchorConfirmText({ dataset: { linkType: 'DataContentForDataSet',
      toAdd: '2', membersAfter: '3', ...(g === undefined ? {} : { reGuid: g }) } })],
    'curate-scope.reanchorPlanHtml': ['DeployedDatabaseSchema', (g) => cs.reanchorPlanHtml({ plan: { pairs: 1, words: 'w', rows: [{ schema: 's',
      re_guid: g, pack_guid: g, pack_family: 'f', words: 'rw', hangs_off: { annotations: 1, rules: 0, catalog_target: g } }] } })],
    'work-list-delete.deleteConfirmMessage': ['Collection', (g) => wd.deleteConfirmMessage({ slug: 'wl', display_name: 'List',
      entity_type: 'database', egeria_guid: g }, 2)],
  };
}
// The empty value each site was recorded with (what its caller can hand it when there is no GUID).
const EMPTY = { 'curate.curateWritesHtml': null, 'curate-scope.reanchorConfirmText': undefined };
const emptyOf = (name) => (name in EMPTY ? EMPTY[name] : '');

/** What a site should render for a prefixed GUID: its bare-GUID output with the whole value carrying the type name
 *  and every short label "3f2a1b4c" becoming "<Type>-3f2a1b4c". */
function expectedPrefixed(bare, type) {
  return bare.split(U).join('\u0000').split(U.slice(0, 8)).join(`${type}-${U.slice(0, 8)}`).split('\u0000').join(`${type}-${U}`);
}

test('the helper: a type-prefixed GUID keeps its type name and the first 8 of its uuid', async () => {
  const { shortGuid } = await load();
  assert.equal(shortGuid(`FileFolder-${U}`), 'FileFolder-3f2a1b4c');
  assert.equal(shortGuid(`filefolder-${U}`), 'filefolder-3f2a1b4c');
  assert.equal(shortGuid(`FileFolder-${U.toUpperCase()}`), 'FileFolder-3F2A1B4C');
});

test('the helper: anything else is cut to 8 characters exactly as String(value).slice(0, 8)', async () => {
  const { shortGuid } = await load();
  const cases = [
    [U, '3f2a1b4c'], ['', ''], [null, 'null'], [undefined, 'undefine'], [12345678901, '12345678'],
    [`run-extract-${U}`, 'run-extr'], [`File_Folder-${U}`, 'File_Fol'], [`FileFolder--${U}`, 'FileFold'],
    [` FileFolder-${U}`, ' FileFol'], [`FileFolder-${U}-extra`, 'FileFold'], [`9Bad-${U}`, '9Bad-3f2'],
    ['FileFolder-3f2a1b4c', 'FileFold'], ['abc', 'abc'],
  ];
  for (const [value, want] of cases) {
    assert.equal(shortGuid(value), want, String(value));
    assert.equal(shortGuid(value), String(value).slice(0, 8), `same as before for ${String(value)}`);
  }
});

test('every site renders a bare GUID byte for byte as before', async () => {
  const all = sites(await load());
  assert.deepEqual(Object.keys(all).sort(), Object.keys(BEFORE).sort());
  for (const [name, [, render]] of Object.entries(all)) assert.equal(render(U), BEFORE[name].bare, name);
});

test('every site renders an empty value byte for byte as before', async () => {
  for (const [name, [, render]] of Object.entries(sites(await load()))) assert.equal(render(emptyOf(name)), BEFORE[name].empty, name);
});

test('every site labels a type-prefixed GUID with its type name and the first 8 of its uuid', async () => {
  for (const [name, [type, render]] of Object.entries(sites(await load()))) {
    const out = render(`${type}-${U}`);
    assert.equal(out, expectedPrefixed(BEFORE[name].bare, type), name);
    assert.ok(out.includes(`${type}-3f2a1b4c`), `${name} shows the type name and the uuid's start`);
  }
});

test('a Solution Blueprint GUID that is not a string is labelled from its string form, not an error', async () => {
  const { cu } = await load();
  const html = cu.blueprintRowHtml({ perspective: 'p', cluster_name: 'c', verdict: { verdict: 'accepted' }, members: [],
    member_status: [], materialized: { guid: 12345678901 } });
  assert.ok(html.includes('<span class="font-mono">12345678…</span>'));
});
