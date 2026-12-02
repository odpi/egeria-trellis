/* What each kind of resource is called on screen: the one map.
 *
 * Keys are the UI's own kind ids ('repo' | 'db' | 'filesystem' | 'open_data'); the API's 'database' is accepted
 * as an alias. Display words only: no API value, route or storage key is read from here, and apiEntityType()
 * (app.js) is unchanged. A LEAF module (no imports), so any pane can use it.
 *
 *   one / many   the lower-case noun, for use inside a sentence ("Remove 3 file systems")
 *   title        the plural, capitalised, for chips and group headings ("File systems")
 *
 * "File system", never "file share" or "FS". */
const KINDS = {
  repo:       { one: 'repository',  many: 'repositories', title: 'Repositories' },
  db:         { one: 'database',    many: 'databases',    title: 'Databases' },
  filesystem: { one: 'file system', many: 'file systems', title: 'File systems' },
  open_data:  { one: 'dataset',     many: 'datasets',     title: 'Open data' },
};
const ALIAS = { database: 'db' };

const entry = (kind) => KINDS[ALIAS[kind] || kind] || null;

/** The lower-case noun for a kind, singular for n === 1 and plural otherwise. Unknown kinds: the id itself. */
export function kindNoun(kind, n = 1) {
  const e = entry(kind);
  return e ? (n === 1 ? e.one : e.many) : String(kind);
}

/** The capitalised plural ("Repositories", "Databases", "File systems", "Open data"). Unknown kinds: the id. */
export function kindTitle(kind) {
  const e = entry(kind);
  return e ? e.title : String(kind);
}
