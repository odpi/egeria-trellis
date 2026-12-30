# Changelog

All notable changes to this repository (Resource Explorer, Egeria Advisor and the shared `trellis-*` packages)
are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Releases are named after the
Egeria release they ship with. Pull requests are `#N` in this repository.

## [6.4] - not yet released

Released with Egeria 6.4 and pyegeria 6.3.20. All of Trellis is a Tech Preview. See
[RELEASE_NOTES.md](RELEASE_NOTES.md) for the narrative, the known issues and the upgrade notes.

### Added

#### Resource Explorer: Home and finding what to do next
- **Home**, the page Resource Explorer opens on. Each resource has one line saying why it needs you and one button that
  does it; everything else is behind "more". When nothing needs you, it says so and
  shows your resources. Search, filter, order and section the list, as rows or cards (#1193, #1196,
  #1199, #1203, #1247, #1299, #1312).
- **"Needs you" is grouped by what to do** (review, survey again, match data classes, publish and so on). "Survey again"
  and "Match data classes" can be run for a whole group, after a window that shows what each will take (#1313).
- **Back and Forward** work between Home and a resource (#1200). A line on Home opens the exact tab and section it is
  about (#1239).
- **Check for changes**: a quick check of whether a resource has changed since its last survey, without surveying it.
  From Home, for a whole work list, on a schedule, by subscription, or from the command line (#1269, #1270, #1272).
- **Pages show new results by themselves** when a run ends, wherever it was started (#1311).
- **Decision trace**: each choice a person makes is recorded with the change it made, and a disposition can carry a
  reason. `resource-explorer decisions backfill` derives older ones; try it with `--dry-run` first (#1257, #1259, #1268, #1273).
- **Chat on a work list answers about the list** (#1222, #1223).
- **Chat proposes, you confirm.** Chat can propose a journal entry or a request for action. You see exactly what would be
  saved, and it is saved when you press Add (#1389). The chat rail says when a proposal is waiting (#1390).
- **After Ask, the chat rail scrolls to the entry box** (#1390).
- **Opening an investigation makes it the current one**, and the top bar says when its Egeria Project is not created
  yet. "Add to investigation journal" follows the investigation you choose (#1390).

#### Resource Explorer: file systems
- **One survey for each stage** (Scouting, Discovery, Assessment and Analysis), with its cost before it starts. Any step
  can also be run on its own (#1121, #1188, #1251, #1265, #1301).
- **"Survey & Results"**, one tab in each stage with every step, its last result, its cost and its Run button (#1315).
- **Layout results for folders Egeria can't survey**: Resource Explorer's own check goes to Egeria with the page's
  Publish, as a summary or with the paths of the problems (#1365).
- **S3 folders are made in Egeria as Amazon S3 Folder**, with the names that lineage uses, and an entry that is already
  there is used (#1366).
- **Attaching a folder and its quick overview** is one run in the background (#1352).
- **A layout with a rule that can't be checked** can't be chosen, and a score says which rules weren't checked (#1388).
- **Layout profiles**: choose which profiles describe a file system and check it against them; get suggestions from the
  names found; add your own from one folder (`LAYOUT_PROFILES_DIR`); see what changed between two checks, and which units,
  such as campaigns, were recognised (#1157, #1159, #1213, #1217, #1218, #1280, #1286, #1320).
- **Publish a layout to Egeria** and attach it to the root folder, so that Egeria's own folder survey checks it too. On
  Egeria 6.4 it is published as a folder layout specification. **Compare with Egeria** shows what Egeria found, next to
  Resource Explorer's own check of the profile, and nested folders can be linked in Egeria (#1224, #1226, #1228, #1287,
  #1288, #1294, #1298, #1306).
- **Folders as resources of their own**: Discovery suggests them, and one press makes a folder a file system of its own
  (#1249, #1254, #1305).
- **"Go beyond the limits"**: one pass past the hashing limits, for one run, up to a ceiling the administrator sets (#1266).
- **"Request action"** on a finding such as world-writable files or duplicates files the request in Egeria. It never sends
  file names (#1124, #1127).
- **Describe how a file system is reached** (local, copy, mount, object store or remote worker), and give file systems and
  databases a description (#1140, #1142, #1250).
- **S3 file systems**: type a missing or expired key again without registering the file system again (#1291).
- **File activity and content hashes** are published using Egeria's own annotation types (#1165).

#### Resource Explorer: open data
- **Open datasets are resources**, with their own pages, and can be members of an investigation (#1127).
- **Three checks**: is the licence usable for our purpose, is it kept to its stated update cadence, and **what does it
  really cover?** The last one sets the period and places found in the data beside what the publisher states, with each
  place's own period (#1130, #1321, #1326).
- **Run a check from its question**, with its price shown first (#1322).
- **Add a missing license type when publishing**: if Egeria has none for a dataset's license, Resource Explorer asks whether to
  add it, with the address of the license's text, and shows any similar one Egeria already has (#1362).
- **Import into a work list that already exists**, so that datasets from several portals can be on one list (#1334).
- **Update cadence and coverage are read from more portals' own fields**, and a field that was not read is shown (#1333,
  #1336).

#### Resource Explorer: repositories and databases
- **A repository that points to another one says so**, with a link and one press to add it (#1316).
- **A survey records which branch or tag it read**, and lists the repository's branches (#1129).
- **Data-class matches on database columns** can be confirmed or rejected, and the confirmed ones sent to Egeria (#1145).
- **Glossary terms are suggested for columns** of databases and files. The ones you confirm are linked in Egeria with the
  next Publish. The column of a file is linked once Egeria lists it, and so is a confirmed data class (#1368, #1369).
- **Logins saved under a name** for a database: use one for a run, keep it to yourself or share it without showing the
  password. Results say which login they were made with (#1377, #1379, #1381).
- **When a database refuses a login**, the page says so and offers another one (#1338).
- **Engine and Version**, a Scouting analysis for databases. Publish records the version on the server's entry (#1367).
- **"Survey & Results" for databases and repositories**, in place of two tabs (#1373, #1376), and a **Database Discovery**
  survey that works from stored results. It is not published to Egeria yet (#1373).
- **Egeria's survey of a server names the databases it has no result for** (#1337).
- **`go_code` containment trees**: the code adapter reads Go. This needs Resource Explorer's `[ast]` extra; without it,
  `go_code` reports `unavailable` once (odpi/egeria-trellis#144).

#### Running it
- **OpenLineage events through Resource Explorer's own Egeria connection**: `RE_OPENLINEAGE_TRANSPORT=egeria` (#1296, #1297).
- **`resource-explorer schema apply`** and `RE_SCHEMA_MODE=external`, for installs where the running service may not change
  the database schema (#1126, #1128).
- **Both images run under an arbitrary user id** in group 0, as OpenShift requires (#1126, #1128).
- **`EGERIA_MOUNT_MAP_ONLY`** uses only the folder mappings you configure (#1166).
- **`configdata/explorer.yaml` is read when Resource Explorer runs.** The environment and `.env` still win (#1207).

#### Analytic Library and shared packages
- **egeria-trellis-analytics 0.9**: steps can read what Resource Explorer stored about an open dataset (#1323).
- **`od_usable`**, an example step: could we really use this open data? It judges each dataset in a list against a need you
  set (#1325). A step over a list prices each member by its own kind (#1324).
- **`trellis-layout`**, over pyegeria's layout recogniser (#1144, #1215), and **`trellis-llm`**, one way to reach a language
  model provider (#1129).
- **Admin > Observe > Analytic steps** lists the steps that installed packages add, and names any that could not be loaded,
  with the reason.

#### Documentation
- Configuration and user guides for Egeria Advisor (#1176); Resource Explorer's admin guide is now its configuration guide,
  with every setting (#1172, #1174).
- The README lists all three apps and twelve libraries, and Resource Explorer's user guide and the reference documents are
  corrected for 6.4.

### Changed

- **Egeria 6.4 is required.**
- **Resource Explorer's access checks follow Egeria 6.4's access rules**, for every kind of resource, and for work lists,
  investigations, feedback, tags and requests for action (#1404).
- **Publish records the owner's login with the owner**, on repositories, databases and their servers, schemas, survey
  reports and architecture elements. An owner that isn't a login, such as a team, gets the login of the person who
  publishes. If no login is known, no owner is written, and Publish says so. An owner that Resource Explorer wrote before
  gets its login when the resource is published again (#1404).
- **Publish no longer says "failed" when only the integration daemon's status could not be read.** Everything had been
  written, but the last step stopped there. It now reads back what was written and says that the daemon's status could not
  be read (#1404).
- **Leaving out a schema works with Egeria 6.4.** Egeria 6.4 refuses to archive an element that still has parts. Resource
  Explorer archives the tables first, then the schema. Egeria archives the schema's type with it, so Resource Explorer reads
  the type back and sends a request only if it is still live. It says "archived" only when Egeria shows both. Parts that are
  archived already are not sent again (#1404).
- **Results go to Egeria unless someone keeps them in Resource Explorer.** Before, a result went only if someone chose it.
  Dates found in the data, and results of installed analysis packages, still start as kept (#1364).
- **Saving a login under a name needs an encryption key to be set** (#1385, #1386).
- **What someone withdrew in Egeria is left alone** by Publish: data class links, quality rules and glossary term links
  (#1383, #1386).
- **A database's owner is published only when it is signed** on the Context tab (#1335).
- **Surveys made with different logins are not compared** (#1377).
- **A failed sign-in says whether Egeria could be reached**, in Resource Explorer, Egeria Advisor and Studio.
- **Confirm and Reject on a short list of data-class matches** are always in view. A longer list says how to reach them, and
  the bar for several rows offers only what would change something.
- **A confirmed data class in a schema that isn't chosen for Egeria** says to choose the schema first, not that it goes with
  the next Publish.
- **Resource Explorer says at the start** when no encryption key is set, or when saved logins still have to be moved to it.
- **Publish on a database or file system also sends what is saved on its page**: tags and group, documentation sources, and
  your own rating and notes. The page lists them before the press, and says afterwards what went and what didn't.
- **`POST /api/databases/{slug}/publish` is retired** and answers 410. Use `POST /api/catalogue-scope/{slug}/commit`, which
  publishes with the database's stored login.
- **pyegeria 6.3.20 or later is required** (#1147, #1150, #1161, #1185, #1215, #1280, #1288, #1295, #1298).
- **Roles in Resource Explorer come from Egeria.** Members of the security groups `ResourceExplorerAdmins` and
  `ResourceExplorerCurators` are admins and curators; everyone else is a user (#1271, #1274).
- **A GitHub repository is published as a source control library** on a GitHub platform, no longer as a plain asset, and is
  named `owner/repo` (#1122, #1126).
- **Fewer data-class matches, on purpose.** A match on a column's name alone, or on a value such as any date or run of
  digits, no longer counts (#1128, #1129).
- **Curate**: each tab opens on a summary line, and one **Publish** runs everything a repository needs, in order, on the
  server. Presses you rarely need fold away (#1231, #1232, #1233, #1234, #1235, #1237, #1240, #1304).
- **A press that runs several steps keeps going if you leave the page**, and a missing earlier step is run first
  (#1164, #1229, #1242, #1264).
- **The default walk opens no file**; steps that read content say so and show their cost (#1178). A stage survey uses a
  recent walk instead of repeating it (#1262).
- **Results say what is missing**: "not measured", "not run", "could not be read" and "none found" are told apart on every
  page and in Egeria Advisor (#1123, #1302, #1307, #1308, #1309, #1310, #1314).
- **Surveys keep one history for each measure** in Egeria, updated by later surveys (#1201, #1202, #1206).
- **Plain wording throughout**, one name for each kind of resource, and questions in a reader's words (#1153, #1208,
  #1241, #1244, #1314).
- **When no sign-in key is set, the app makes one and keeps it** (Resource Explorer and Egeria Advisor), in a file only its
  own user can read. `TRELLIS_KEY_DIR` says where. Resource Explorer's agent service uses the same key as its web pages.
- **Commands that run a survey definition need you to sign in** (`resource-explorer login`) (#1129).
- **Resource Explorer does not run a survey in which several links with guards lead into one step.** It says so before the
  first step, naming the step and its guards, and offers Egeria's own run where there is one. One link into a step, with
  any guard, runs as before.
- **The inventory export format is now version 2** and includes open datasets. Version 1 backups can still be verified (#1129).
- **A database and a file system each have one Publish.** It also sends the measures you chose and the data-class matches
  you confirmed, which had their own buttons. Publishing a database again doesn't repeat Egeria's survey when the schemas
  are the same and the last one finished, unless you ask.
- **The `RE_FS_DATA_CLASS_PUBLISH` setting is gone** (#1123, #1177).
- **Old service-account setting names are still read in 6.4**, with a warning; they will stop in a later release (#1319).
- **Arize Phoenix is no longer installed with Trellis.** The `phoenix` extra of Resource Explorer and Egeria Advisor is
  gone. If you used it, run Phoenix as its own program: `uvx --from arize-phoenix==23.2.0 phoenix serve`. It keeps the
  traces you have, in `~/.phoenix`, and upgrades them when it first starts. Copy that folder first if you might want to go
  back to the older version. Both apps send traces as before, and still work when Phoenix is not running (#1318).

### Fixed
- **The guides give the right ports, addresses and file paths**, for Egeria Advisor, Resource Explorer and Studio.
- **Repository results no longer show a 0 for something that was not counted**: "total files" and "gap count" are left out
  until their step has run. A missing security policy no longer has a tick. A result stored when the repository was indexed
  is no longer listed as "not yet run" (#1399).
- **Discovery says how many files a folder holds, and that a layout is a layout.** Sub-folders too small to compare are
  named, with the limit (#1399).
- **Open data**: the question whether a dataset is already cataloged in Egeria is answered from its last publish. The
  address of the CC0 license is offered when a source writes it as "cc-zero" or "cc0" (#1399).
- **Publish keeps the owner already recorded in Egeria**, and says so. It writes an owner only where there is none. If the
  owner can't be read, none is written, and Publish says that too. For a database, an owner entered on the Context tab
  replaces one that Publish itself wrote earlier. To change any other recorded owner, change it in Egeria (#1402).
  A repository's Publish page now says it too, beside the report's result.

- **A survey's profile step runs as the person who started the survey**, or as the scheduled job that did. It waits for the
  files Egeria profiles, so the steps after it have columns to work with. If the files
  can't be read, the step says why and ends in error, and the earlier profile is kept: an empty profile no longer replaces
  a good one. The same goes for a database's column profiles and for open data whose files can't be downloaded.
- **A folder survey where Egeria's own Folder Survey leads** no longer ends in error. The listing step says that Egeria
  does it.
- **A database's Publish says "sign in again"** when Egeria has restarted since you signed in, as a folder's does.
- **Compare with Egeria** names each missing file or folder, and says what is wrong in words rather than Egeria's codes.
- **Surveys in an Egeria that kept its data through an upgrade can be updated**: `resource-explorer repair update-surveys`
  sends only what is missing. Until then, a survey and its run say which steps Egeria's copy doesn't have; before, the page
  listed nine steps and the run said "8 steps: all ran".
- **Survey & Results**: a database's result has its own Run button. The lists under the results are two folds, each
  saying what it is for. Running one analysis on its own, or a Publish, no longer makes the others read "not in the
  last survey". The survey's button says how many steps it runs, and results that another survey runs are listed under
  its name. Glossary term suggestions and data class matches say how many wait for review, with a link to Structure.
- **A server survey that couldn't open every database** says so. Databases that Egeria could not survey are under "Databases
  with no result in this survey" with Egeria's reason, and the page says when a database was surveyed only in part. Those
  not registered in Resource Explorer are counted (#1398).
- **Curate**: Structure says that choices are saved, and links to Publish. An archived schema that is included again asks for
  its Re-include beside Publish.
- **Curate, Contents** (databases): Publish stays in view at the top, with a line that says when Egeria is still being
  checked, when it is ready, or why it is off. An archived schema that you chose again is named there, with its Re-include.
- **A page that could use up every database connection**, so that Resource Explorer had to be restarted (#1371).
- **A database catalogued before it had a login**: saving its login, or publishing it again, now lets Egeria use it (#1382).
- **Two databases with the same name on different servers** are no longer taken for one another when publishing (#1354).
- **Publish always shows its answer**: it runs in the background, and a second person's press is never answered with
  someone else's run (#1351, #1353, #1356).
- **"Nothing has changed since the last survey"** is said only after comparing two surveys (#1380).
- **Content hashes** can run beside a folder survey that Egeria leads (#1378).
- **The stage bar stays inside the window** (#1370).
- **Network mounts**: owners, permissions and access times that a network mount can make up read "not measured", on every
  page and in what is published (#1267, #1282).
- **Secrets file**: values are kept exactly as typed, and a file that can't be read is never written over (#1289, #1290).
- **Two narrative runs at once** no longer crash Resource Explorer on Apple GPUs (#1139).
- **Large file systems**: Curate and the survey pages read far less for each request (#1135, #1136, #1138).
- **Egeria 6.4**: requests send only properties Egeria declares, and GUIDs that start with a type name are accepted
  (#1147, #1148, #1167, #1168, #1169).
- **Delta tables** count the parts their commit log holds, not every Parquet file (#1171).
- **Spreadsheets, and CSV files Egeria profiled**, are sampled when matching data classes (#1128).
- **A publish waiting for its owner**, or a database survey started from the command line, no longer looks like a run that
  never ends (#1248, #1253).
- **A cancelled run says it was cancelled**, not that it failed (#1123).
- **Prefect**: a false "no worker" warning clears within a minute (#1279), and `prefect_down` stops only its own processes
  (#1129, #1131).
- **Egeria Advisor** now reads `PHOENIX_ENABLE` and `PHOENIX_COLLECTOR_ENDPOINT`, which were documented but had no effect
  (#1318). It works with sentence-transformers 5, warns when its collections are empty (#1129), and says which sources an
  answer about code or commands read (#1121).
- **Install guides**: commands that exist, and the steps a new user needs, including setting the database password before
  it is used (#1319).
- **Open data, comparing datasets with a need**: places are compared as whole names, with common country names and codes
  understood, so "UK" matches "United Kingdom" and "US" no longer matches "Belarus". A dataset that covers only some of
  the period or places reads "in part" and is not dropped. The period and places of DCAT and `data.json` records are read;
  one that can't be read says "not read", not "not stated". A dataset imported earlier may ask to be scouted again.
- **Open data, "Already in the catalog?"** looks for the names Resource Explorer and Egeria's DCAT import give a dataset.
  Before, it looked for a name that neither uses. If Egeria can't be asked, it says "could not check".
- **One analytic step package that doesn't load no longer stops the others.** It is left out and its steps read "not
  available" with the reason; before, none of the installed packages' steps were loaded.
- **Run on "Detail every file" lists the files again.** Before, it used a list up to 24 hours old, as the whole survey does,
  so a change in the folder didn't show. "Content hashes" does the same. The step says what its Run does and how long it takes.

### Security

- **Private work stays private.** Someone who isn't signed in sees nothing private. Investigations, work lists, data
  requests, activity and runs in someone else's private investigation are hidden (#1130, #1261, #1281, #1283).
- **Changing, removing, scheduling, cancelling or starting work** on a resource or an investigation checks who is asking,
  by every route (#1121, #1246, #1256, #1260, #1275, #1278, #1284).
- **Signing in from the Portal** is refused when Egeria refuses the person (#1276).
- **Surveys Egeria starts leave private resources alone** (#1277), and private findings are held where Egeria would make
  them visible to others (#1179).
- **Database server logins are saved the same way as database logins** (#1391).
- **A command moves saved logins to a new encryption key**: `resource-explorer repair move-saved-logins`; try it with
  `--dry-run` first (#1391).
- **The inventory script leaves database logins out** and lists the entries that need theirs entered again (#1391).
- **S3 logins** are used only with the endpoint they belong to (#1285).
- **Example scripts and background work no longer fall back to a demo user** (#1175).
- **Dependency updates** for published advisories: sqlparse 0.6.1 (#1374), jupyter-server, accelerate, filelock, werkzeug, urllib3, pyjwt, mlflow,
  litellm, pillow and others (#1182, #1187, #1189, #1317).

## [6.3 Tech Preview] - 2026-11-19

First recorded release, a Tech Preview released with Egeria 6.3. It covers everything merged since the October 2026 Egeria newsletter, which introduced
Resource Explorer and Egeria Advisor as early previews. See [RELEASE_NOTES.md](RELEASE_NOTES.md) for the narrative.

### Added

#### Resource Explorer
- **Publish to Egeria**, with zones, and a check that the results arrived: Resource Explorer places what it created in
  zones, but not the elements it only refers to; private members are published only as their owner; a Publish button
  explains any failure in plain language (#644; see the PRs for follow-ups).
- **Surveys run by Egeria's engine host**: one card per Survey Definition with a run line, history and Cancel
  (#729, #735); engine-host steps and two staleness measures (#658, #663, #699); an OpenLineage run event per step (#646).
- **Database analysis**: per-table heap and index sizes (#582); survey flags, materialized views and activity (#627);
  value profiles and quality checks with sampling settings at every scope, column-profile verdicts kept locally and
  sent by Publish, and a scheduled quality survey across a work list (#759, #767, #772, #880, #893, #894).
- **Set steps**: a `schema_comparison` step (#952) and a set-steps section on work-list pages (#944).
- **Declared extensibility**: a step's declaration, the Curate publish table and the new questions a step adds
  (#885, #886, #916, #919).
- **Files**: Egeria's CSV survey read, Parquet profile and Delta Lake layout signal, narrative passages searched by chat
  (#868, #912, #977).
- **Open data**: publish a single dataset and check it arrived (#946); a repository known only by its DOI shows what is known about it (#982).
- **Locator screen** and chat citations on screen (#913); catalog resource type, and Egeria Overview questions as rows (#1002).
- **Chat**: the first index of a repository is asked about first, with per-repository consent (#777); Ollama native
  endpoint (#779); Phoenix tracing (#745); markdown rendering in the chat rail and journal preview (#855, #861).
- **Compile**: an as-of date on every evidence section (#1021, #1024).
- **Next UI**: cards and tiles with At a glance and Survey & analyses (#776, #778, #782); a Look control with Dark, Light
  and Paper (#765); every data table resizes (#942); a generic graph renderer, deployment topology first (#831).
- **Tutorial** parts 1 to 6 (#969, #970, #972, #975, #983, #990).
- **Feedback with a closed loop** using `trellis-feedback`: ratings carry a cause and evidence, admin triage, a
  diagnosis can be routed to a gap (#1012, #1013, #1017, #1018, #1019, #1031, #1032, #1034).
- **Re-index**: rebuild, swap and roll back the document index (#1037, #1038, #1039, #1040, #1041).
- **Survey steps on Prefect workers**: the Resource Explorer image has a `prefect-worker` role, and each step goes to a
  worker running the same commit. The status banner reports workers from Prefect's own status, and says separately
  when the Prefect server can't be reached or the pool is missing (#1091). The configured pool (`PREFECT_WORK_POOL`)
  decides where a step goes, and Resource Explorer names any of its workers that are running on a different pool (#1092).
- **File-system survey bundle** (#1114): file-system questions answer from the runs that answer them (C1); the
  survey card tells the truth and updates without a reload (C2, TR-70); Publish says what it does and re-publishes
  without duplicates, and Curate reviews the proposals (C3). The data-class send to Egeria is built but off, behind
  `RE_FS_DATA_CLASS_PUBLISH`.
- **Per-step Prefect dispatch** (#1110): `PREFECT_DISPATCH_STEPS` takes step keys, `heavy` or `all` (default: none);
  each step's placement (worker, in-process, or fallback with its reason) is recorded and shown in `/prefect/status`.
- **Recovery after an Egeria reset**: a new Alignment step, *re-attach by name*, reconnects Resource Explorer's records
  to Egeria using the qualified names it stored, with a dry run first. Alignment Apply now writes an activity entry for
  each step it applies (#1087). The recovery is one ordered procedure in the operations guide (#1088).

#### Egeria Advisor
- **Dashboards in Egeria**: lists and shows Egeria-held sheets as the signed-in user (#1042), then reads and authors
  them at parity with the Portal (#1067, #1068); Used by shows display names (#1070);
  large tables scroll inside their tile and a shortened table says what it left out (#1084); a folder that is empty
  or can't be read says why (#1086).
- **Report specs in Egeria**: syncs report specs held in Egeria, retiring the Phase-1 loader (#1033); publishes and
  withdraws specs, restricted per user, with Used by (#1060).
- **Perspectives from Egeria**, with an explanation when there are none (#1059).
- **A single admin check** from `trellis-auth` that denies access when in doubt (#1050); the Admin link is shown only to administrators (#1052).
- **Feedback** through the shared `trellis-feedback` library (#1069).
- **Confirmation before Egeria Advisor changes anything**: a Dr.Egeria action from chat is validated first and then
  needs your confirmation, and so does running a plan. Commands that aren't safe to repeat ask you to acknowledge a
  re-run (#1091).
- **Dashboard table tiles** are drawn by the Portal's own table renderer, with resizable columns (#1089).
- **Report-spec authoring on pyegeria's authoring API** (#1104, #1105, #1106), on by default (`EA_SPEC_AUTHORING_V2`,
  `EA_SPEC_ELICITOR_FIXES`). Chat and Execute Spec give the same answer, read with the signed-in user's own client:
  - **Ordinal ranking** (TR-6): a property with an ordered scale, such as importance, is ranked by its scale. A capped
    preview is re-read (up to `RANK_READ_ROWS`, 500) before ranking, and "ranked all N" appears only on a confirmed end.
  - **A sort from the question's words** (C03, #1105): "highest / lowest <attribute>" or "most / least <adjective>"
    sorts on a real attribute of the type; a "narrower than your question" banner is shown only for real gaps.
  - **Content-status questions in one search** (TR-7 phase 2): every status asked for, in one type-scoped search;
    one-value properties name the values not searched; an invalid status is refused first.
  - Counts say "at least N", and no list is called ranked or complete, unless Egeria confirmed the end.
- **Drafts have owners** (#1106): another user's draft can't be edited, generated or executed (`NOT_YOUR_DRAFT`), and
  chat drafts land in the user's own folder.
- **`/health` shows the report-spec authoring switches** (`spec_authoring`), as booleans (#1106).

#### Studio
- **Studio, an emerging preview**: the new component where the authoring of report specs, dashboards, Dr.Egeria
  plans, surveys and more will be brought together and extended. Today it authors report specs, reports and
  dashboard sheets on pyegeria's authoring API; AI help comes from Egeria Advisor, shown as a panel. Started with
  `packages/studio/scripts/start-studio.sh`, with its own CI workflow (#1095).
- **Short-lived sessions with a rotating refresh** (TR-10, #1113): `STUDIO_JWT_TTL_MINUTES` (default 15) and
  `STUDIO_SESSION_MAX_HOURS` (default 8); each refresh re-checks the Egeria sign-in, a replayed refresh token revokes
  the session, and sign-out ends refresh.
- **`make up` (`trellis-up`)** starts Resource Explorer, Egeria Advisor and Studio, checks ports first, names an app
  that fails with its first error line and log, and writes the shared JWT secret to all three `.env` files (TR-47/48,
  #1111).

#### Shared packages
- **`trellis-feedback`** 0.1 to 0.3: a shared feedback store with append-only triage (#1012 onwards).
- **`trellis-ui`**, a shared UI package; Egeria Advisor gets the three looks (#1062).
- **`trellis-accel`**, choosing a compute device at run time; work in progress (#1073; design note #1072).
- **The Analytic Library moved out** as `egeria-trellis-analytics` 0.2.0 on PyPI (#996).

### Changed
- **Report-spec authoring is on by default**: `EA_SPEC_AUTHORING_V2=0` turns it all off, `EA_SPEC_ELICITOR_FIXES=0`
  only the elicitor fixes; `EA_SPEC_STATUS_MERGE` stays off unless set (#1106).
- **Service-account settings renamed**: `RE_DAEMON_USER_ID` / `RE_DAEMON_USER_PASSWORD` (TR-37, #1108) and
  `EA_DAEMON_USER_ID` / `EA_DAEMON_USER_PASSWORD` (TR-34, #1109); the old names are deprecated aliases that warn.
- **A whole-definition Prefect run is one run** with one `surveyed_at`, and fetches a repository once (F-AB-1/2,
  #1110). A step declared `executes_at: prefect` now goes to a worker in a whole-definition run (#1110).
- **RE's default Prefect work pool is `resource-explorer-pool`** (TR-45, #1111).
- **Install docs** match the code: the public `odpi/egeria-trellis` clone, the real Egeria variable names, each app's
  own service account, building EA's knowledge base first, and Studio as the third app (#1111).
- The plaintext database-credential fallback is retired; credentials come only from the secrets store (#823).
- Reports say "published" rather than the old not-yet-published wording (#618, #619).
- A held rebuild is "held", not done, and admins can cancel it (#1053, #1054).
- A private context keeps its question in Admin until it is explicitly re-routed (#1031).
- Private resources never offer an Egeria-dispatched survey (#991).
- The Paper look is kept for one release alongside the Portal's Dark and Light (#763).
- A zone with no access control is private, matching Egeria (#1043).
- Egeria Advisor feedback: a changed vote supersedes the earlier one for that answer, and the recorded intent is the
  one the question was routed to rather than the selector (#1078).
- Egeria Advisor drops its unread `EMBEDDING_DEVICE` setting (#1080).
- Clearing stale contexts and investigations keeps the stored qualified names and clears only the Egeria GUID, so they
  can be re-attached (#1087). The cleanup after an Egeria reset keeps the pointers that still resolve (#1097).

### Fixed
- **File-system surveys** (#1114): a NUL byte no longer aborts the narrative read; binary files are skipped and named,
  and a failed store keeps the previous index (TR-69). The `e164_phone` pattern no longer matches dates, IPs, decimals,
  IDs or epochs (TR-75).
- **A dispatched step can't hang** (TR-62a, #1115): per-request GitHub timeouts, a bound on the repository download, a
  rate-limit wait past 60 s fails the step and names the reset time, and a 30 s heartbeat shows in the timeout line.
- **A cancelled step writes nothing** (TR-62b, #1115): Resource Explorer asks Prefect to cancel, the flow checks its
  state before every write, and readers refuse a result from a cancelled run.
- **A cancel Prefect accepts is never reported as failed** (TR-62c, #1116), including a run cancelled before it started.
- **The Prefect worker script advertises its commit** again; a `pipefail` check always failed before (#1108).
- **`.env.example` comments moved off the value lines**, so an empty setting isn't read as its comment (TR-46, #1111).
- **`resource-explorer add`** exits 1 with "Nothing was added." when it adds nothing (TR-46, #1111).
- **Egeria Advisor** says plainly when its knowledge base isn't built (TR-49); the indexer refuses a disabled or
  unknown collection and fails when every file fails (TR-50/51); DocAgent and ExamplesAgent report the sources they
  retrieved (TR-51c) (#1111).
- **The status banner has a close box**; a changed condition shows it again (#1108).
- **`trellis-context`**: `pack()` admits required sections before optional ones (odpi/egeria-trellis#121, thanks to @NopeCharon).
- **`trellis-querycache`**: an unavailable Redis is read as a cache miss (odpi/egeria-trellis#122, thanks to @NopeCharon).
- **Survey runs** (#1100):
  - only one run of a survey definition can be queued or running on a resource at a time. Another request is refused
    with 409, naming the run already in progress and how to cancel it, and nothing is queued (TR-1);
  - cancelling a queued run also closes its activity entry, which used to stay "running" (TR-2);
  - if a run can't be queued, its activity entry is closed as an error (TR-1).
- **Survey steps on Prefect** (#1093, #1094): once a Prefect flow run may exist for a step, that step is not also run
  locally, and its result is read from Resource Explorer's registry. A step output that can't be stored exactly fails
  the run, so nothing is published from a damaged result.
- **Egeria Advisor's Dashboards tab keeps you signed in**, and report parameter names are converted to snake case before a report runs (#1091).
- **Egeria sign-in errors are recognised by error class and HTTP code**, not by message text, so a refused sign-in
  (sign in again) is no longer confused with Egeria refusing a signed-in user (TR-22, #1100).
- **Identity and access**: ambient identity, caller-identity rounds, private investigation attach, no forged person
  actions from the CLI, constant-time token compare, non-JWT tokens refused at login, a dead token answered the same
  way everywhere (#579, #587, #640, #665, #685, #827, #997).
- A short password never corrupts the publish word (#621).
- **Clearer results**: a database that hasn't been surveyed shows as "not established"; a value that couldn't be
  determined is never shown as 0; a partial failure on a reused report counts as a failure; a shortened list says so
  (#616, #625, #783, #769).
- **Publish**: ExternalReference and LineageMapping links are made once and not repeated when you publish again;
  checking collection membership reads every page (#678, #682, #631).
- **Work lists**: a refused add is not "maybe attached"; Publish never hands the drain a blank lookup (#632, #633).
- Heal verifies Egeria, not its own ledger (#1003); foundations no longer creates the content pack's Perspectives (#1007).
- **Chat**: engine-less sessions, views excluded from table counts, a scoped question that names another resource
  asks which one (#744, #746, #643).
- PostgreSQL temporary schemas are excluded from the schema count (#973).
- Static files are served no-cache (#998).
- Open-data connection errors say what to do (#1009).
- Rebuild refuses only a PDF regression (#1058); Docling runs on CPU instead of Apple MPS (#1055).
- **Egeria Advisor**: feedback no longer blocks the event loop (#1044); Dr.Egeria runs as the signed-in user (#1045);
  calls with neither token nor password are refused (#1046); strict mermaid rendering (#1047); throwaway test schema
  (#1051); the runtime image includes `trellis-feedback` (#1074); an Egeria 5xx or a dropped connection at Portal
  sign-in is "unreachable", not "rejected" (#1077); a saved-query count tile shows no member table under the
  number (#1081).

### Security
- **Egeria Advisor answers as the signed-in user** (TR-33, #1106, #1107): chat and Execute Spec build a per-request
  client from the user's own token, never the service account; with no token, the reply asks you to sign in.
- **No built-in Egeria Advisor account** (TR-34, #1109): the default account is removed, and the service paths refuse
  in words without one. A user's request never reaches an MCP child, which can only run as the service account.
- **Studio refresh tokens rotate**; a replayed one revokes the session (TR-10, #1113).
- **The `trellis-auth` token check never signs in with a configured password.** It checks the token as the token's
  own user, so a token Egeria has refused can no longer pass by signing in again as the service account (TR-24,
  #1100).
- **The docs probe and CVE scan check TLS certificates with certifi** (through httpx), so they no longer trust the
  emSign ECC Root CA - G3 that some system certificate stores still hold (TR-15, #1100).
- **No built-in database password** (TR-12, TR-25, #1096): Resource Explorer and Egeria Advisor no longer fall back
  to the well-known password. Without `PGVECTOR_PASSWORD` they refuse to start and name the missing setting, never
  its value. The Resource Explorer image has no database URLs or password built in.
- See *Fixed › Identity and access* and *Changed* (credential fallback retired, zone rule).
- The certifi floor excludes the distrusted emSign ECC G3 root (#989).

### Dependencies
- pyegeria floor raised from 6.1.15 to 6.2.1, then step by step to 6.3.0 (#593, #651, #728, #806, #819, #834, #853,
  #951, #959, #974, #987, #1005, #1028, #1036, #1061, #1071, #1076, #1082, #1083, #1090, #1091, #1095, #1099, #1101).
- About 20 Dependabot bumps from the odpi side (notebook, jupyterlab, mlflow, aiohttp, authlib, pypdf and others),
  via the sync (#112), and patch updates from the 2026-11-16 Dependabot review (#1098).

### CI and tests
- The ea_rebase A/B run evidence is out of the repository and git-ignored (TR-56, #1112).
- A new `scripts.yml` workflow runs `scripts/tests` and fails on 0 collected (#1111).
- Resource Explorer tests on main and PRs only; job timeout raised to 60, then 90 minutes; stale image runs cancelled;
  PR images built only when their inputs change; ea-tests cover querycache; builder and runtime image stages copy the same workspace packages
  (#884, #601, #891, #670, #1075, #1063, #1079).
- Tests no longer write tracked files, and fail if a check passes without doing anything; a pyegeria contract test; the spec-sync test double answers an
  empty page the way Egeria does (#595, #1048, #1056, #1085). Database tests fail rather than skip when a database is
  required (#1096); Egeria Advisor tests show its shared report-spec sync can't pick up a user's private draft (#1103).
- Dr.Egeria templates synced (#91, #103, #104, #639, #858, #874, #1004); odpi sync and DCO remediation (#108, #981, #112, odpi/egeria-trellis#125, #126); sync back from odpi (#1117).

### Docs
- **No default database password** (TR-27, #1102): the QUICKSTART, READMEs, Resource Explorer admin
  guide and deployment docs say where `PGVECTOR_PASSWORD` comes from (`compose-configs/shared-infra/.env` with Egeria
  Workspaces, or one you generate for a standalone install), and Egeria Advisor's `.env.example` lists it.
- User and admin guide rounds; design notes reorganised into exchange, implemented and rulings (#683, #688, #695).
- Design notes: files, open data, quality, extensibility, local dashboards, OSI metric exchange, feedback extraction,
  closed loop, re-index, hardware acceleration (#785, #786, #889, #939, #978, #984, #1011, #1016, #1035, #1072).

[6.4]: https://github.com/dwolfson/trellis/compare/v6.3-tech-preview...HEAD
[6.3 Tech Preview]: https://github.com/dwolfson/trellis/compare/b74b07f9...v6.3-tech-preview
