/** Short labels for Egeria GUIDs. */

// A whole value that is a GUID led by one Egeria type name ("FileFolder-<uuid>"), the same shape the
// server accepts (resource_explorer/egeria_ids.py) and the activity pane finds.
const PREFIXED_GUID = /^([A-Za-z][A-Za-z0-9]*-)([0-9a-f]{8})-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** The first 8 characters of a GUID, for a label. A type-prefixed GUID keeps its type name and the first 8
 *  characters of its uuid ("FileFolder-3f2a1b4c"); anything else is cut to 8 characters exactly as before. */
export function shortGuid(value) {
  const m = typeof value === 'string' ? PREFIXED_GUID.exec(value) : null;
  return m ? `${m[1]}${m[2]}` : String(value).slice(0, 8);
}
