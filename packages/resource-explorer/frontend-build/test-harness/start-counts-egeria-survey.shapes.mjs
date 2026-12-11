/** Generated from the server's own code (start_summary.card / cards over a real Egeria Folder Survey read-back, as
 *  tests/test_start_counts_egeria_survey.py builds it). Names are SYNTHETIC. */
export const SHAPES = {
 "done": {
  "card": {
   "kind": "filesystem",
   "slug": "trial_counts",
   "numbers": [
    {
     "label": "files",
     "label_one": "file",
     "value": 42,
     "state": "counted",
     "words": "42"
    },
    {
     "label": "data files",
     "label_one": "data file",
     "value": null,
     "state": "not_counted_yet",
     "words": "not counted by Egeria's survey"
    },
    {
     "label": "kinds of data found",
     "label_one": "kind of data found",
     "value": null,
     "state": "not_matched",
     "words": "data classes not matched yet"
    }
   ],
   "status": [
    {
     "words": "surveyed by Egeria's Folder Survey",
     "at": "2026-10-20T11:00:00+00:00"
    }
   ],
   "status_words": "surveyed by Egeria's Folder Survey 2026-10-20 11:00",
   "needs_you": [
    {
     "count": null,
     "words": "no description yet",
     "counts": true,
     "link": {
      "type": "filesystem",
      "resource": "trial_counts",
      "stage": "curate",
      "tab": "curate_describe",
      "section": "description"
     }
    }
   ],
   "button": {
    "state": "match",
    "words": "Match data classes",
    "in_flight": false,
    "enabled": true,
    "run": "filesystem_match",
    "steps": [
     {
      "kind": "press",
      "press": "match-classes",
      "label": "Match data classes"
     }
    ]
   },
   "in_flight": false,
   "in_flight_words": "",
   "in_flight_since": null,
   "last_activity_at": "2026-12-10T16:54:06.030386+00:00",
   "last_run_failed": "",
   "published": true,
   "disposition": "undecided",
   "taken_on": false,
   "needs_attention": true,
   "not_published": false,
   "stale": {
    "stale": true,
    "fix": "survey",
    "why": "surveyed 51 days ago, more than 30 days",
    "source_words": ""
   },
   "could_not_read": [],
   "surveyed_at": "2026-10-20T11:00:00+00:00",
   "surveyed_by": "egeria",
   "imported_at": null,
   "import_unread": false,
   "source_modified_at": null
  },
  "row": {
   "kind": "filesystem",
   "slug": "trial_counts",
   "name": "Trial counts",
   "disposition": "undecided",
   "disposition_state": "set",
   "surveyed_at": "2026-10-20T11:00:00+00:00",
   "imported_at": null,
   "import_unread": false,
   "source_modified_at": null,
   "owner": null,
   "owner_words": "no owner recorded",
   "last_looked_at": "2026-10-20T11:00:00+00:00",
   "described": false,
   "workbench": {
    "type": "filesystem",
    "resource": "trial_counts"
   }
  }
 },
 "running": {
  "card": {
   "kind": "filesystem",
   "slug": "trial_counts",
   "numbers": [
    {
     "label": "files",
     "label_one": "file",
     "value": null,
     "state": "not_surveyed",
     "words": "not surveyed yet"
    },
    {
     "label": "data files",
     "label_one": "data file",
     "value": null,
     "state": "not_surveyed",
     "words": "not surveyed yet"
    },
    {
     "label": "kinds of data found",
     "label_one": "kind of data found",
     "value": null,
     "state": "not_surveyed",
     "words": "not surveyed yet"
    }
   ],
   "status": [
    {
     "words": "not surveyed yet",
     "at": null
    }
   ],
   "status_words": "not surveyed yet",
   "needs_you": [
    {
     "count": null,
     "words": "no description yet",
     "counts": true,
     "link": {
      "type": "filesystem",
      "resource": "trial_counts",
      "stage": "curate",
      "tab": "curate_describe",
      "section": "description"
     }
    }
   ],
   "button": {
    "state": "overview",
    "words": "Get a quick overview",
    "in_flight": true,
    "enabled": false,
    "run": "filesystem_scouting_survey"
   },
   "in_flight": true,
   "in_flight_words": "Egeria is surveying this folder",
   "in_flight_since": "2026-12-10T16:54:08.544802",
   "last_activity_at": null,
   "last_run_failed": "",
   "published": true,
   "disposition": "undecided",
   "taken_on": false,
   "needs_attention": true,
   "not_published": false,
   "stale": {
    "stale": false,
    "fix": null,
    "why": "",
    "source_words": ""
   },
   "could_not_read": [],
   "surveyed_at": null,
   "surveyed_by": null,
   "imported_at": null,
   "import_unread": false,
   "source_modified_at": null
  },
  "row": {
   "kind": "filesystem",
   "slug": "trial_counts",
   "name": "Trial counts",
   "disposition": "undecided",
   "disposition_state": "set",
   "surveyed_at": null,
   "imported_at": null,
   "import_unread": false,
   "source_modified_at": null,
   "owner": null,
   "owner_words": "no owner recorded",
   "last_looked_at": null,
   "described": false,
   "workbench": {
    "type": "filesystem",
    "resource": "trial_counts"
   }
  }
 }
};
