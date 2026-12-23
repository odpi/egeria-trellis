# Survey stages

Each step carries a stage. Each stage has one survey, which runs that stage's steps in order. The stage is a suggested order, not a gate: you can run any step, or any survey, at any stage.

This page is generated from the analysis catalog. Do not edit it by hand.

**Cost words.** *display*: shows a stored result; nothing is read or run; *stored*: reads Resource Explorer's own stored results; opens no file and no object; *metadata*: one look at each name, size and time across the tree (or list calls on an object store); opens no file; *content*: opens file contents, within stated limits; *Egeria*: work or reads on the Egeria platform. A step that does two kinds of work shows both, for example *content + Egeria*.

## Repositories

| Stage | Step | What it reads | Cost | Run time |
|---|---|---|---|---|
| scouting | Language & File Classification | Identify programming languages, file types, and project structure. | not declared | fast |
| scouting | Refresh Coarse Profile | Download the repo's zipball once and refresh file inventory and data-file profiles (optionally also code symbols) — decoupled from pgvector re-ingestion. | not declared | minutes |
| scouting | Repository Health | Stars, forks, contributors, open issues, and activity metrics from GitHub. | not declared | fast |
| discovery | Architecture Doc Lens | Labels recovered components against the project's own architecture document, wherever it lives — in-repo, a sibling repository, or a documentation site. | not declared | fast |
| discovery | Architecture Summary | Collapse architecture-recovery findings to the depth the question asked for. | not declared | fast |
| discovery | Dependency Support | Which curated technologies the dependency list indicates (psycopg2 -> PostgreSQL, kafka-python -> Apache Kafka) and whether Egeria already holds a technology type for each. | not declared | fast |
| discovery | Deployment Evidence | Per declared distribution (repo_manifest_parse's output): which deployment evidence exists — a console entry point, a __main__.py, an unambiguous Dockerfile/compose/Helm chart, a web-framework dependency — and the verdict it supports: application (evidence found), library (importable, none found), or unknown (no manifest read yet). | not declared | fast |
| discovery | Egeria Interfaces Consumed | Which Egeria view services this repository consumes — one per pyegeria client class its code symbols reference (signature/return-type/base-class text match against configdata/egeria_view_services.yaml; imports are not captured anywhere in this codebase, so this is a LOWER BOUND, not a count), plus Dr.Egeria doc-path evidence and a best-effort command-family guess from filenames (real family names live in markdown headings, which are not stored — marked could_not_check). | not declared | fast |
| discovery | Interfaces & Published API | What can be talked to, and whether the contract is written down — from the file inventory, declared dependencies, and the distribution/deployment-evidence/code-marker/architecture-interface facts other steps already recorded, no fetch. | not declared | fast |
| discovery | License Classification | Classify the repo's SPDX license id into a risk tier (permissive/weak copyleft/strong copyleft/source-available/unknown). | not declared | fast |
| discovery | Maturity | Project age/lifecycle stage (nascent/emerging/established/mature) from repo creation date — a CHAOSS-informed early-headlights signal, distinct from Repository Health's activity/community/release scoring. | not declared | fast |
| discovery | Repo Classification | What the repo represents (library/application/middleware/tool/tutorial/samples/documentation), where its expected artifacts live, and whether architecture recovery is worth running. | not declared | fast |
| discovery | Repo Conventions | Discovery-tier repo conventions: security policy content, build automation, deployment/Docker evidence, catalog self-description (Backstage-style catalog-info.yaml), documentation breadth. | not declared | fast |
| assessment | CHAOSS Metrics | CHAOSS community-health metrics over recorded commits, each reported on its own terms and never averaged into a score. | not declared | fast |
| assessment | CI Quality | Whether CI workflows actually run tests/lint/build (keyword scan of workflow content), not just whether a CI config file exists. | not declared | fast |
| assessment | CLA / DCO Provenance | Keeps two questions apart that are usually conflated: whether contributor sign-off is STATED (CONTRIBUTING content mentions DCO or a CLA) and whether it is ENFORCED (a bot, workflow or branch protection actually blocks unsigned commits). | not declared | fast |
| assessment | Committed Secrets | Scans HEAD content for committed-credential patterns using a VENDORED gitleaks ruleset (222 rules, MIT-licensed, source commit and pull date recorded). | not declared | minutes |
| assessment | Community Support | Is this supported by a community, or merely popular? Reports attention, participation and channels as SEPARATE dimensions and names the weakest, rather than averaging them. | not declared | fast |
| assessment | Dependency Advisories (CVEs) | Queries OSV.dev for advisories against the dependencies the manifest parser already recorded. | not declared | minutes |
| assessment | Documentation Coverage | Which documentation signals are present: the doc collection types actually ingested for this repo (markdown, web docs, API reference, examples, PDFs, release notes) and which hygiene files exist (README, CHANGELOG, CONTRIBUTING, CODE_OF_CONDUCT, AUTHORS, CODEOWNERS), banded into a quality score from the count of signals found. | not declared | fast |
| assessment | FOSS Scorecard | OpenSSF-Scorecard-shaped checks computed from data already collected — maintenance, license, CI tests, releases, contributors, SAST settings. | not declared | fast |
| assessment | OpenSSF Best Practices Badge | The real OpenSSF Best Practices (CII) badge, read from bestpractices.dev rather than estimated. | not declared | fast |
| assessment | Published Support Commitments | Whether the project publishes support or service-level commitments. | not declared | fast |
| assessment | Security Features | GitHub's native security feature toggles (Dependabot, secret scanning, advanced security) — configuration state, not artifact presence. | not declared | fast |
| assessment | Security Hygiene | Presence of three security-hygiene artifacts: a security policy (SECURITY.md), a CI configuration, and a license. | not declared | fast |
| assessment | Security Summary | One security verdict reduced from the other security analyses, with the two things a verdict usually loses: how many of its inputs actually ran, and the age of the oldest result it rests on. | not declared | fast |
| assessment | Telemetry and Phone-Home | Looks for telemetry SDK imports and literal outbound endpoints in source, paired with whether the project DISCLOSES them — an undisclosed call is the finding, not the call itself. | not declared | minutes |
| analysis | API & Symbol Extraction | Summarise the public API surface already extracted for this repo — module tree, public symbol counts, complexity and inheritance depth per language, plus total symbol and relationship counts. | not declared | fast |
| analysis | Architecture Diagram | The Mermaid component diagram rendered from architecture_recovery's findings at survey time (arch_recovery/mermaid.py), plus a caption stating what it does not show. | not declared | fast |
| analysis | Architecture Recovery | Recover candidate architecture components from package manifests, deployment units (Dockerfile/compose), ast-grep code markers, and import/co-change coupling — a component partition proposal with confidence and evidence, not a published blueprint (docs/architecture-recovery-phase1-plan.md). | not declared | fast |
| analysis | Data File Profiling | Profile tabular data files found in the file inventory. | not declared | minutes |
| analysis | Dependency Analysis | Scan package manifests (pyproject.toml, package.json, pom.xml, etc.) for dependencies by ecosystem. | not declared | fast |
| analysis | Ingest Documentation Site | Embed the project's documentation site into pgvector so Chat and Understanding can answer from what the project says about itself, not only from its source tree. | not declared | minutes |
| analysis | Refresh & Re-ingest | Pull the latest commits and re-embed changed content into pgvector (incremental, commit-diff based). | not declared | minutes |
| analysis | Refresh Code Symbols | Extract class/function/method symbols (tree-sitter/AST) for every supported language and refresh the code-symbol index — the self-contained refresh 'API & Symbol Extraction' and any future consumer read from. | not declared | fast |
| analysis | Refresh Dependencies & Conventions | Parse dependency manifests, CI workflow content, and repo-convention signals from a fresh zipball, refreshing dependency, CI-quality, and repo-convention data — the self-contained refresh 'Dependency Analysis', 'CI Quality' and 'Repo Conventions' read from. | not declared | fast |
| analysis | Refresh Plan | What a refresh would actually need to do, per target: which have never run, which are stale against the current head commit, and which are current. | not declared | fast |
| analysis | Sub-resource Survey | Walk the file inventory to recommend which top-level folders and well-known files are worthy of becoming their own Egeria asset, with size/mode/ownership metadata tiered by cost. | not declared | fast |
| curate | Publish to Egeria Catalog | Register the repository in Egeria and publish all survey annotations as a SurveyReport asset. | not declared | minutes |

## Databases

| Stage | Step | What it reads | Cost | Run time |
|---|---|---|---|---|
| scouting | Activity Signals | Database-wide roll-up of pg_stat_user_tables tuple counters and scan counts: is anything reading or writing at all, database-wide, since the last statistics reset. | not declared | fast |
| scouting | Credential Capability | Read-only pg_namespace/information_schema.schemata, pg_class/has_table_privilege, pg_has_role(pg_monitor) and has_table_privilege(INSERT) checks -- never a trial write. | not declared | fast |
| scouting | Engine and Version | The database engine, its version, and the extensions installed in this database, as the server reports them. | not declared | fast |
| scouting | Operational Resilience | MIXED analysis (design §5.5): catalog half — primary/standby, replicas and lag, WAL archiving status, backup-tool/Citus-clustering signals — measured directly; Enrichment half (last backup date, restore-test date, RPO/RTO) is not machine-observable and stays explicitly pending, never silently omitted. | not declared | fast |
| scouting | Row Count Snapshot | Count rows in all tables using pg_stat_user_tables. | not declared | fast |
| scouting | Schema Inventory | List all schemas, tables, columns with types, constraints, primary keys, foreign keys, and comments. | not declared | fast |
| discovery | Coverage Signals | What period and places does this appear to cover, from catalog statistics and names alone — no row read? The period comes from pg_stats histogram bounds (and exact min/max where a native survey stored them) on date and timestamp columns. | not declared | fast |
| discovery | Database Classification | What kind of database this is — transactional, analytical, reference data, staging or a copy — derived from stored table shapes, key/FK density, naming patterns and the read/write mix in stored tuple counters. | not declared | fast |
| discovery | Relationship Graph | Is there a data model here — do the tables relate through foreign keys, or is it a bag of tables? Builds the FK graph from stored column rows: edge count, connected components, isolated tables, most-referenced tables. | not declared | fast |
| discovery | Schema Fingerprint | Does this look like a copy or subset of a database we already know? A structural signature over stored table and column names and types, hashed, and compared against every other database in the registry that has stored schema rows — by Jaccard similarity and by containment, so a genuine subset is detected as well as a duplicate. | not declared | fast |
| discovery | SQL Analysis | Parses the database's view DDL with SQLGlot: view dependencies, static column-level lineage and complexity scores, from the definitions the schema step already read (information_schema.views, pg_views, pg_matviews, pg_proc, pg_trigger). | not declared | fast |
| discovery | Starting Tables | Which tables would a consumer start with? A short ranking over four signals already stored for the other zero-fetch checks: how many other tables reference the table by foreign key, its row count, whether it carries a comment, and its read counters. | not declared | fast |
| discovery | Subject Signals | What is this data about? Candidate subject terms from stored table and column names and from pg_description comments, each carrying the basis it came from — a comment outranks a name, and a term found in both outranks either. | not declared | fast |
| discovery | Table Grain | What is the grain of each table — one row per what? Derived from the declared primary key, or failing that from a stored column profile whose distinct count matches the row count, plus any date column in the key for the interval. | not declared | fast |
| assessment | Privilege Audit | Roles, table grants and default ACLs from pg_roles/role_table_grants/pg_default_acl; raises a Request For Action on any PUBLIC grant. | not declared | fast |
| analysis | Change Rates | How is it changing — rows inserted/updated/deleted per table per period, size drift and schema churn — differenced between two stored survey snapshots. | not declared | fast |
| analysis | Data Class Match | Which columns conform to a known Egeria Data Class (PII and otherwise), with what confidence — and which look like a class we do not have yet. | not declared | medium |
| analysis | Database Staleness | Rows changed per table since the last survey: compares the latest two row-count snapshots Resource Explorer stored for the database. | not declared | fast |
| analysis | External Dependencies | What this database depends on outside itself: extensions, foreign data wrappers/servers/tables, logical replication publications/subscriptions (design §5.4). | not declared | fast |
| analysis | Grant Change | New grants (especially to PUBLIC) or revoked grants since the previous survey, differenced across the two most recent snapshots of `database_grants`. | not declared | fast |
| analysis | Hub Tables | Foreign-key degree in and out per table, from the keys Resource Explorer stored, and the tables it proposes as hubs (referenced by at least hub_min_referencing other tables, a declared parameter; a count from partly captured keys is a lower bound, reported as at least N). | not declared | fast |
| analysis | Nested Column Profile | What is inside the JSON/JSONB/XML columns — keys, nesting, types, and consistency across rows. | not declared | medium |
| analysis | Quality Checks | Proposes data-quality checks from the value profile (completeness, uniqueness, past dates, minimum date, row-count range) for a person to accept or reject in Curate, then runs the accepted ones against the database. | not declared | medium |
| analysis | Reference Data Match | Which low-cardinality columns conform to a known Egeria ValidValueSet, and which should become one. | not declared | medium |
| analysis | Schema Conventions | Check-granular structural hygiene derived from stored rows: tables with no primary key, tables with no foreign key, tables and columns with no comment, and names that are not lower snake_case. | not declared | fast |
| analysis | Schema Diff (Columns) | Column-level schema drift since the previous survey — columns added, dropped, or retyped — restricted to tables that exist in both snapshots (a whole table appearing or disappearing is `db_change_rates`'s schema-churn story, not this one's). | not declared | fast |
| analysis | Statistics Freshness | Are this database's planner statistics current? Per table: never analyzed, last analyzed N days ago, and the rows changed since that analyze as a share of live rows, flagged when above the point at which Postgres's autovacuum would itself analyze the table (autovacuum_analyze_threshold 50 + autovacuum_analyze_scale_factor 0.1 times the row estimate), with a per-schema roll-up. | not declared | fast |
| analysis | Table Change Rates | Rows inserted, updated and deleted per day per table between the latest two table activity snapshots Resource Explorer stored, over their interval; a counter reset between them gives no rate, never a negative one. | not declared | fast |
| analysis | Table Statistics Freshness | How old each table's planner statistics are: the age of the last ANALYZE and VACUUM, tables never analyzed, and tables changed past autovacuum's analyze trigger, as of the newest table activity snapshot Resource Explorer stored. | not declared | fast |
| analysis | Value Profile | Measured, not estimated: per-column record, value, distinct and null counts, empty and placeholder-text counts, and date bounds with future-dated counts, over the whole table (one aggregate query per table). | not declared | medium |
| enrichment | Documentation Evidence Check | Not built. | not declared | fast |
| enrichment | Documentation Source Ingestion | Not built. | not declared | fast |
| enrichment | Preliminary Fit | Could this be in scope for what I am looking for — worth the full pass? The Discovery gate of design §16.3: a zero-fetch comparison of the three free estimates (subject_signals, coverage_signals, grain_determination's time grain) against a supplied data requirement. | not declared | fast |
| enrichment | Semantic Suggestions | Not built. | not declared | fast |
| curate | Egeria Native DB Survey | Trigger Egeria's native PostgreSQL survey for deep annotation of schema, data quality, and lineage. | not declared | in the background |

## File systems

| Stage | Step | What it reads | Cost | Run time |
|---|---|---|---|---|
| scouting | File System Inventory | Walks the filesystem, collects file sizes, formats, timestamps, and classifications. | metadata | minutes |
| scouting | Resource Reachability | Whether Egeria's survey engine can reach this resource or only Resource Explorer can: Egeria's survey engine runs the check, which changes nothing, and its outcome is stored and read as the reach state the folder survey uses. | Egeria | fast |
| discovery | Narrative File Heads | The first part of each narrative file the newest walk that read them found: the README, codebook and data-dictionary files' titles and opening paragraphs, each one a proposal stated by its file. | content | fast |
| discovery | Survey Price | What each press of the file-system survey would cost, from the stored walk and runs: the walk, the data-file profiles, the narratives and the class match. | stored | fast |
| assessment | Duplicate Files | Files with the same content (size and SHA-256) within a file system, and files whose content another registered file system also holds, from the hashes Resource Explorer's newest walk kept. | stored | fast |
| assessment | File Activity | How long since each file was modified, and since it was read where the mount records access times: hot, warm and cold files and bytes, aged at the newest walk's own time, from the per-file rows Resource Explorer kept. | stored | fast |
| assessment | File Permissions | Owners, groups and modes as counts (world-readable, world-writable, group-writable, setuid), and world-readable files whose names look like secrets as a request for action, from the owner, group and mode Resource Explorer's newest walk kept. | stored | fast |
| assessment | File System Layout Conformance | Whether the file system's names follow the layout profiles its owner chose, from the names and sizes on Resource Explorer's newest walk: per profile, how many checked items conform, which checks found something, and a few example paths. | stored | fast |
| assessment | File System Layout Suggestions | Which layout profiles fit the file system, suggested from the names on Resource Explorer's newest walk: up to three, each with how well it fits and the reasons, ready to choose with one click. | stored | fast |
| analysis | Data Class Match | The newest run of the data-class match over the file profiles: which profiled columns match a data class Egeria holds, against how many classes and with how many columns not sampled. | content + Egeria | minutes |
| analysis | Data-File Profiles | The newest run of the data-file profile step: how many data files were profiled, by Egeria and by Resource Explorer, and how many were not read and why. | content + Egeria | minutes |
| analysis | File System Change | Files added, removed and modified, and the growth in bytes, between the latest two walks Resource Explorer kept for a file system, over their interval. | stored | fast |
| analysis | File System Layout Signals | Whether the file system holds a recognisable structure (a project, a dataset layout, an archive, backups) from the names on Resource Explorer's newest walk: project manifests and .git directories, dated and partition folders, dictionary and schema files, archive and backup names. | stored | fast |
| analysis | Narrative Documents | The newest full read of the narrative files: the README, codebook and data-dictionary files read in full, their sections and passages in the search index. | content | minutes |

## Open data

| Stage | Step | What it reads | Cost | Run time |
|---|---|---|---|---|
| scouting | External Data Refresh | Looks at each dataset of a work list of open data on its portal again (the dataset and its distributions, two calls each, priced first) and says what changed on their side since the last look: the title, publisher, license, formats, size and modified date, and distributions added, removed or changed. | not declared | minutes |
| scouting | External Data Scout | Re-reads every dataset of a work list of open data from its portal (one call each, priced first; one queued run per dataset, so one portal that does not answer fails only its own run) and refreshes what the portal states: license and its flags, publisher, modified date, formats, size, and the coverage and update cadence it gives. | not declared | minutes |
| scouting | Open Data Cadence Kept | Says whether a dataset is kept to the update cadence its publisher states (accrualPeriodicity, or a portal's own frequency or nhs_frequency field), by comparing it with the modified dates RE observed over the dataset's refresh history. | not declared | fast |
| discovery | Open Data Profile | Says what is known about a dataset's data itself, one dataset at a time on the run queue: it reads the dataset's tabular distributions (the first three, each capped) and reports what was profiled and what was not. | not declared | fast |
| discovery | Open Data Scope | Says what a dataset really covers: the period, its grain and gaps, and the place its own values show, beside the period and place its publisher states. | not declared | fast |
| assessment | Open Data Licence Usable | Says what a dataset's licence requires of the person who uses it (attribution, share-alike, commercial use) and whether that fits the purpose its investigation states, from the licence identifier the publisher stated and RE's table of SPDX, Creative Commons and ODC ids. | not declared | fast |
| analysis | External Data Profile | Downloads the first three tabular distributions of each dataset on a work list of open data (each capped; a larger file is not read), profiles them with the same code as a file system's data-file profile, matches the sampled columns against the data classes Egeria holds, reads documentation distributions (data dictionary, codebook, citation, license, methodology) as evidence stated by that file, collects where the dataset came from, and fingerprints its columns against open data already profiled. | not declared | minutes |
