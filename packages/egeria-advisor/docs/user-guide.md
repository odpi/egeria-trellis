# Egeria Advisor: user guide

Egeria Advisor is a chat assistant for Egeria. It answers questions about Egeria and pyegeria from their documentation and code, runs and builds reports against your Egeria, and helps you plan and carry out governance work. To install and configure it, see the [configuration guide](configuration-guide.md).

## Who it is for

- **People learning or using Egeria** who want explanations, examples and the right command.
- **Researchers, scientists and engineers** looking for open data, file systems and code repositories, who want to find what Egeria knows about them.
- **Data stewards, curators and analysts** who run reports and build dashboards.
- **People doing governance work** who want a plan they can check before anything changes in Egeria.
- **Developers using pyegeria** who want code that fits.

Advisor works with your own Egeria sign-in, so what it reads from Egeria is what you may read.

## Signing in

- **In the browser:**
  1. Open Advisor. By default it is at `http://localhost:8880`.
  2. Sign in with your Egeria user id and password. If you came from the Egeria Portal and Portal sign-on is set up, you are signed in already.
- **On the command line:** run `egeria-advisor login` once, then `egeria-advisor logout` when you are done.

## Asking a question

1. Type your question in the box.
2. Optionally, choose **As:** to say what role you are asking in, so answers suit that role. "Anyone" is the default.
3. Optionally, choose an **Intent:** button to say what you want. **Auto** lets Advisor decide.
   - **Explain**: what something is and how it works.
   - **Show me**: how to do something with pyegeria, with example code.
   - **Inspect**: look into the code itself.
   - **Run Report**: run a report against your Egeria.
   - **Act**: run a Dr.Egeria command or a one-off query. Advisor shows you what it will run and writes nothing until you confirm.
   - **Create**: start a new governance plan or report spec.
   - **Troubleshoot**: work out why something is failing.
4. Read the answer. Answers from documentation and code cite their sources. When Advisor is unsure what you meant, it offers choices to narrow the question.

The **Recent** tab lists your earlier questions and sessions. The [prompt patterns guide](user-docs/PROMPT_PATTERNS_GUIDE.md) has ready-made questions for each role and intent.

## Reports and report specs

- **Reports** tab: browse the reports available to you and run them. Reports run as you, against your Egeria.
- **Report specs**: build a spec, edit it on the **Report Canvas**, and publish or withdraw it in Egeria. Advisor keeps its copy of published specs up to date with Egeria.

The [report spec guide](user-docs/REPORT_SPEC_GUIDE.md) describes building specs, but it was written before the spec format changed and is being revised. For writing specs, Reports and dashboard sheets through forms with a preview, use Trellis Studio, which embeds Advisor's chat as a side panel.

## Literate Governance plans

The **Plans** tab turns a task in plain language into a plan you can read and check before anything happens in Egeria.
1. Describe the task.
2. Advisor drafts a plan on the **Plan Canvas**: each step in plain language, with the Dr.Egeria command behind it.
3. Edit the plan and validate it. When you run it, Advisor shows you the commands and runs nothing until you confirm. It then checks each step's result.
4. Plans are versioned. You can retry a step, fork a plan, save it as a template, or move it to the trash.

On the command line, `egeria-advisor-plans list`, `show`, `edit`, `execute` (with `--dry-run`) and `versions` do the same. The [Literate Governance guide](user-docs/LITERATE_GOVERNANCE_GUIDE.md) explains the approach in full.

## Dashboards

The **Dashboards** tab shows the dashboard sheets held in Egeria that you may read. You can view a sheet, run its reports, and author a new sheet.

## Giving feedback

Rate an answer with the buttons under it. Your rating, and any comment, goes to the Trellis feedback store, where administrators review it.

## The admin page

Administrators can open `/admin`. It shows:
- the health of each knowledge-base collection;
- re-indexing and repository updates;
- maintenance jobs;
- plan statistics;
- report-spec sync.

The [configuration guide](configuration-guide.md#identities) says who counts as an administrator.

## The command line

| Command | What it does |
|---|---|
| `egeria-advisor "your question"` | Asks one question and prints the answer. |
| `egeria-advisor -i` | Starts an interactive session. `-a` starts one with the conversational agent, which keeps the conversation history. |
| `egeria-advisor login` / `logout` | Signs the command line in to Egeria, or out. |
| `egeria-advisor-plans ...` | Lists, shows, edits, runs or versions plans. |

Run `egeria-advisor --help` for every option. The [CLI guide](user-docs/CLI_GUIDE.md) has more examples; its install steps are out of date, so install as the [configuration guide](configuration-guide.md#install-and-run) says.

## Topic guides

These guides in [`user-docs/`](user-docs/) cover using Advisor. The setup guides are listed in the [configuration guide](configuration-guide.md#topic-guides).

| Guide | What it covers |
|---|---|
| [Prompt patterns](user-docs/PROMPT_PATTERNS_GUIDE.md) | Ready-made questions by role and intent. |
| [Query routing](user-docs/QUERY_ROUTING_GUIDE.md) | How Advisor decides where to send a question. |
| [Interactive routing](user-docs/INTERACTIVE_ROUTING_GUIDE.md) | The choices Advisor offers when it is unsure what you meant. |
| [Literate Governance](user-docs/LITERATE_GOVERNANCE_GUIDE.md) | Plans from plain language to checked results. Some file paths in it are out of date. |
| [Report specs](user-docs/REPORT_SPEC_GUIDE.md) | Building report specs. Being revised for the new spec format. |
| [CLI command agent](user-docs/CLI_COMMAND_AGENT_GUIDE.md) | Asking about the hey_egeria and Dr.Egeria commands. |
| [CLI](user-docs/CLI_GUIDE.md) | Questions and interactive sessions on the command line. Its install steps are out of date. |
| [User feedback](user-docs/USER_FEEDBACK_GUIDE.md) | **Out of date.** Feedback now goes to the shared Trellis feedback store. |
| [Multi-collection usage](user-docs/MULTI_COLLECTION_USAGE_GUIDE.md) | **History.** Replaced by the collection maintenance guide. |
| [Follow-up routing fix](user-docs/FOLLOW_UP_ROUTING_FIX.md) | **History.** The record of an early fix. |
| [Quick start (old)](user-docs/quick-start-guide.md) | **History.** Replaced by the [Quick Start](user-docs/QUICK_START.md). |

## Where to read more

- The [configuration guide](configuration-guide.md): install, settings, identities, health and logs.
