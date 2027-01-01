# Trellis 6.4: Resource Explorer and Egeria Advisor

This release makes Resource Explorer calmer to use and clearer about what it knows:

* **It opens on Home**, which gives each resource one reason it needs you and one button to deal with it.
* **You can say how a store of files should be laid out**, check it, publish that layout to Egeria, and compare what
  Egeria finds with what Resource Explorer finds.
* **You can ask of open data** whether you may use it, whether it is kept up to date, and what it really covers.
* **You can extend it** with your own analyses, layouts, surveys, questions, reports and open data sources.
* **It says what is missing.** "Not measured", "not run" and "none found" are different answers, and now look different.

All of Trellis is a **Tech Preview**: Resource Explorer, Egeria Advisor and Trellis Studio. They are changing quickly, and
your feedback shapes where they go next.

This release needs **Egeria 6.4** and ships with **pyegeria 6.4.0**. If you are on Egeria 6.3, upgrade Egeria first. For the changes to the Egeria platform itself,
see the [Egeria release notes](https://egeria-project.org/release-notes/latest/). Please read the
[upgrade notes](#upgrade-notes) before you upgrade.

## Try it

- **Live demo**: try both at [egeria.pdr-associates.com](https://egeria.pdr-associates.com) without installing anything.
  Register for free, pick a Coco Pharmaceuticals persona, and open Resource Explorer or Egeria Advisor from their tiles on
  the Portal home page.
- **Run it with Egeria Workspaces**: see [Deploying Trellis with the QuickStart](docs/deploying-trellis-with-quickstart.md)
  and [QUICKSTART.md](QUICKSTART.md).
- **Learn Resource Explorer**: work through the [tutorial](packages/resource-explorer/docs/tutorial/).

---

## A calmer Resource Explorer

- **Home** lists your resources with one plain line each. "Needs you" groups them by what to do, and you can survey or
  match a whole group at once after seeing what it will take.
- **Check for changes** asks whether a resource has changed since its last survey, without surveying it: from Home, for a
  whole work list, or on a schedule.
- **One Publish.** For a repository, one press publishes the report, what you curated and the architecture, in order. It
  keeps going if you leave the page.
- **Pages update themselves** when a run ends.
- **Chat proposes, you confirm.** Chat can propose a journal entry or a request for action. You see exactly what would be
  saved, and confirm it with a button.
- **Survey & Results** is one tab in each stage, for repositories, databases and file systems: the survey on top, what it
  found below.
- **Your choices are recorded**, with the change each one made, and you can say why you made them.

## File systems and their layouts

- **A survey for each stage**, from a first look at names to full analysis. You see what each will cost before it starts,
  and the default walk opens no file.
- **Layout profiles** describe what should be where, for example in a store of simulation results. Resource Explorer can
  suggest profiles from the names it finds, and you can add your own. It tells you if a layout starts at a folder further
  down.
- **Publish a layout to Egeria** and Egeria's own folder survey checks the folder against it too. Resource Explorer shows
  what Egeria found, next to its own check of the profile you chose.
- **Browse all layouts** opens the Egeria Portal's list of layouts from the place where you choose one, when an
  administrator has set the Portal's address.
- **Folders that deserve to be resources of their own** are suggested, and one press makes them so.
- **Where Egeria can't read a folder**, Resource Explorer's own layout check can go to Egeria instead: a summary, or the
  problems with their paths.
- **S3 folders** are made in Egeria as Amazon S3 Folder, with the names that lineage uses, so both describe one entry.
- **Discovery says how many files a folder holds**, and names any sub-folders too small to compare with a layout.
- **Network drives**: owners, permissions and access times that a network drive can make up are shown as "not measured".

## Open data

- Open datasets now have their own pages, and can belong to an investigation.
- Three checks answer the questions people ask first: **may we use it for our purpose**, **is it kept up to date**, and
  **what does it really cover?** The last compares the period and places in the data with what the publisher says.
- A dataset's page says whether it was already published to Egeria from Resource Explorer, and when.
- `od_usable`, an example add-on, judges a list of datasets against a need you set.

## Repositories and databases

- A repository that has moved, or points to another one, says so and offers to add it.
- Surveys record which branch or tag they read.
- Repository results no longer show a 0 for something that wasn't counted, or "not yet run" beside a result.
- When Egeria surveys a database server, you can see which databases gave no result or only part of one, and why.
- You can confirm or reject the kinds of data found in a database's columns. The confirmed ones go to Egeria
  with the database's next Publish.
- **Glossary terms are suggested** for the columns of databases and files, from their names. The ones you confirm are
  linked in Egeria with the next Publish.
- **Use the right login for the job.** Save a database login under a name, use it for a run, and share it without showing
  the password. Results say which login they were made with. If a database refuses a login, you can try another.
- A database shows which engine and version its server runs, and the version is recorded in Egeria.
- What someone withdrew in Egeria is left alone: Publish no longer brings back a data class link, a quality rule or a
  glossary term link that a person deprecated.
- A database and a file system each have **one Publish**. It sends everything you chose, confirmed or saved on the page:
  measures, data-class matches, tags, group, documentation sources, and your own rating and notes. The page lists what
  will go first, then says what went and what didn't.

## Privacy and permissions

- What a person may do comes from their **security groups in Egeria**.
- Someone who isn't signed in sees nothing private, and other people's private investigations stay out of lists, activity
  and runs.
- Every way of starting, changing or removing something checks who is asking.

## Extend it

You can add to Trellis without changing its code:

- **Analyses.** Write an analysis as a small Python package and install it. Its results appear with the built-in ones, with
  a Run button and the question it answers. If it can't measure something, the page says why, in your words. Start from one
  of the 13 example steps, and follow the
  [tutorial](packages/trellis-analytics/docs/TUTORIAL-ADD-AN-ANALYTIC-STEP-2026-10-30.md), which takes about an hour.
- **Layout profiles.** Describe how your own folders should look. Usually you extend a profile that comes with Trellis, and
  change only what differs. See [the settings](packages/resource-explorer/docs/configuration-guide.md).
- **Surveys and questions.** Choose the steps of a survey in a Dr.Egeria document. An analysis you add can bring its own
  questions. See [Extending and customizing](packages/resource-explorer/docs/user-guide.md#7-extending-and-customizing).
- **Open data sources.** CKAN, DCAT-AP and Zenodo portals are built in. A package can add
  [an adapter for another kind](packages/resource-explorer/docs/open-data-adapters.md).
- **Reports and dashboards.** Build report specs and dashboards in Egeria Advisor, and keep them in Egeria.

If you run Trellis in containers, build your own image with the package in it. A package installed in a running container is
lost when the container is replaced.

Admin > Observe > Analytic steps lists the analysis steps that packages add. If a package can't be loaded, the page says why,
and the others still work.

## For administrators

- Both images run under an arbitrary user id, as OpenShift requires, and database schema changes can be applied as a
  separate step.
- Resource Explorer can send OpenLineage events through its own Egeria connection.
- New configuration guides for [Resource Explorer](packages/resource-explorer/docs/configuration-guide.md) and
  [Egeria Advisor](packages/egeria-advisor/docs/configuration-guide.md) list every setting.

---

## Known issues

- **Directory Layouts lists at most 100 violations for a folder** by default. The count is the true total, and the page
  says when the list is shorter.

---

## Upgrade notes

- **Egeria 6.4 is required.** If you are on Egeria 6.3, upgrade Egeria first, then Trellis.
- **Results now go to Egeria unless you keep them in Resource Explorer.** Before, a result went only if someone chose to
  publish it. After the upgrade, a file system or database that is already published offers the results its report doesn't
  hold yet. Look through the list before you press Publish, and choose **Keep in RE** for what should stay. Choices made
  earlier are kept.
- **Update the surveys in Egeria after you upgrade**, if your Egeria kept its data. Resource Explorer keeps its surveys in
  Egeria, and the older ones don't have the new steps: Glossary Term Suggestions doesn't run with the Analysis survey, and
  the Database Discovery survey isn't offered. Run `resource-explorer repair update-surveys --check` to see what is
  missing, then the same command without `--check`. Until then, each survey says which steps it leaves out.
- **Add the login to owners written by an earlier release**, if your Egeria kept its data. Publish now records the owner's
  login with the owner. Run `resource-explorer repair owner-logins` to see which owners it would complete, then the same
  command with `--apply`. Run it once for each Resource Explorer that publishes to this Egeria.
- **pyegeria 6.4.0 is the version this release ships with**, for Resource Explorer, Egeria Advisor and Studio. Older
  versions don't work with it. Run `uv sync` from the workspace root.
- **Publish Lakehouse and BIDS layouts again** if you published them with an earlier pyegeria. On the file system's
  Assessment page, under Layout profiles, press Publish to Egeria, then run Egeria's folder survey. Until you do, Egeria
  goes on checking the older layout. The older Lakehouse layout reports problems that aren't there, and the older BIDS
  layout misses real ones, because it checks only the files the top folder must have.
- **Publish a layout of your own again** if it requires a folder that has a pattern under `path_grammar` but isn't in any
  `allowed_only` list. Earlier versions of pyegeria published that folder as a file, so Egeria reported it as missing.
- **Give administrators and curators their groups in Egeria.** Resource Explorer no longer takes a role from the Portal.
  Add people to the security groups `ResourceExplorerAdmins` and `ResourceExplorerCurators`; everyone else is a user. The
  role is read at sign-in, so people who are signed in must sign in again.
- **When no sign-in key is set, the app makes one and keeps it.** This applies to Resource Explorer and Egeria Advisor when
  neither `TRELLIS_JWT_SECRET` nor the app's own setting has a value. People may need to sign in again after the upgrade. If
  the app can't keep a key, it doesn't start and says what to set. In a container, keep `/app/data` on a volume. To let
  one sign-in work in every app, set the same `TRELLIS_JWT_SECRET` in each, or start them with `./trellis-up`.
- **Repositories published by 6.3 are not converted.** A repository is now a source control library in Egeria instead of a
  plain asset. Publish your repositories again after you upgrade. **If you are moving from 6.3, ask us on the
  [Egeria Slack](https://lfaifoundation.slack.com/join/shared_invite/zt-o65errpw-gMTbwNr7FnNbVXNVFkmyNA#/shared-invite/email)
  first** and we will help.
- **Reinstall any Analytic Library steps you added yourself**, including the example steps if you installed them outside
  this workspace. The 6.3 versions don't accept the library this release uses (0.9).
- **Expect fewer data-class matches.** A column name alone, or a value such as any date, no longer counts as a match.
- **A survey you wrote may now be refused.** If several links with guards lead into the same step, Resource Explorer no
  longer runs the survey, and tells you which step and guards. It would not have followed those guards the way Egeria does.
  Give that step one incoming link, or use `Any` for all of them. The surveys that come with Resource Explorer are not affected.
- **Set an encryption key for saved database logins** (`TRELLIS_DB_CREDENTIAL_KEY`). Saving a login under a name needs one. On
  an existing installation, copy the saved logins before you start Resource Explorer with the key, then run
  `resource-explorer repair move-saved-logins` to move them to it. That copy is the only way back. The
  [configuration guide](packages/resource-explorer/docs/configuration-guide.md#postgresql-databases) has the commands to copy
  them, move them and put them back.
- **A database catalogued before it had a login:** saving its login, or publishing it again, now lets Egeria use that login.
- **Sign in before you run a survey definition from the command line**: `resource-explorer login`. Scripts that don't will
  stop with exit code 2.
- **`POST /api/databases/{slug}/publish` is retired** and answers 410. Scripts should choose what to include, then use
  `POST /api/catalogue-scope/{slug}/commit`. It publishes with the database's stored login; a different login can't be given.
- **Publish a layout again after you change its profile.** The changed layout is a new one in Egeria.
- **`RE_FS_DATA_CLASS_PUBLISH` is no longer read.** The data classes you confirm for files go to
  Egeria with the file system's **Publish**.
- **Phoenix is no longer installed with Trellis.** If you use it, run it as its own program:
  `uvx --from arize-phoenix==23.2.0 phoenix serve`. It keeps the traces you have and upgrades them when it first starts, so
  copy `~/.phoenix` first if you might want to go back.
- **Old service-account setting names still work in 6.4**, with a warning, and will stop in a later release. Use
  `RE_DAEMON_USER_ID` and `RE_DAEMON_USER_PASSWORD` for Resource Explorer, and `EA_DAEMON_USER_ID` and
  `EA_DAEMON_USER_PASSWORD` for Egeria Advisor.
- **Inventory exports are now version 2.** Version 1 backups can still be verified.
- **A large generated file was removed from the repository** (21 MB, in Egeria Advisor's `cache` folder). Nothing used it. It
  is still in the git history, so a full clone is no smaller.

## Where the detail lives

The full list of changes is in [CHANGELOG.md](CHANGELOG.md). The notes for the previous release are with the
[6.3 Tech Preview](https://github.com/odpi/egeria-trellis/releases/tag/v6.3-tech-preview).
