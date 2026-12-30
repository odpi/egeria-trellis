# Resource Explorer — User Guide

**Status:** live. Investigations, work lists, private work, the questions, Curate, Publish, Files and live status are current.

**Last revised:** 2026-12-28, for Trellis 6.4

Resource Explorer (RE) discovers, surveys, and catalogs information resources using Egeria as the metadata catalog. This guide is organized by what you are trying to do. Each section opens with the words the screen uses and ends with what is not built yet, with a date.

**How far to trust the screen words.** For 6.4, in December 2026, the main path was walked in the running app: a database, two file systems, a repository, an open dataset, Curate and Publish, and chat proposals. What the walk or the code showed to be wrong was corrected. Other words in quotation marks and bold were read on the running app on 2026-10-28, and small wording may have changed since. A sentence marked "(not re-verified on 2026-10-28)" is one the writer could not open that day, with the reason beside it. Where the screen showed a defect when this guide was checked, the guide describes the intended behavior and does not present the defect as a feature.

1. [Start here](#1-start-here)
2. [The words and marks](#2-the-words-and-marks)
3. [Investigations, scope and work lists](#3-investigations-scope-and-work-lists)
4. [A resource, stage by stage](#4-a-resource-stage-by-stage)
5. [Repositories, databases and file systems](#5-repositories-databases-and-file-systems)
6. [Publishing to Egeria](#6-publishing-to-egeria)
7. [Extending and customizing](#7-extending-and-customizing)
8. [Admin](#8-admin)
9. [The CLI](#9-the-cli)
10. [Not built yet](#10-not-built-yet)

---

## 1. Start here

### Starting the web UI

```bash
uv run resource-explorer web     # → http://localhost:8810
```

The app is served at `/`.

### Signing in

Resource Explorer asks you to sign in before it shows anything. The sign-in panel reads "Sign in with your Egeria user id to continue." Use your **Egeria user id and password**: Egeria is the identity provider, and there is no separate Resource Explorer account.

Your password is used once, to get an Egeria token, and is never stored. From then on every read and write RE makes runs *as you*: Egeria's own provenance records your user id, and anything you publish is owned by you.

**Sessions last about an hour**, because that is how long Egeria's tokens last, and they all end when the Egeria platform restarts. When yours lapses the sign-in panel reappears; sign in again and carry on. If the Egeria platform restarts while you are signed in, the next thing you press is refused and the sign-in panel tells you why — "your Egeria sign-in is no longer valid (Egeria restarted since you signed in) · sign in again" — rather than the plain "session has expired" words; nothing you pressed ran. Opening Resource Explorer from inside the Egeria Portal skips this entirely: the Portal hands over the token it already holds.

The header shows who you are signed in as (your user id), and **Sign out** ends the session. While you are signed in the header reads your user id; while sign-in is still being checked it reads "checking sign-in…".

### The screen

- **Home** is the page Resource Explorer opens on, and the **Home** button in the header brings you back to it. **Needs you** groups your resources by what to do next, such as review, survey again or publish. Each has one line saying why and one button that does it. Everything else is listed below. You can search, filter and order the list. **Add a resource** registers a repository, a database, a file system or open data, and **Check for changes** asks whether a resource has changed since its last survey, without surveying it.
- **Stage strip** along the top. It reads **Investigation · 1 Scouting · 2 Discovery · 3 Assessment · 4 Analysis · 5 Enrichment · 6 Curate · Understanding · Automate · ▦ Work lists**. The run goes left to right through the six numbered stages. **Investigation** (the frame) sits before them, and **Understanding** and **Automate** are cross-cutting.
- **Perspectives**: the **PERSPECTIVE** row under the strip reads "none chosen" until you press **choose from 12**. Choosing one or more (Administration, App/AI Builder, Architecture, Community, Consumer, Data Expert, Data Owner, Financial, Governance, Privacy, Security, Steward) narrows the questions to those that matter to who is asking.
- **Left sidebar**: four kinds of resource, **Repositories**, **Databases**, **File systems** and **Open data**, each with a filter box; the **INVESTIGATION** picker; then **SCOPE · N**, **WORK LISTS FOR <NAME> · N** and **OTHER WORK LISTS · N**. The list shows one kind at a time: if something seems to be missing, choose its kind first. Repositories can be filtered **In scope / All / New / Surveyed / Published**, and by **DISPOSITION**.
- **Main panel**: the selected stage for the selected resource. Scouting, Discovery, Assessment and Analysis open sub-tabs: **Questions · Survey & Results · Disposition**. The other stages have tabs of their own.
- **Header**: **Look: Paper ▾**, text-size controls, **Home**, **Activity** (with its count), **Admin**, the investigation and who you are signed in as. The **RFAs** drawer is in the strip (**RFAs 57** is an example count).
- **Chat rail**: on every stage. It reads "ASK · scoped to <resource>" with a box, an **Ask** button, "what would answer this?" and "⌘/Ctrl + Enter"

### The three jobs

1. **Find and judge a resource**: the six stages, section 4.
2. **Catalog it into Egeria**: Curate and Publish, section 6.
3. **Extend the Explorer**: add an analysis, a question, a purpose or a setting without touching RE's code, section 7.

### Who can see your work, and what "owned by you" means

Everything you publish to Egeria is written **as you**. Egeria's own record shows your user id, and the elements you create are owned by you. A run that a person starts in the Explorer, or that a schedule starts later, publishes in the same way, with the same care about whose work it is (see "Who can see an investigation, and private investigations").

**Resource Explorer adds no zone of its own.** Egeria "zones" are the labels a deployment uses to say who may see or change an element. By default RE sends none, so what you publish follows the deployment's normal rules. The Curate band on a resource reads "zones: none · everyone visible". A draft is a *content status* (a draft is something a person has not yet accepted), not a zone. The older "draft zone" (`resource-explorer-draft`) was retired on 2026-10-08. A deployment can still choose to configure one; ask whoever runs your Explorer (the [configuration guide](configuration-guide.md), "Governance zones", says how).

- **Egeria's zones decide who may curate.** Where no governance zone is in use, any signed-in person may accept, reject or publish. Where zones are in use, you may change an element only if Egeria's zone security would let you update it; Resource Explorer's own curators and administrators may always. Those roles come from security groups in Egeria, not from the Portal. A refused row says "not permitted" and why.
- **Accepting is a decision, not a write.** Accepting or rejecting a finding records your decision in RE. Nothing reaches Egeria until someone presses **Publish** (see section 6).

### Live status

Things you start keep reporting back without you reloading:

- **Activity badge.** The Activity link in the header shows **N new** when entries are newer than the last one you looked at (for example "📋 Activity 200+ 9+ new"). It checks every 30 seconds. The first time on a browser nothing is flagged, so it does not open with a large count.
- **Toast.** When a run or batch finishes (or fails) while you are elsewhere, a small notice appears with the summary and a **View** button that opens the entry. It closes itself after a few seconds.
- **Imports and runs.** A batch import follows its own rows and updates the sidebar as each repository lands. A question whose analysis is running shows ◔ *running* and fills in when the result is stored.
- **Banners.** If the server or its database stops answering, a banner says so in a few words ("Server not responding", "Database unreachable"). If your session lapses a single **Signed out** banner with a **Sign in** button replaces the errors each pane would otherwise show.

Every status word comes from rows RE stored, not from the fact that a button was pressed.

### The Activity log

The **Activity** link in the header opens the persistent activity log: "Every scouting, survey, publish and RFA operation this instance has recorded, read from the same log the current UI's Activity tab shows." It lists the most recent 300 entries, latest first, with a filter box and **all / ok / error / running** buttons. Each entry has a kind (for example "bootstrap", "Survey", "Analysis run"), the resource, a status (✓ ok), a summary and a **detail** link.

### Tips

- **Column widths are resizable.** Drag the thin divider between the sidebar and main content, or between the main content and the chat rail or RFA drawer. Your chosen widths are remembered across reloads.
- **The feedback button** (bottom-right, 💬 Feedback) is draggable if it is ever in your way; its new position is remembered.
- **Keyboard:** `Enter` submits a chat message; `Esc` clears the chat input.

**Not built yet in this section:** nothing; see section 10 for the whole list.


---

## 2. The words and marks

RE shows a state as a **mark plus a short word** on the thing itself. Hover (or open the details) for the full sentence.

### The marks

| Mark | Reads as | Means |
|---|---|---|
| ✓ | answered, measured, published | It was done and checked. |
| ✓ | answered automatically | Appears as a distinct key beside "answered". |
| ∅ | nothing found, empty | It was measured and there was nothing. This is an answer, not a gap. |
| ◐ | partial, structure only, within credential scope | Measured, but only part of the picture. |
| ○ | not run | Nobody has run it yet. |
| ◌ | no reader yet, undecided | There is no answer to give here yet. |
| ? | not established, could not read | RE could not tell. Not the same as "no". |
| ⚠ | needs you | A person has to act. |
| ◔ | running, queued | Under way. |
| ✕ | error, failed | It failed; the word says why. |
| □ | stored, archived | Results exist but have not been read, or it was archived. |

### The chips on Curate

A database's Curate page, under "What gets published", shows three chips: **published by RE 2 ✓**, **attached 4 schemas ✓** and **cataloged by Egeria 0 schemas ◌ not checked since 00:54** (the counts are an example). A chip reads either ✓ or ◌ with the cue **not checked since <time>**. A chip is a statement about the last time RE read Egeria, not about Egeria now. The band also carries a sentence that repeats two of these facts ("4 schemas attached · 4 in Egeria"); intended behavior is one count per fact, shown by the chips. On 2026-10-28 the sentence and the chip could disagree (observed 2026-10-28, not re-checked).

### The absence words

An empty box could mean different things, and RE keeps them apart. The absence words come from the audit's list and from what the screens say (for example, a Discovery row reads "Nothing is recorded for this — a real absence, not an unrun analysis."; the Duplicate Files row reads "not run yet"; File Activity reads "◌ not established · not measured"; File Permissions reads "○ nothing found"). (the table's right column is the writer's wording, not a screen quote; not re-verified on 2026-10-28)

| The screen says | It means |
|---|---|
| **not measured** | Nobody has measured it. Not the same as zero. |
| **nothing found** | It was measured and there was nothing. An answer. |
| **could not read** | RE tried and could not (the source did not answer, or the account cannot see it). |
| **not permitted** | The account or the zone does not allow it; the row says why. |
| **not applicable** | The question does not apply to this kind of resource. |
| **planned, not built yet** | The result kind exists in the design and no renderer draws it yet. |

Two more you will meet: **not yet surveyed** (a repository registered but not scouted, never zero) and **measured within what this account can see** (a database answer from an account that sees only part of it).

### "as of"

A number that comes from a source that changes carries the time it was read: "as of 10-19". Numbers taken from a database's own statistics are estimates as of the last time the database refreshed them. Read a figure together with its "as of".

### Confidence badges

A proposal, such as a component in Architecture Recovery, carries a **confidence** from 0 to 100. It reflects how directly the evidence establishes the claim, not how important the thing is.

### Where it lives: "local · not published" and "published as <you>"

- **local · not published**: RE holds it and Egeria does not. The file detail of a file system reads "the per-file detail stays in Resource Explorer · measures can be chosen for Egeria on Curate", and a repository's tags read "□ saved · will publish". (the exact words "local · not published" were not seen on a screen on 2026-10-28, not re-verified)
- **published as <you>**: Egeria has it, written under your user id: notes read "as peterprofile" for a signed-in user of that name. Someone else's rating or note reads "<person>'s · waiting for them". (the words "published as" were not seen on a screen on 2026-10-28, not re-verified)

### Decisions in Curate

In Curate, a choice is **Include** or **Leave out** and is saved in RE the moment you press it. A row that is left out, or **deleted in Egeria**, is shown lowered in muted ink; "deleted in Egeria" has no mark of its own, only the word. "Saved · will publish" means RE holds your change and Egeria does not yet; "published 10-11" means Egeria has it. A draft finding is one nobody has accepted yet.

### Defects seen on 2026-10-28

Two defects were on the screen when this guide was checked (observed 2026-10-28, not re-checked): the Curate band gave two counts for one fact (see "The chips on Curate"), and Discovery on a database read "5 of 19 answered · 13 still loading" for many seconds without saying what it waited for (Enrichment and Analysis could do the same). Intended behavior: one count per fact, and a loading pane says what it is waiting for. Five others seen then are fixed: a database header no longer reads "never surveyed · not published to Egeria" before its row has loaded; the connection-details control reads "not signed in" only when you are not; an unknown stage name in the address (for example `?stage=admin`) says "no stage named …" and lists the stages; the browser tab's title is **Resource Explorer**; and the sign-in panel offers **Continue without signing in** only when anonymous reads are allowed.

**Not built yet in this section:** nothing in the vocabulary; see section 10.


---

## 3. Investigations, scope and work lists

### What an investigation is

An **investigation** says *why* you are looking at a set of resources. It has a name, a description, a kind (for example Personal, Experiment, Task, Campaign or Study) and one or more **purposes**. Its **scope** is the set of resources it covers, and the scope can mix repositories, databases and file systems.

The **Investigation** stage, at the left of the stage strip, is where you start one and see its scope. The screen reads: "An investigation is the frame a body of work runs inside — why it exists, not what kind of work it is. Resources can belong to several at once; closing one keeps its findings queryable, it just drops out of the default scope." Its table has the columns INVESTIGATION, PURPOSES, STATUS, SCOPE and EGERIA, with **Show closed** and **+ New investigation**. The current investigation is marked ★. The EGERIA column reads **☁ Egeria** (bound to a Project), **🏠 local** (RE only) or **unbound by reset**; the last one's tooltip reads "unbound by reset · rebind to recreate". The word dates from the 2026-10-23 reset.

Opening an open investigation from the list, or creating one, makes it the **current investigation**: the left panel, the chat and its journal use it. A closed or suspended one is only shown; **Make current** chooses it. You can also choose one under **Investigation** in the left panel.

Once an investigation is *current*, the sidebar shows **Scope · N** and **Work lists for <name> · N** under it, and a resource that is in the scope says so ("already in <name>'s scope"); otherwise the act reads "add to <name>".

An investigation is a way of framing your work. The investigation says what a piece of work is for.

### Purposes

Pick a purpose from the list when you start an investigation (or when you fill in Enrichment's **Intended use**). The list is kept in Egeria as a valid-value list, so everyone using the same Egeria sees the same choices. It is **suggestive, not strict**:

- You may type a purpose that is not in the list. It is kept exactly as you wrote it, and it shows a small "◌ not in the list" cue instead of an error.
- If Egeria cannot be read, RE shows the last list it read and says how old that copy is; with no copy at all, it shows the list that shipped with it, and says so.

Purposes order the questions: a stage's Questions tab reads, for example, "ordered by purpose · Explore, Learn · 4 of 6 lead", and a question that is not among the current investigation's purposes is marked "NOT AMONG THIS INVESTIGATION'S PURPOSES".

### Who can see an investigation, and private investigations

An investigation has a **kind** and, separately, **who can see it**. The kind is Egeria's (Personal project, Study,
Task, Campaign or Experiment) and is what Egeria records on its Project. Who can see it is Resource Explorer's
setting and has two values:

- **Creator-only**: only you see it in Resource Explorer, and what it publishes to Egeria is zoned to you.
- **Shared**: everyone signed in to Resource Explorer sees it, and it publishes in your deployment's publish zones.

Each kind starts with a default: **Personal project** and **Experiment** start creator-only; **Study**, **Task** and
**Campaign** start shared. The form shows the choice as two buttons with one line saying what it means, and you can
change it. Changing the kind later (**Reclassify…**) does not change who can see it; the dialog says "still
creator-only" (or "still shared") unless you change that too.

A **private investigation** is one that is creator-only **and** not in Egeria. Choose **Private investigation — mine,
not in Egeria** at the top of the Kind list when you create one. It has no kind yet. When you press **Publish to
Egeria →** you are asked for its kind (Study is the default; Experiment asks for its hypothesis) and whether it stays
creator-only or becomes shared. The investigation's header reads "private investigation · not in Egeria" before
that, and, for example, "Study · creator-only · in Egeria as StudyProject" after.

For a creator-only investigation:

- In RE, nobody else sees it in their list. It carries a 🔒 mark.
- In Egeria, its Project and what it produces (its survey reports and their findings) are written with the zones `[resource-explorer-private, <your user id>]`, so Egeria's own security lets only you read them.
- **The work runs as you.** Only the signed-in owner can write a creator-only investigation's reports. If a schedule or another person's session reaches one, RE does not write it; the row waits, reading "waits for <owner> to publish", and your next Publish sends it.
- The repositories, databases and file systems in its scope are shared things. RE does not hide them from other people; only what the investigation *produces* is creator-only.
- RE's engine host does not claim Egeria engine actions on its resources; run those surveys from the resource's own card.
- Today a creator-only investigation can publish **repositories**. Databases and file systems in one are refused with a clear message instead of being published where others could read them.
- Making a creator-only investigation shared always works. Making a shared one creator-only can stop part-way if something already reached a public zone; the result lists exactly what moved and what did not.

An older creator-only investigation created before RE recorded owners shows a note saying so, and is visible to everyone until it is recreated.

### Work lists versus investigations

Three words, three jobs:

| Word | What it is |
|---|---|
| **Investigation** | *Why.* Purposes, description, verdicts. |
| **Scope** | *Which resources*, of any kind, that the investigation covers. |
| **Work list** | A *bench*: one kind of resource laid out as rows against one stage's questions, so you can decide which ones belong in a scope. The strip's control reads "Compare a set of resources as rows x questions". |

To use one: choose **Select several…** in the sidebar, tick some resources of one kind, and press **save as work list…**. Open the list from **▦ Work lists** in the stage strip (it shows how many, for example "▦ Work lists 6"). From there you can run one survey across the whole list, compare the results, narrow the list to a shortlist (**promote**), and then **Add to an investigation…** or **Start an investigation from this list…**. Publishing a work list is explicit: creating one writes only to RE.

Lists that start with `suggested-to-` are not work lists. They are inboxes for entries other people pointed you at from the journal ("suggest to…"), and they have their own **Suggestions** line in the sidebar.

### Saving a chat answer to the journal

With an investigation chosen, an answer's footer has **add to investigation journal**. Since #841 the entry is derived from the chat turn, not an editable entry seeded with a citation; it joins that investigation's journal, shown at the foot of the investigation page. Entries stay in RE until the investigation is promoted to Egeria. Once it is, **Publish my entries** on the investigation page sends your own entries to the Project as Notes in its note log; each entry shows its state. A person publishes only their own.

You can also ask for it in the chat: "save this to the journal". Chat makes the entry from an earlier answer in the same chat, so ask your question first; if there is none, it says "There is no earlier answer in this chat to add." Chat shows the entry, and **Add** saves it (see "What chat proposes" in section 4).

**Not built yet in this section:** the winnowing columns on a work list, and mixed-kind lists; see section 10.


---

## 4. A resource, stage by stage

Every analysis in the catalog is tagged with one of **eight intents**: Scouting, Discovery, Assessment, Analysis, Enrichment, Understanding, Curate, Automate. The tags come from `resource_explorer/configdata/analysis_catalog.yaml`. On the screen the intents are the stages of the strip. Automate has no analyses of its own: it holds schedules and subscriptions.

### The questions behind each stage

Resource Explorer organizes its checks as a **question catalog**. Each question has an id (**Q-0001** upward; the newest today is Q-0156), a funnel stage, the resource kinds it applies to, and the way it is answered. A stage's **Questions** tab lists the questions for the selected resource, grouped by purpose.

- **The id never changes; the text may.** Seven questions were reworded on 2026-10-22: the id is stable, the text changed. Retired and merged questions keep their ids and stay in the catalog, dimmed, because past answers refer to them.
- Answers you give in Enrichment are saved with the id of the question they answer.
- Administrators browse the catalog under **Admin → Question Catalog**. The source is `docs/dr-egeria/resource_questions.csv`, explained in [`dr-egeria/resource_questions_guide.md`](dr-egeria/resource_questions_guide.md).

Scouting, Discovery, Assessment and Analysis open sub-tabs: **Questions**, **Survey & Results** and **Disposition**. The Questions tab opens with a count ("6 of 6 answered · Scouting"), a key (**✓ answered**, **✓ answered automatically**, **∅ nothing found**, **○ not run**, "still loading") and "ordered by purpose · Explore, Learn · 4 of 6 lead, the rest follow in catalog order". Each question row shows the resource kinds' perspectives as chips, **why is this here**, the answer in one line, a source line (for example "project_commits · run time not recorded · evidence · copy as evidence"), and **ask in chat ›**, **evidence**, **re-run** (when it has an answer), **the numbers behind this ›**, **🔔 notify me** and "Was this right?". A group headed "NOT AMONG THIS INVESTIGATION'S PURPOSES" holds the questions that do not serve the current investigation.

### Scouting
*Goal: broad inventory across many resources, fast*

Scouting is the Questions tab of stage 1 for a repository, plus the **Survey & Results** tab. That tab has the stage's own survey on top, the Repo Scouting Scan, with its run button; under it, one row for each results board of the stage, which opens to the whole board; and below the rows two folds: one with Egeria's own surveys and the stage's other surveys (the Coarse Profile Survey and the Scouting Survey among them), and **Every analysis, one by one**, the list of analyses, each with **Run →** or **Re-run →**. A database's tab is laid out the same way, and there each result row has its own **Run →** or **Re-run →** too, to refresh one result; the survey's own button runs all its steps. Results that another survey runs, such as the Database Quality Survey, are listed under its name. A survey that says "8 of 9 steps in this Egeria" names the step it leaves out: Egeria's copy of the survey is older, and an administrator can update it (see "Upgrading" in the [configuration guide](configuration-guide.md)). The Scouting Survey runs everything Scouting does, in one run:

- Git statistics and the file inventory
- Repository health
- Languages, file types and structure
- Declared dependencies
- Profiles of the data files, and the project's website

The **Repo Scouting Scan** is the quick one. It uses the GitHub API and reads the project's website, and downloads no files, so results that need the files, such as the total number of files, are left out until a survey that reads them has run.

Results appear in the Activity log.

**The header tiles.** A repository's header shows the numbers a first look needs: **WEBSITE**, **LANGUAGE** ("python measured" when the language was measured), **STARS**, **FORKS**, **CONTRIBUTORS**, **LAST PUSHED**, **SIZE**, **SECURITY** (reads "? not read" until the security step has run), **DEPLOYMENTS**, and **SCOUTING SIGNAL** ("156,999 lines of code across 652 source files, 1,896 files in total · Health 99/100", as an example). The header line also reads, for example, "surveyed 10h ago · published to Egeria 10h ago · ○ not yet indexed index it ›". A tile that has not been read says so: SECURITY reads "? not read", not zero.

**Importing many repositories.** Use **＋ Find repos** ("Find and import candidate repos") at the bottom of the repositories sidebar. It has two ways in: a **search** (keywords, stars, language, license, organization, topic) and **From a list** (a CSV with an `address` column, or one GitHub URL per line; an organization URL expands to its repositories). Either one only fills a review table. **Nothing is registered until you tick rows and press Import Selected.**

- **Progress comes from the press.** The button reads *Importing…* and each row shows its own state (importing, imported, failed) as the repositories finish. The sidebar fills in as they land, and the batch also appears in the Activity log. You can close the dialog; the import carries on.
- **Already-registered repositories are skipped**, and the status line says how many. A repository that another batch is importing at that moment is left alone and counted separately.
- **Statistics are deferred.** Import registers a repository at once and does not fetch its GitHub statistics. Until the first scouting survey runs it reads **not yet surveyed**, never zero. The survey fetches the numbers.
- You can choose a group for the whole batch, and set a disposition on a row before you import it.

**Where the docs are.** A repository's homepage and its documentation are often different places. When the Scouting survey's homepage step has run, the repository header shows the **Project site** and, beside it, the documentation link with one short cue:

| Cue | Means |
|---|---|
| **docs ✓** | A documentation site was found and it answered. |
| **docs unreachable** | One was found but did not answer when RE looked. |
| **no docs found** | RE looked in the repository and its manifests and found none. |
| **docs not checked** | A link is known but has not been checked yet. |

Nothing is drawn before the homepage step has run: "not measured" is not "no docs found".

### Discovery
*Goal: find what a resource is, from what its surveys revealed*

Discovery is a stage with its own questions. For a database the Questions tab reads "5 of 19 answered · 13 still loading · Discovery" and lists 19 questions (the ids on the rows include `db_catalogued`, `db_existing_use` and `db_feedback`), answered on the page: "Has this resource already been cataloged in Egeria, and when?", "Is there any existing use within our organization?", "Any known feedback?". An empty answer says so: "Nothing is recorded for this — a real absence, not an unrun analysis."

**Survey & Results** on this stage gives a first picture:

- **Databases**: **Database Discovery** works from results already stored and opens no connection to the database. It says what kind of database it is, which tables to start with, what one row stands for, and how the tables relate. In **Relationship Graph**, choose the view of the whole database to see the foreign keys between tables; the first view shows only links between schemas.
- **File systems**: what kinds of files the folder holds, which known layouts it looks like, and which sub-folders could be resources of their own.
- **Repositories**: what kind of project it is, its license, how mature it is, and what it publishes.

Chat is a rail on every stage, not a Discovery panel; see "Asking in the chat rail" below. Intended behavior: a pane that is loading says what it is waiting for and how many rows are back; on 2026-10-28 it showed "loading…" for many seconds (observed 2026-10-28, not re-checked).

### Assessment
*Goal: judge how mature, well kept and ready to use a resource is*

Assessment's analyses depend on the kind of resource:

- **Repositories**: Security Hygiene, Documentation Coverage, Community Support, Dependency Advisories (CVEs), Committed Secrets, Telemetry and Phone-Home, CLA / DCO Provenance, Published Support Commitments, CHAOSS Metrics, OpenSSF Best Practices Badge, Security Summary, FOSS Scorecard, Security Features and CI Quality.
- **Databases**: Privilege Audit, and the **Database Quality Survey** (see "Data quality checks" in section 5).
- **File systems**: File Activity, Duplicate Files, File Permissions, and the layout checks (see "Layout profiles" in section 5).
- **Open data**: whether the license allows your purpose.

For a repository, the **Assessment Survey** runs all of them except Community Support and CHAOSS Metrics. You can run those two on their own, and other surveys include them.

Read two of the names with care. **Security Hygiene** only looks for three files: a security policy, a CI configuration and a license. It doesn't scan code or look for secrets or known vulnerabilities; **Committed Secrets** and **Dependency Advisories** are separate analyses. **Documentation Coverage** says which kinds of documentation are present, not how good they are.

A repository's list of analyses can say "result stored 5h ago" for one that no survey has run: the result was stored when the repository was indexed.

### Analysis
*Goal: structural and quantitative analysis of a specific resource, fast, not scored*

Analysis questions do not evaluate the resource against criteria; they extract and report structure. You reach them from the Analysis stage's Questions tab and from **Curate › Structure**. This is where **Architecture Recovery** lives (`architecture_recovery`). (The Analysis stage was not opened on 2026-10-28; not re-verified. The audit saw "0 of 20 answered · 20 still loading" on first open, a slow-pane defect (observed 2026-10-28, not re-checked).)

#### Architecture Recovery

Architecture Recovery reads a repository and proposes a **candidate component partition**: a set of components (each a path prefix within the repo), where the evidence for each one came from, and how confident the tool is. It draws on four kinds of signal: package manifests (`pyproject.toml`, `package.json`), deployment artifacts (`Dockerfile`, `docker-compose*.yml`), code markers found by scanning the source (web-framework routes, entry points, scheduler and worker decorators, and similar), and coupling between modules (who imports whom, what tends to change together).

**This is a proposal, not a published blueprint.** It is one tool's best current read of the repo's structure, with confidence and evidence attached to every claim, not an authoritative statement of what the architecture *is*. Treat a low-confidence or single-source component as a suggestion worth checking, not a fact to build on.

**Results can be partial.** You can run Architecture Recovery scoped to just one cataloged sub-resource instead of the whole repo. A scoped run only ever sees the files under that path, so its component set is incomplete *by construction*, not because the detectors missed anything. If a component count looks surprisingly small for the size of the repo, check whether the run was scoped to a subtree before concluding the rest of the repo has no structure worth finding.

**Component "shapes."** Components proposed from import and co-change coupling (as opposed to a manifest or a deployment file) are labeled with a shape that explains why the tool believes they are a real boundary:

- **cohesive**: the files in this component mostly import each other and rarely reach outside it.
- **connective-library**: internal cohesion is low, but that is because many *other* components depend on it, evenly. A shared library legitimately has almost no internal cohesion of its own; this shape is how the tool tells that apart from noise.
- **connective-orchestrator**: the mirror image: this component reaches out to many others rather than being reached into. Typical of a CLI, a web front end, or anything whose job is to coordinate the rest of the system.

**`proposed_by` tells you how a component was found**, and by how many independent approaches: `manifest`, `deployment`, `code marker`, or `coupling`. A component that shows up under two or more approaches has stronger, independently corroborated evidence than one that shows up under only one, even though the confidence number itself does not currently rise just from agreement, so read the `proposed_by` list, not only the percentage.

**Confidence** is an integer from 0 to 100, shown per component. It reflects how directly the evidence establishes the claim, not how important the component is: a Dockerfile with a declared, human-chosen container name scores higher than one inferred from a bare service key; a manifest with an explicit console entry point scores higher than a package that is merely installable; a coupling-derived shape generally scores lower than a component backed by a stated deployment or manifest artifact, because it is inferred rather than declared.

### Enrichment
*Goal: provide human context; answer open RFAs*

The stage's **Survey & analyses** tab reads "No analysis runs at the Enrichment stage from a survey read." What a person supplies lives on the **Context** tab, which reads: "Everything a person has supplied about this resource — each row signed and dated, and each saying what it feeds. Nothing here is written to the Egeria until you publish it (Curate)." Its groups and fields:

- **What we judge** ("0 of 7 set · perishable"): Sensitivity (public, internal, confidential, restricted), Criticality (low, important, critical), Intended use (Assess, Certify, Deploy, Explore, Find, Integrate, Learn, Maintain, Select, Share), Actual use, Owner, Steward, Notes.
- **What you're looking for**: "no lens declared for <investigation> · declare it on the investigation ›".
- **What we record** ("durable"): License (with "proposed: MIT License · proposed by license_classification" and **accept**), Environment (prod, dev, test, research, archive), Retention, Location, Backup status (yes, no, partial, unknown).
- **What only you can answer**: the catalog's own questions for a person, each with **Answer this →**.
- **Where it's documented**: documentation sources (data dictionary, design notes, runbook, wiki, installation guide, user manual, api reference, release notes, other) with **Save and probe**, and an **API reference** block.

Each field says what it feeds, for example "feeds → Curate (publish record)" or "feeds → kept in Resource Explorer · no publish step reads it yet".

The **RFAs** drawer in the strip (for example "RFAs 57") lists open RequestForAction items ("OPEN RFAS"), with the filters **this resource only**, **show completed** and **show suppressed (0)**.

#### The RFA drawer

Open **RFAs** in the strip. Each open item shows its resource, what it asks, **Open**, and the actions **Defer**, **Reassign**, **Complete**, **Dismiss…** and **Add note**. Tick **show completed** to see finished items beside the open ones, and untick **this resource only** to see every resource's. (Whether an RFA answer reaches Egeria was not re-verified on 2026-10-28; the old guide's "Egeria write-back is coming" is gone, and the audit read the code as saying the answers do sync.)

### Understanding
*Goal: see a resource over time*

Understanding has three tabs: **At a glance**, **Contents** and **Over time**. At a glance opens with **Since the last run** ("Since the run of 2026-10-07: 1,896 files, 53 more · 8 file types changed.") and tiles such as FILES and SURVEYED. (Contents and Over time were not opened on 2026-10-28; not re-verified.) There is no Artifacts tab yet.

### Automate
*Goal: make a run repeat, and be told when its answer changes*

Automate has three tabs: **🔔 Subscriptions**, **⏱ Schedules** and **First indexing**. The Subscriptions tab reads: "A subscription watches an analysis for change on its scheduled runs (see ⏱ Schedules -- one with no active schedule for its analysis never fires) and delivers via the RFA drawer when something changes. Create one from the "🔔 notify me" action on a question row in Assessment or Analysis." Its table has WATCHING, RESOURCE, ANALYSIS, STATUS, LAST CHECKED and NOTIFICATIONS, with **Deactivate** or **Activate**. A row can read "● active — but never fires (no schedule)" with "never — no schedule to run off": the subscription exists and nothing will ever re-run the analysis, because no schedule is set. (The Schedules and First indexing tabs were not opened on 2026-10-28; not re-verified.)

### Curate
*Goal: decide what is published to Egeria, and make a resource easier to find and more trustworthy to reuse*

| Kind | Tabs on Curate | Where **Publish** is |
|---|---|---|
| Repository | Describe and publish · Contents · Structure | Describe and publish |
| Database | Describe and publish · Contents · Structure | Contents |
| File system | Describe and publish · Structure | Describe and publish |

See section 5 for the page of each kind. Deciding and sending are separate. Everything on Curate saves in RE first. Egeria changes only when you press **Publish**, and Publish lists what it is about to write.

**A repository** has **three tabs**, split by job, and opens on the first: **Describe and publish**, **Contents** (with its count line, for example "∅ 0 chosen · ◌ 22 undecided") and **Structure**.

1. **Describe and publish**: **WHAT WE KNOW** ("from Context · read-only", with **edit on Context ›**), **FINDABLE** ("tags are public in Egeria · the group is a Folio · sent with Publish"), **WHAT PEOPLE SAY** (**RATINGS** and **NOTES**, with "suggest to"), and **PUBLISH TO EGERIA**. The one publish button lives at the bottom and reads **Publish**, or **Publish again** once the resource is in Egeria.
2. **Contents**: choose what is published. You pick files and folders by name; each row has an **Include | Leave out** choice, saved in RE as soon as you press it. Nothing is taken wholesale.
3. **Structure**: what the resource is made of and how it relates: components, blueprints, dependencies and the rules. Accepting or rejecting a proposal here is a decision; it writes nothing to Egeria on its own.

**One Publish per page.** **Decision (project owner, 2026-10-11):** "I think there should be one publish button, but each section can have a save or indication that it will be published when the user presses publish." On a repository's first Curate tab, every section saves in RE only, and shows where it stands as a mark and a short word: **saved · will publish**, **published 10-11**, **not sent · <reason>**, or, for someone else's rating or note, **<person>'s · waiting for them**. The **Publish** band is the last thing on the tab, and one press sends:

1. the survey report;
2. the tags and the group (below);
3. documentation sources not yet in Egeria (as ExternalReferences on the asset);
4. **your own** rating and notes, written in Egeria **as you**. Never anyone else's: another person's rating and notes wait for their own Publish.

If Egeria already records an owner for the repository or database, Publish keeps it and says so. For a repository, the words are beside the report's result on the Publish page. For a database, an owner you enter and sign on the Context tab replaces one that Publish itself wrote earlier. To change any other recorded owner, change it in Egeria.

The band has three lines. Line 1 is one state: **✓ in Egeria · published 10-25 · confirmed**, followed on the screen read here by "◐ behind · 76 annotations · read back 19:47" (Egeria holds a report that is behind the kept survey). The other states, **published 10-11 · not yet confirmed** (no read-back yet) and **◐ published 10-11 · Egeria shows N** (the read-back differs), are the older guide's wording and were not seen on 2026-10-28; not re-verified. **Show in Egeria ▸** opens the report rows Egeria holds (GUID, annotations, Ask about this). Line 2, **next publish**, names the kept survey ("kept survey · 2026-10-28 · 10h ago · 74 annotations · 12 steps ran", "◐ stale 9 of 12 steps are stale (older than their refresh rule)") and lists what the press will send. Line 3 holds the publish button and **Re-survey now →** ("publishes the kept survey, tags, group and your feedback"). A press shows **◔ publishing…** at once; if anything fails, a pop-up says what and why (with **Retry** where a retry can help), and the failed item keeps its "not sent" mark after the pop-up closes. The steps of the press are behind **details ▸**.

**Ratings and notes go to Egeria, public, under your name.** **Decision (project owner, 2026-10-11):** "It goes under the user who is logged in and entering the ratings etc. It is also possible for another user to login and evaluate the same resource and put in different feedback." / "Ratings and notes should be public too."

- **One rating per person.** Your newest rating (stars and message) is your Egeria Rating on the asset; a newer one replaces yours there, as Egeria keeps one rating per person per element. Your earlier ratings stay in RE under **earlier ratings ▸**; RE never deletes them. A comment without stars stays in RE ("kept in RE · no rating").
- **Each journal entry is one Note** in the asset's note log ("Notes on <resource>"). Notes are never edited or deleted: a correction is a later entry. Who you suggested an entry to stays in RE (it is a work-list entry, not Egeria content).
- If Egeria refuses or cannot be reached, the item reads **not sent · <reason>** (or **not permitted · <reason>**) and is sent again only by your next Publish.

**Tags and the group go to Egeria** (the Findable band). **Decision (project owner, 2026-10-10):** "tags should be public", "Use Folio", "Yes, removing a tag removes it in Egeria".

- A tag becomes a **public InformalTag** linked to the resource's asset. RE looks for a tag of that name first and uses it, so everyone's "sales" is one tag in Egeria, not one per person. A new tag keeps the capitals you typed.
- Only a person's Publish sends tags and groups; background publishes (scheduled analyses and the like) never do. If you may not make one of the changes waiting, that item reads **not permitted · <reason>** and the rest still go.
- The resource's **RE group** becomes a **Folio** named `Folio::RE::group::<group>`, with the resource as a member. Changing the group moves the membership at the next Publish; choosing "Ungrouped" removes it.
- **Removing a tag removes that tag from the resource in Egeria** at the next Publish, including the same tag added to it directly in Egeria by anyone: Egeria removes every link between the tag and the resource. The tag itself stays in Egeria, and so does a Folio when you leave or delete a group: RE never deletes either. The owner deletes those elements by hand.
- A failed removal is never sent again on its own, not even by a later Publish: press **retry** on it. Changing a tag or the group needs the same curation rights as other Curate decisions (see the [configuration guide](configuration-guide.md), "Who may curate and publish"); so does deleting a group, which is refused as a whole, naming who, if any member may not leave its Folio.
- Group changes from the CLI (`group assign`, `group unassign`, `group remove`) and from a CSV import need you signed in and take the same check; Egeria's Folio follows at the resource's next Publish.

### Steps that run by themselves

Some questions can only be answered after an earlier step has run. For example, profiling a database's columns needs its schema inventory first. When you ask, Resource Explorer works out what is missing and handles it for you in one of two ways, and **your own choice of tier is the consent**: (not re-verified on 2026-10-28; it needs a press, and nothing here was pressed)

- **Cheap and within what you asked for: it just runs.** The row afterwards says what happened, for example *Ran postgres_schema_and_stats first, then postgres_column_profile.* If a fresh stored result already exists, nothing extra runs.
- **Costlier than what you asked for: it asks first.** The row shows *Answering this needs step → step first*, the estimated time (and whether that is measured from earlier runs or only declared), and why it is asking. Press **Run it** to go ahead, or **not now — nothing has run** to leave it.

If the account for a database can only see part of it, the choice reads **Run it anyway — and say so**; the result is then marked as measured within that account's reach, never as the whole database. **ask for broader access** raises a request to the database owner.

### Asking in the chat rail

The rail reads "ASK · scoped to <resource>", with an **Ask** button and "what would answer this?". The scope shown on the rail replaces the old slug prefix: you do not type the resource's name to scope a question. Since #899 the answer is compiled from the declared extents of the analyses, by question id, so an answer cites the rows of the analysis that produced it. (Not re-verified on 2026-10-28: it needs a question asked, which was not done.)

#### What chat proposes

Chat can propose a journal entry or a request for action (RFA). The proposal is shown under the answer, exactly as it would be saved, with the time it was made and two buttons. The chat rail says that it is waiting, with a link to it:

- **Add** saves it, as you. A request for action goes to the RFA drawer, which shows who confirmed it.
- **Not now** closes the proposal. It can't be added later; ask again to get a new one.

Nothing is saved until you press **Add**. The checks are made again when you press: for example, if somebody has filed the same request in the meantime, nothing is added and the box says why. Only you can answer a proposal made for you.

`resource-explorer chat` in a terminal has no buttons. It shows the proposal and says that nothing was saved; ask again in the chat rail to add it.

**Not built yet in this section:** an Artifacts tab on Understanding, and renderers for seven result kinds; see section 10.


---

## 5. Repositories, databases and file systems

### Repositories

Everything in sections 3 and 4 was written for a repository first: **＋ Find repos**, the header tiles, "Where the docs are", Architecture Recovery, and Curate's three tabs. A repository's Curate "Contents" lists its files and folders; a repository's items go out with the same Publish.

### Databases

**Database access and credentials.** Resource Explorer surveys a database with **the account you give it**, and its answers are only as complete as that account can see. Two things follow.

**What to supply when you register a database.** A read-only account that can see the catalog and statistics. Table data access is not needed yet: Scouting and Discovery work from the catalog alone (structure, keys, comments, row estimates, activity), and Resource Explorer asks for a broader account only when a specific survey needs to read rows, telling you which one and why. Passwords are encrypted at rest and never shown back.

**Logins saved under a name.** Besides the login that everyone uses for a database, you can save one of your own under a name, for example to see what a payroll account can read.

- Choose **with options** on an analysis, or **Use another login for this run** on a survey. Type a login there, for this run only or to save as yours. The same choice appears when a database refuses a login.
- A saved login is yours alone until you press **share**. Then anyone who can run a survey on the database can use it. Nobody is ever shown the password.
- Results say which login they were made with when it was not the one everyone uses. The login's name, its owner and its user are shown to everyone who can see those results.
- Surveys made with different logins are not compared, because each login sees only what it was granted.
- Schedules, publishing and Egeria's own surveys always use the login that everyone uses.
- Saving a login needs an encryption key, which an administrator sets (see the [configuration guide](configuration-guide.md)).

**The credential banner.** After registration Resource Explorer probes what the account can see and shows it persistently on the database, for example *"Connected as egeria_user — sees 6 of 8 schemas; can read 3 of 26 tables; no write access."* Every answer on that database then says whether it was measured completely or **measured within what this account can see**. A count of "3 tables" from an account that can read 3 of 26 is reported as "3 of 26", never as "3". (The banner was not on the header of the databases opened on 2026-10-28, which read "never surveyed · not published to Egeria"; not re-verified on 2026-10-28.)

**When a survey needs more.** A survey that must read rows (column profiling, data-class matching, coverage checks) is not run silently with an account that cannot. Its row says what it needs and offers three choices: run only the parts the current account can answer, pick a broader account already registered for this database, or send a request to the database owner naming the exact grant. Retry appears only when retrying could change the answer.

**Estimates versus actuals.** Numbers taken from the database's own statistics are estimates as of the last time the database refreshed them, and are labeled with that date and how many rows have changed since. Exact counts come from the later, heavier surveys. See [`docs/security-model.md`](security-model.md) for the full model, including how Egeria's own surveys and Resource Explorer's local surveys choose which account to use.

**Curate for a database has the same three tabs as a repository's.** **Describe and publish** has the tags and group, what people say, and the table of results that go to Egeria. **Contents** is where you choose schemas, and where **Publish** is, in view at the top. **Structure** has the glossary terms, data-class matches and quality checks to review. Your choices there are saved as you make them, and go with the next Publish. The sections, as read on 2026-10-28 before they were divided between the tabs, are: **FINDABLE** (RE group, tags); **What gets published** ("Database element c990f349 in Egeria · published 10-24 00:45 · zones: none · everyone visible · 4 schemas chosen …", then its three chips, see "The chips on Curate", section 2, and "▸ Your scope: 4 of 30 schemas known to RE · declared by erinoverview 10-05"); **Glossary terms on tables and columns**; **Data-class rules Egeria applies**; **Logical schema match**; **Quality checks** (for example "1161 proposed · 3 accepted · 311 not established · 227 tables", with Test type, Dimension and State filters and a row per table); **Dependencies**; **PUBLISH TO EGERIA**; and **WHAT PEOPLE SAY**. The **Depth** choice, the **Include / Leave out** table and the publish table of declared measures (#886, with a "writes as" column) were not opened on 2026-10-28 (not re-verified). The database's **By analysis** tab carries **curation coverage** (see "The Analytic Library", section 7).

**Data quality checks.** A PostgreSQL database can be profiled and checked for quality with the **DatabaseQualitySurvey**. You review the proposed checks in the **Quality checks** section of the database's Curate page (Accept | Reject, and **Watch for drift** per table; the Accept and Reject controls and Watch for drift were not opened on 2026-10-28, not re-verified), and the results reach Egeria as QualityAnnotations. The checks are DataOps TestGen's test types, which Resource Explorer runs itself. The whole path, including publishing the accepted checks to Egeria as rules, is in [testgen-integration-guide.md](testgen-integration-guide.md).

### File systems

A file system is registered with a **host** and a **container path** (remote mechanisms are not built, see section 10). **Each of the first four stages has its own survey**, with one button on that stage's **Survey & Results** tab. It says what it will run and what that costs before it starts, and you can also run one step on its own. Any survey can run at any stage.

| Stage | What its survey does |
|---|---|
| **Scouting** | Checks who can read the folder, then lists every file: names, sizes and times only. No file is opened. |
| **Discovery** | Reads the first lines of README-style files, and says what kinds of content and which layouts it sees. |
| **Assessment** | Computes content hashes, suggests and checks layouts, and looks at permissions, duplicate files and file activity. |
| **Analysis** | Profiles the data files, matches data classes, reads README-style files in full, looks at layout signals and what changed since the last walk, and suggests glossary terms. |

**Layout profiles** are on **Assessment**. A layout says which files and folders should be where. Press **Choose layouts…** to pick the ones that describe the folder; Resource Explorer then checks it against them.

- **Publish to Egeria**, there, publishes the layout itself. The folder is published separately, on **Curate**.
- Once a layout is published, **Compare with Egeria** shows what Egeria's own folder survey found beside Resource Explorer's check. It needs a folder that Egeria can read.
- A layout that can't be used is listed with the reason, and can't be chosen.

The results are drawn in these sections, as read on the file system `loading_bay` on 2026-10-28. Each is now under the stage it belongs to:

- **FOLDER SURVEY**, with the reach line: "✓ Egeria can read /deployments/loading-bay · verified 2026-10-25 · led by Egeria's Folder Survey", and **Check again**. The presses are **Run Egeria's folder survey**, **Detail every file** (what it adds to Egeria's survey and its cost are on the line under it), **Publish on Curate ›**, **Profile data files**, **Derive**, **Read narrative files**, **Match data classes** and **Suggest glossary terms**. The price line reads "Egeria's Folder Survey leads here: its run time is Egeria's and is not priced by Resource Explorer; Resource Explorer's last file detail has 134 files". It also says "Egeria writes a file-name CSV inside its container on every Egeria-led survey; Resource Explorer never reads, stores or shows it."
- Counts (Files, Folders, Total size, File types, Unclassified, Last modified, Inaccessible), **FILE TYPES** and **FILE EXTENSIONS**.
- **FILE DETAIL**: "reached the end of every folder it entered", "per-file rows kept · 134 files", "the per-file detail stays in Resource Explorer · measures can be chosen for Egeria on Curate", then Deepest level, Folders with files, Owners, Groups, World-readable, Modes, "Not entered" and "133 files hashed (SHA-256) · files over 10.0 MB are not hashed".
- **HEAVIEST FOLDERS** and **BY DEPTH**.
- **FOLDERS THAT DESCRIBE THEMSELVES**: each folder with the file that describes it and its first words, marked "a proposal · confirm it on Curate".
- **NARRATIVE FILES, READ IN FULL**: "each passage is stated by its file · a proposal, never a fact, until a person confirms it", "kept in Resource Explorer's search index · not published to Egeria".
- **DATA-FILE PROFILES** and a **FILES** table (State, Source, Columns), then **PERSONAL OR SENSITIVE DATA** ("not matched yet").
- **DERIVED FROM THE WALK**: **File Activity**, **File System Change**, **Duplicate Files**, **File System Layout Signals** and **File Permissions**, each marked "derived" with a date and its result ("● measured · …", "○ nothing found · …", "◌ not established · not measured · …") or "not run yet". The library step ids behind them, `fs_activity`, `fs_change_rates`, `fs_duplicates` and `fs_permissions`, are the audit's; the screen shows the names. They run through RE's Files host. Four database steps are Egeria-dispatched; the start-up line counts only those four (ruled 2026-10-28).
- **EGERIA'S OWN SURVEYS**: **Survey Folder** and **Catalog and Survey**, each with what Egeria says about it and **Run again in Egeria →**.

**A database and a file system also have one Publish each**: on **Contents** for a database, on **Describe** for a file system. No other section of Curate has a button that writes to Egeria. A choice you make in a section is saved in Resource Explorer and says that it goes with the next Publish. Both pages list what will go first. An item that can't be sent is named, and the rest still go.

- **A file system's Publish** attaches the root folder, then sends the survey report with every result you have not kept in Resource Explorer, the data-class matches and glossary terms you confirmed, and what is saved on the page: tags, group, documentation sources, and your own rating and notes. A data class or term you confirmed is noted on the file. Once Egeria has surveyed the file and lists its columns, the next Publish also links the column itself; Publish checks for that each time, even with nothing else to send. A column is found by its exact name, so one whose name occurs twice in the file is only noted, and so is a partial data-class match. If you reject it later, the next Publish withdraws the link and the note stays. **Publish on Curate ›**, on the folder survey, takes you there.
- **Browse all layouts**, under **Choose layouts…**, opens the Egeria Portal's list of layouts in a new tab: those that come with pyegeria and those published in Egeria. It is there only when an administrator has set the Portal's address (`EGERIA_PORTAL_URL`).
- **What goes, and what stays.** Results go to Egeria unless you choose **Keep in RE** beside them, in the table of results on **Describe and publish**. Some start as kept, such as dates found in the data. The choice is saved at once, but nothing is sent until you press **Publish**. A result that was published earlier and is now kept stays in Egeria as it was.
- **A layout check on a folder Egeria can't survey** can go to Egeria as Resource Explorer's own result. Its row under "What gets published" has three choices: **Summary** (the score and the counts, with no file names; this is what goes if you choose nothing), **Findings with paths** (also up to 100 of the problems, with their paths) and **Keep in RE**. Each layout has one result in Egeria, and Publish updates it. To take published paths out of the current result, choose Summary and publish. Earlier versions in Egeria's history still list them, and anyone who can see the result can read them there. If paths were published by mistake, choose Summary first, then ask your Egeria administrator to remove the result permanently, with its history. The next Publish makes it again from the choice you have then, so with Findings with paths still chosen the paths would come straight back. Where Egeria can survey the folder, the layout result there is Egeria's own.
- **A database's Publish** sends the schemas you included, the survey report with every result you have not kept in Resource Explorer, the data-class matches and glossary terms you confirmed, and the same saved items. Until you choose a scope, they wait. A match or term you reject after it was sent is withdrawn. A schema you left out and published is archived in Egeria. If you include it again, it isn't sent until you press **Re-include** beside it, next to **Publish**: that makes a new entry in Egeria, and the archived one stays.
- **A confirmed match needs its column in Egeria.** On a first Publish, Egeria may not have listed the columns yet. The match then says it is waiting, and goes with the next Publish. If the column's schema isn't chosen on **Contents**, the match says to choose it first. Matches you confirmed before the database was in Egeria go too: Publish sends Resource Explorer's survey report, which holds them, and that report is their evidence. Only when Resource Explorer has no survey of the database does the page say to run the match again first, with a link to it. Your confirmed and rejected choices are kept.
- **Glossary terms on columns.** The last step of the Analysis survey compares your column names, table names and matched data classes with the glossary terms in Egeria, and lists the terms that fit under **Structure**. **Suggest glossary terms**, on a file system's folder survey, runs just that step. If the survey says that Egeria's copy of it is older, it leaves this step out: press **Run** beside **Glossary Term Suggestions** on **Analysis** instead. Its result there says how many terms wait for you, with a link to **Structure**. Your choices are saved as you press them, and a link takes you to **Publish** on **Contents**. Each suggestion gives its reasons, not a score. Confirm or reject them one at a time: a term with the right name can still mean something else. Draft and deprecated terms, and Resource Explorer's own glossaries, are left out. If the glossary couldn't be read, or only part of it, the page says so, rather than that no term matches, and keeps the suggestions from the last full check: what you confirmed there still goes with Publish.
  - **For a database**, Publish links each confirmed term to its column in Egeria, with your name and the reason. If Egeria doesn't list the column yet, the term waits for a later Publish. If you reject a term later, the next Publish withdraws the link. Links made by other people are never changed.
  - **For a file**, Publish records the confirmed term on the file's entry in Egeria, or in the survey report with the file's path when Egeria has no entry for the file. That note stays in Egeria if you reject the term later, and the page says so.
- **Publishing a database again doesn't repeat Egeria's survey** when the schemas are the same and the last one is known to have finished. Tick **Run Egeria's survey again** to run it anyway.

#### The file-system survey definitions

Besides the stage surveys above, two survey definitions are written for a file system (technology type "File System Directory"):

| Definition | What it does | What it costs |
|---|---|---|
| **Filesystem Scouting Survey** (scouting) | Walks the folder and records counts, sizes, hidden files, links and timestamps. Then, from what that walk stored, says whether the folder has a recognisable structure (a project, a dataset layout, an archive, backups) and how much changed since the previous walk. | Cheap. No file is opened and nothing is written into the folder. |
| **Filesystem Analysis Survey** (analysis) | Walks the folder, then profiles the columns of the data files, reads the narrative files (README and similar) in full into Resource Explorer's search index, proposes matches to Egeria's data classes, and reports which files are cold, which are duplicates, and who can read what. | Opens data and narrative files and hashes files to find duplicates. Nothing is written into the folder, and nothing is created in Egeria: the data-class matches are proposals. |

**Both are Resource Explorer's own walk, and neither runs Egeria's Folder Survey.** When the reach line says Egeria can read the folder, run Egeria's Folder Survey from the **Folder survey** card instead; the definition's walk step then stops and says "Egeria's Folder Survey leads; run it from the file system's folder survey card", and the steps after it report why they could not run. The reach line itself and the survey price are stored states, not steps, so they are in neither definition.

What you see afterwards is the same cards the presses fill, with the same words. A step that has not run shows "Not yet run", never an empty answer. A step that ran and found nothing to read says so in its own words, for example "0 files read in full", so it is not mistaken for a success. The five derived analyses (**File Activity**, **File System Change**, **Duplicate Files**, **File System Layout Signals** and **File Permissions**) need the Analytic Library installed; the generator refuses to write a definition that names one that is not.

**Not built yet in this section:** remote reach for file systems; see section 10.

#### Surveying a folder on another host: what you may need to install

Resource Explorer walks a file system through a **local path**. To survey files that live on another machine, you either copy them to a local folder, or mount the remote folder at a local path. Only one of these ways needs extra software on a Mac:

| How the files reach this machine | Extra software on macOS |
|---|---|
| A local folder, or a copy (rsync, a snapshot or a tarball) | none |
| An NFS or SMB mount | none: macOS has both built in |
| An S3 bucket or other object store | none: Resource Explorer reads it through its own reach mechanism |
| **An sshfs mount** (read the remote folder in place over SSH) | **macFUSE 5.x and SSHFS** |

So install macFUSE and SSHFS only if you want to survey a remote folder in place over SSH. SSH is often the only way in: the remote host needs no file-sharing service and no new open port.

**What to install:**
- **macFUSE 5.5.0 or later**, from [macfuse.github.io](https://macfuse.github.io/);
- **SSHFS 3.7.5**, linked from the same page.

Both packages are signed "Developer ID Installer: Benjamin Fleischer (3T5GSNBU6W)" and notarized. Check before installing: `pkgutil --check-signature <file.pkg>`.

**Use the FSKit backend.** Mind the two macOS versions involved:
- **FSKit itself needs macOS 15.4 or later.** macFUSE's wiki: "FSKit … has been introduced in macOS 15.4".
- **A read-only mount (`rdonly`) with FSKit needs macOS 26.4 or later.** macFUSE 5.5.0's release notes: "Add support for read-only mounts on macOS 26.4 and later."
- **On macOS 15.4 to 26.3, the mount is not read-only on the Mac side,** even with `rdonly`. Only the remote side's read-only sftp-server (`-R`, below) then stops writes. Keep `-R` on every mount.

FSKit needs **no kernel extension, no reboot into Recovery and no "Reduced Security"**.
- Ask for it on every mount with `-o backend=fskit`.
- If macOS shows "System Extension Blocked" or asks to allow a kernel extension, decline. That is the older kernel backend.
- The first mount may ask you to enable the extension in **System Settings → General → Login Items & Extensions → File System Extensions**.

**Mount read-only, then register the mount point as an ordinary local file system:**

```
mkdir -p ~/mounts/<name>
sshfs <user>@<host>:<remote folder> ~/mounts/<name> \
  -o backend=fskit,rdonly,reconnect,volname=<name> \
  -o sftp_server="/usr/lib/openssh/sftp-server -R"
```

- `sftp_server=… -R` makes the remote side read-only as well. The path shown is the usual one on Ubuntu or Debian.
- Unmount afterwards with `umount ~/mounts/<name>`.

**What a mount is expected to change** (from the design, not yet measured). The survey reads the remote files over the network, so expect:
- **ctime:** SFTP carries no change time, so the ctime Resource Explorer records may be synthesised;
- **owners and groups:** they may show the remote numeric ids, or ids remapped by sshfs.

Modification times and permission modes should come through unchanged. Until a file system records how it is reached, put "sshfs mount of <host>:<path>" in its display name.

**A known install snag.** If `sshfs` reports "command not found" after the install, check `ls -ld /usr/local/bin`. On one Mac the installer left that folder readable by root only (`drwx------`). Restore it with `sudo chmod 755 /usr/local/bin`.

### Open data

Datasets found through an open data portal are resources too. To find and import one, follow [Find a new data source](walkthrough-find-a-new-data-source.md). A dataset's page answers the questions people ask first: may we use it for our purpose, is it kept up to date, and what does it really cover?

When you publish a dataset, Resource Explorer records its publisher and license. If Egeria has no license type for that license, it asks whether to add one, with the address of the license's text when it knows it. If you say no, the license is kept as text. Afterwards, "Has this resource already been cataloged in Egeria, and when?" is answered from that publish. Resource Explorer doesn't check there whether Egeria holds the dataset from another source.


---

## 6. Publishing to Egeria

Publishing is always a **person's act**: a button press by someone signed in, and the changes are written as that person. Nothing publishes itself because you accepted a finding or made a choice.

What a press can send, by where it comes from:

| From | What Egeria receives | Where you press |
|---|---|---|
| The survey you already kept | A survey report on the resource's asset, with its annotations (measurements and observations) | Curate, **Describe and publish**, bottom |
| Tags and group | Public tags and a Folio for the group | Same Publish |
| Documentation sources | External references on the asset | Same Publish |
| Your ratings and notes | Your rating and your notes on the asset, under your name | Same Publish |
| Files, folders, schemas and tables you included | Each becomes its own asset related to the resource | Chosen on **Contents**; they go with the same Publish, which for a database is on that tab |

Three things to know:

- **No zone is added by RE.** What you publish follows your deployment's normal rules unless its administrator configured a zone. A creator-only investigation's output is the exception (see "Who can see an investigation, and private investigations").
- **Draft is a status, not a place.** A finding you have not accepted is a draft; it is not held in a separate zone. The old draft zone was retired on 2026-10-08.
- **Egeria rolls forward.** RE does not undo a publish. Removing a tag removes its link; a corrected note is a later note; elements RE created stay in Egeria until the owner deletes them by hand.

### After a press

The page shows a short cue (**publishing…**) and then what Egeria reports back (**✓ in Egeria · published 10-11 · confirmed**, or a plain statement of what failed). A word on screen comes from what was read back from Egeria, never from the fact that you pressed a button. The three chips on a database page say the same in three places (see section 2): what Egeria holds, and **not checked since <time>** when RE has not asked lately. The identity is shown on your notes ("as <your user id>").

### What a database's survey report carries

A database's survey report in Egeria holds one annotation per finding. Which findings are included depends on how the report was published.

| Published by | What the report includes |
|---|---|
| **Running a Survey Definition** on the database (from Discovery, or `database survey-definition`), when it ran column profiling | The schema inventory, statistics, views and operations it measured, **and** the column-profiling results: one **DataClassMatch** annotation per column checked, one **ColumnValueSample** annotation recording how that column was sampled, a **ReferenceDataMatch** annotation for each low-cardinality column compared with a reference set, the JSON and XML column profiles (**NestedSchemaProfile**, **NestedColumnSample**), and any request for action (for example "propose a Data Class" for an unmatched column that follows a clear pattern). |
| **Publish** on the Curate page, or `database survey --egeria` | The survey you kept: schema inventory, statistics and views, **and** the latest stored data-class and reference-data verdicts (the ones shown on the **Data Class Match** and **Reference Data Match** cards), with their requests for action. The JSON and XML column profiles are not sent from here yet; a Survey Definition run sends those. |

What to expect from the column-profiling annotations:

- **Every column checked gets an annotation, not only the matches.** Each DataClassMatch annotation names its verdict:

  | Verdict | Meaning |
  |---|---|
  | `matched` | the column matches a Data Class |
  | `partial_match` | the column partly matches a Data Class |
  | `no_match` | the column matches none of the Data Classes it was compared with |
  | `unmatched_patterned` | no Data Class fits, but the values follow a clear pattern, so a new Data Class is proposed as a draft |
  | `inconclusive` | the sample could not settle a verdict |
  | `not_sampled` | no values were read from the column, so nothing was established; this is never "no match" |
  | `no_candidates` | Egeria had no Data Classes to compare against, or they could not be read |
  | `not_applicable` | the column cannot be sampled, for example a column of a view |

  A report on a wide database therefore carries many annotations, roughly two or three per sampled column.
- **The sample is stated, not implied.** Each ColumnValueSample annotation records the strategy, how many rows were read, out of how many, the seed and the date. A match is a statement about that sample, not about every row.
- **From Curate's Publish, the verdicts come from the latest stored batch, which may be older or newer than the survey you kept.** The **next publish** line names the batch, for example "data-class verdicts · 42 columns · measured 10-19". Each verdict says when it was measured, verdicts for columns no longer in the kept inventory are not sent (the press says how many), and a newer batch is published as new annotations rather than replacing the old ones.
- **A verdict is linked to its column when the column is in Egeria.** For a schema you committed on the **Contents** tab, Egeria's cataloger created the column elements, and each verdict is linked to its column (`AssociatedAnnotation`), once. For other schemas the verdict stays on the report, named by its column path.
- **Reports published before 2026-10-19 do not have these annotations.** Until then, column-profiling results were built but never sent. To add them, run the Survey Definition again; RE does not alter earlier reports.

### A re-run re-links, it does not duplicate

Since the profile reshape (#847, #859), a re-run re-links unchanged annotations and creates only the changed ones. The audit's card line reads "N measures published · M changed since <time> · K re-used"; the Curate band on a repository reads "reused the report already in Egeria" after a press. (The measures card line was not seen on 2026-10-28; not re-verified.)

### Scores in Egeria

Repository health, the FOSS scorecard and the SQL view complexity rating are published as Egeria **QualityAnnotations**. Egeria's QualityAnnotation has room for one whole-number score, and RE's ratings are several named numbers (for example `activity`, `community`, `freshness`, or `complexity_score` and `join_count`). So RE puts them in the annotation's **JSON properties**, under `qualityScores`, as numbers. (not re-verified on 2026-10-28; this is a claim about the code)

- **Read the scores from `qualityScores` in the JSON properties.** Egeria's own `qualityScore` field is not set by RE and shows `0`; that `0` is "not filled in", not a score of zero.
- **Reports published before 2026-10-19 hold no scores in Egeria.** Earlier versions sent the scores in a field Egeria does not have, and Egeria discarded it without an error. Publishing the resource again sends them.

**Not built yet in this section:** nothing; see section 10.


---

## 7. Extending and customizing

You can add or change a lot **without touching Resource Explorer's code**. Each row says how, and where the change appears.

| You add or change | How | Where it appears |
|---|---|---|
| An analysis (library step) | a package with a StepManifest and a declaration (result kind, measures with unit and as-of, absence sentences, chat extents, confidence form, optional Egeria type), installed as a `pyegeria.analytics` entry point: installing it registers it, and a report spec lists it by its registered name (a spec cannot run a step: [Inputs by role](extending-with-analyses.md#inputs-by-role-pyegeria-6226)) | the resource's **Survey & Results** tab; its questions' headlines; Chat answers citing its rows; the Curate publish table row with "writes as" |
| A question | a row in resource_questions.csv (or Admin › Question Catalog's add) naming its stage, kinds, purposes, perspectives and answering analysis; the generator refuses a bare step name or a kind with no adapter | the stage's Questions tab, ordered by purpose |
| A perspective or a purpose | Dr.Egeria valid-value lists (purposes suggestive, free text kept) | the **PERSPECTIVE** row under the strip; Investigation purposes; "NOT AMONG THIS INVESTIGATION'S PURPOSES" |
| A survey definition | a Dr.Egeria document naming steps and scoped-by questions | the Survey & Results tab's definitions |
| Settings | Admin › Configure (value-profile share, annotation types, API fetch addresses, Egeria mounts, groups) | the cards' words and thresholds |
| A file-system reach | registration with host and container path (remote mechanisms: designed, not built) | the folder survey's reach line |
| A dashboard | Dr.Egeria Report and Dashboard Sheet (designed for RE in #903; built in the Portal today) | the Portal's local dashboards; RE's Dashboards tab when built |
| An open-data portal | Admin › Open data; the walkthrough is [Find a new data source](walkthrough-find-a-new-data-source.md) | the Open data list and its shortlist |

### An analysis

The extension is a *declaration*: a small package says what its result is, which measures it makes (each with a unit and an "as of"), the sentence to show for each absence (the words in section 2), which questions it answers, how confident it is, and, optionally, which Egeria annotation type its measures write as. RE reads the declaration; it needs no change. To build one, follow the [tutorial](../../trellis-analytics/docs/TUTORIAL-ADD-AN-ANALYTIC-STEP-2026-10-30.md); every field is in the reference, [extending-with-analyses.md](extending-with-analyses.md). The first worked example is `fs_permissions` on the `loading_bay` file system; its walk is [Add your own analysis](tutorial/05-add-your-own-analysis.md) in the tutorial.

### A question

A question is a row in `resource_questions.csv`: its stage, resource kinds, purposes, perspectives and the analysis that answers it. The generator refuses a row whose answering analysis is a bare step name or whose kind has no adapter. The same add is available under **Admin › Question Catalog**. The new question appears on its stage's Questions tab, ordered by purpose, and its id never changes afterwards.

### A perspective or a purpose

Perspectives and purposes are Dr.Egeria valid-value lists. Purposes are suggestive: free text is kept (see "Purposes", section 3). The perspective list drives the sidebar filter.

### A survey definition

A survey definition is a Dr.Egeria document that names the steps to run and the questions they are scoped by. It appears among the definitions on the resource's **Survey & Results** tab.

### Settings

**Admin › Configure** holds the settings that change the cards' words and thresholds (section 8).

### A file-system reach

You register a file system with a host and a container path. The folder survey's reach line then says whether Egeria can read it. Remote mechanisms are designed and not built.

### A dashboard, an open-data portal

A dashboard is a Dr.Egeria Report and Dashboard Sheet. The design for showing them inside RE is #903; today they are built in the Portal. Open data portals are built: register one in Admin, then follow [Find a new data source](walkthrough-find-a-new-data-source.md), which goes from a data request on an investigation through search, shortlist, scout, profile and publish.

### The Analytic Library

The **Analytic Library** is a set of small, installable analyses that sit beside Resource Explorer's own. Each one is either a **routine** (it reads and counts) or a **step** (it can be part of a survey). Every result carries its own **state word**, one of *measured*, *nothing found*, *not established* or *not applicable*, so "we looked and found nothing" never looks like "we could not look". The library's guide for people who write them is the [egeria-trellis-analytics README](https://github.com/odpi/egeria-trellis-analytics#readme).

Where you meet it:

- **Curate → By analysis** (for a database) shows **curation coverage**: how many of the database's schemas are published, not yet published, or blocked, with a **which** link that lists the names. The state word sits beside the counts. If the count could not be made, you see the state and the reason, not a table of zeros.
- **The Egeria Portal** has a tile named **Resource Explorer - Curation Coverage** (`re_analytics.re_curation_coverage_tile`). It is not a Trellis library tile and trellis is not installed in the Portal. The tile asks Resource Explorer's API (port 8810 by default) for the coverage as the viewer, turns any failure into `not_established` with a reason, and its run form asks for a required `slug`. A live render of the tile is a follow-up.
- **Other steps** an administrator installs show up as extra analyses on the resource, tagged with the stage they belong to. If a step's package can't be loaded, its analysis reads **not available** with the reason, and every other step still works. **Admin > Observe > Analytic steps** lists the steps that loaded and any that didn't.
- **From Egeria**, once the owner has declared a step to Resource Explorer's engine (for example `ResourceExplorerSurvey::re-database-staleness`), starting it on a database in Egeria runs the step in Resource Explorer. The results appear as a survey report in Egeria and in the database's Understanding list, beside *Resource Explorer: derived checks*.

**Not built yet in this section:** remote reach and Dashboards in RE; see section 10.


---

## 8. Admin

Opened from **Admin** in the header. The dialog reads: "System configuration — not something a user does to curate a specific resource, so it lives here rather than under one of the eight intents." It has four pickers:

- **CONFIGURE**: **Annotation Types** (the registry of metadata annotation schemas and their mapping to Egeria's property classes, with **+ Register annotation type**), **Groups**, **Repository discovery sources**, **Question Catalog**, **API fetch addresses**, **Value profile settings** and **Egeria's mounts**.
- **RECONCILE**: **Egeria Alignment**, **Egeria Links**, **Publish Queue** and **Repair**.
- **OBSERVE**: **Prefect**, **Analytic steps**, **Feedback** and **Logs**.
- **OPEN DATA**: **Data portals**, **Portal directories** and **Open data**. This is where a portal is registered; the walkthrough [Find a new data source](walkthrough-find-a-new-data-source.md) starts after that.

**Groups** is headed "Resource Groups": "Group repos, databases and filesystems that belong together (e.g. one product's resources). Deleting a group never deletes what's in it — members return to Ungrouped." It has **+ NEW GROUP**, **SUGGESTED GROUPINGS** ("Nothing is grouped automatically; review and apply.") and **ASSIGN A RESOURCE TO A GROUP**. Each group with members is a Folio in Egeria (see Curate); deleting a group removes each member from the Folio at that member's next Publish, and the Folio itself stays in Egeria for the owner to delete by hand.

**Data portals** lists the registered portals, each with its API, its cost line and when it was registered. **Register** takes a name, the API (CKAN, DCAT-AP or Zenodo), the base URL and an optional API key; **Check** reads the portal and says whether it answers. **Suggested portals** is the shipped list (`open_data_portal_seeds.yaml`): each row has one **Add**, which checks reach and registers that one portal as you. The list is offered, never applied, and there is no add-all. On a fresh install, **＋ Find open data** shows the same list, open, so the first portal can be added from there. Any signed-in user can add a suggested portal from Find, not only an administrator. **Portal directories** registers a directory of portals and lets you choose which of its portals to register; a portal registered for later has no search until its API is one RE can read. **Open data** lists the imported datasets.

**Repository discovery sources**: "a saved GitHub search, or a curated list of repos (for foundations that spread projects across many orgs, like Eclipse, or your own enterprise repos). Running a source only shows candidates for review here — it does not register anything until you pick which ones and confirm." Each source has **▶ Run**, **🔄 Refresh** (list sources) and **🗑 Delete**; **+ ADD A SOURCE** offers Search & save, Manual list and Quick add.

(Annotation Types, Groups and Repository discovery sources were opened on 2026-10-28. Question Catalog, API fetch addresses, Value profile settings, Egeria's mounts, Egeria Alignment, Egeria Links, Publish Queue, Repair, Prefect, Feedback and Logs were not opened; not re-verified.)

The old Schedules monitoring page is replaced by **⏱ Schedules** under Automate.

---

## 9. The CLI

The CLI caches a session so you are not asked on every command (CLI; no screen):

```bash
uv run resource-explorer login              # prompts for your password
uv run resource-explorer logout
```

Commands that read local data (`list`, `ask`, `runs list`, a plain `survey`) work without a session. Commands that reach Egeria (`survey --publish`, `egeria-recheck`, `curate materialize`, `analysis run --publish`) need a live session and say so in one line if you do not have one:

```
session expired at 14:07, run `resource-explorer login`
```

```bash
# Survey a repo
uv run resource-explorer survey my-repo

# Survey and publish to Egeria
uv run resource-explorer survey my-repo --publish

# Register, list, and survey file systems
uv run resource-explorer filesystem register my-data --local-path ~/data --canonical-path file://shared-nfs/data
uv run resource-explorer filesystem list
uv run resource-explorer filesystem survey my-data            # local walk and profiling
uv run resource-explorer filesystem survey my-data --egeria   # survey and publish to Egeria

# Interactive chat
uv run resource-explorer chat

# Ask a one-shot question
uv run resource-explorer ask "how many files does my-repo have?"
```

---

## 10. Not built yet

Each item is a design, not a screen. The date is when this list was last checked against the app.

| Item | Where it is designed | Checked |
|---|---|---|
| Renderers for seven result kinds (the screen says "planned, not built yet") | `DESIGN-DECLARED-EXTENSIBILITY-RENDERING-CHAT-CONFIDENCE.md` | 2026-10-28 |
| Dashboards inside RE | `DESIGN-LOCAL-DASHBOARDS-DECLARED-ANALYTICS.md` (#903) | 2026-10-28 |
| Remote reach for file systems | `DESIGN-FILES-REMOTE-REACH.md` | 2026-10-28 |
| An Artifacts tab on Understanding | `DESIGN-ARTIFACTS-VIEW-AND-DOC-LINKS.md` | 2026-10-28 |
| The winnowing bench (winnowing columns on a work list, #843) | `DESIGN-WORK-LISTS-WINNOWING-AND-MIXED-KINDS.md` | 2026-10-28 |
| Mixed-kind work lists | `DESIGN-WORK-LISTS-WINNOWING-AND-MIXED-KINDS.md` | 2026-10-28 |
