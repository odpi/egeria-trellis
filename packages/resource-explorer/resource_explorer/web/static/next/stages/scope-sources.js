/* Words about WHICH survey a schema list was read from, shared by the Curate
 * scope tree (curate-scope.js) and the Schema Inventory pane (app.js) so the
 * two screens name their sources identically. No imports: both sides load it.
 *
 * Slice A2.1: the Schema Inventory pane used to read RE's own credential-scoped
 * local survey alone and say nothing about that, while Curate read the fuller
 * Egeria native survey. Both now read `catalogue_scope.resolve_node_set`. */

export const SOURCE_WORD = { egeria: 'Egeria survey', local: 'RE local survey' };
export const EGERIA_NOT_MEASURED = "Egeria's survey has not measured schemas";   // placeholder words for the designer
export const md = (iso) => String(iso || '').slice(5, 10);

/** One sentence naming the survey a schema list was read from and, when the two
 *  surveys disagree on the counts, BOTH:
 *  "29 schemas · Egeria survey 10-04 · RE's own survey saw 8 schemas, 61 tables, 10-03". */
export function inventoryHeaderText(sources) {
  if (!sources || !sources.chosen) return '';
  const ch = sources.chosen; const eg = sources.egeria || {}; const lo = sources.local || {};
  const head = `${ch.schemas} schemas · ${SOURCE_WORD[ch.kind] || ch.kind} ${md(ch.as_of)}`;
  if (lo.state === 'unreadable') return `${head} · RE's own survey could not be read`;
  // Egeria's survey never measured schemas: say so, never a 0 (a zero is a measurement).
  if (ch.kind === 'local' && eg.state === 'not_measured') return `${head} · ${EGERIA_NOT_MEASURED}`;
  if (!sources.disagree) return head;
  if (ch.kind === 'local' && eg.state !== 'measured') return head;
  if (ch.kind === 'local') {
    return `${head} · Egeria's survey saw ${eg.schema_count} schemas, ${eg.table_count} tables, ${md(eg.surveyed_at)}`;
  }
  return `${head} · RE's own survey saw ${lo.schema_count} schemas, ${lo.table_count} tables, ${md(lo.surveyed_at)}`;
}

/** "from Egeria survey 10-04", plus "rows from RE local survey 10-03" for a fact the
 *  node's own source lacked and another survey supplied. '' when the node has no source. */
export function nodeSourceLine(node) {
  const own = (node && node.source) || {};
  if (!own.kind) return '';
  const say = (src) => `${SOURCE_WORD[src.kind] || src.kind} ${md(src.as_of)}`;
  const parts = [`from ${say(own)}`];
  Object.entries(node.facts_from || {}).forEach(([fact, src]) => {
    if (src && (src.kind !== own.kind || src.as_of !== own.as_of)) parts.push(`${fact} from ${say(src)}`);
  });
  return parts.join(' · ');
}

/** The page-level credential line. It is about ONE survey, RE's own, and says so:
 *  "RE's own survey 10-03: connected as surveyor, sees 6 of 8 schemas, SELECT on 3 of 61
 *  relations; counts from that survey are scoped to this credential". `thin` is true
 *  when the credential cannot see everything; the scoped sentence is only said then. */
export function credentialLineText(cap, at, relTotal, relSelect) {
  // A probe stored before a count was kept has no such count: its clause says so, never "0 of 0".
  const both = (a, b) => a != null && b != null;
  const schemas = both(cap.schema_visible, cap.schema_total);
  const relations = both(relSelect, relTotal);
  const thin = (relations && relSelect < relTotal) || (schemas && cap.schema_visible < cap.schema_total);
  const when = md(at) ? ` ${md(at)}` : '';
  // W40: said only when both logins are known and differ; never a password or key.
  const who = cap.connected_as || '(unknown)';
  const stored = cap.stored_login || '';
  const differs = !!cap.connected_as && !!stored && cap.connected_as !== stored;
  const whoWords = !differs ? who
    : cap.credential_typed ? `${who} (a credential typed for that run; the stored login is ${stored})`
      : `${who} (not the stored login, ${stored}; the login may have changed since)`;
  const text = `RE's own survey${when}: connected as ${whoWords}, `
    + `${schemas ? `sees ${cap.schema_visible} of ${cap.schema_total} schemas` : 'schemas it sees: not recorded'}, `
    + `${relations ? `SELECT on ${relSelect} of ${relTotal} relations` : 'relations it can read: not recorded'}`
    + (thin ? '; counts from that survey are scoped to this credential' : '');
  return { text, thin };
}

/* ── the scope section's one-line collapse (Curate, catalogue scope) ────────
 * Pure functions, no imports, so a test can run them under node. */

const isCount = (n) => typeof n === 'number' && Number.isFinite(n);

/* The marker under the scope header ("Saved in Resource Explorer · not yet catalogued in
 * Egeria") used to be a constant here. Curate slice B makes it state-derived: the server
 * builds it from the commit's proof rows (catalogue_commit._header) and curate-scope.js draws
 * what it is sent, so a catalogued scope can never carry the "not yet catalogued" words. */

/** The ONE line of essentials, or '' while no scope is declared:
 *  "Your scope: 3 of 29 schemas · declared by dan 10-04 · Egeria's latest survey covers 29 schemas, 412 tables".
 *  A clause whose figures are not available is omitted, never filled with zero or a guess. */
export function scopeCollapsedText(view) {
  const d = (view && view.declared) || {};
  if (!d.declared) return '';
  const c = view.counts || {};
  const sv = view.survey || {};
  const parts = [];
  // "known to RE" says which m this is: the schemas RE knows on the database, which can differ
  // from the count Egeria's latest survey covers (said in its own clause below).
  parts.push(isCount(c.schemas_catalogue) && isCount(c.schemas_offered)
    ? `Your scope: ${c.schemas_catalogue} of ${c.schemas_offered} schemas known to RE` : 'Your scope');
  const decl = [d.by ? `declared by ${d.by}` : 'declared', md(d.at)].filter(Boolean).join(' ');
  parts.push(decl);
  if (sv.state === 'measured') {
    const figs = [];
    if (isCount(sv.schema_count)) figs.push(`${sv.schema_count} schemas`);
    if (isCount(sv.table_count)) figs.push(`${sv.table_count} tables`);
    if (figs.length) parts.push(`Egeria's latest survey covers ${figs.join(', ')}`);
  }
  return parts.join(' \u00b7 ');
}

/** localStorage key for the person's choice, per person per database; '' when nobody is signed in. */
export function scopeCollapseKey(person, slug) {
  return person && slug ? `re-next.scopeSection.${person}.${slug}` : '';
}

/** 'open' | 'collapsed' | '' (nothing remembered, or storage unavailable). Never throws. */
export function readScopePref(storage, person, slug) {
  const key = scopeCollapseKey(person, slug);
  if (!key) return '';
  try {
    const v = storage && storage.getItem(key);
    return v === 'open' || v === 'collapsed' ? v : '';
  } catch { return ''; }
}

/** Remember the choice. Returns whether it was stored; the page works either way. */
export function writeScopePref(storage, person, slug, open) {
  const key = scopeCollapseKey(person, slug);
  if (!key) return false;
  try { storage.setItem(key, open ? 'open' : 'collapsed'); return true; } catch { return false; }
}

/** Open until a scope has been declared, whatever is stored (a stored 'collapsed' takes effect
 *  only once a scope is declared); collapsed after, unless the person remembered 'open'. */
export function scopeStartsOpen(view, pref) {
  if (!((view && view.declared) || {}).declared) return true;
  if (pref === 'open') return true;
  if (pref === 'collapsed') return false;
  return !((view && view.declared) || {}).declared;
}
