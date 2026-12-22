# OpenCortex

![Development status](https://img.shields.io/badge/status-alpha-orange)
![Python](https://img.shields.io/badge/python-3.11%2B-blue)

Suppose you have a project review tomorrow. You prepared the presentation last week. Finance has since revised the forecast in a spreadsheet and the number on slide 2 is out of date. Who goes back to check the presentation every time somebody changes the spreadsheet?

OpenCortex checks the figure in the background. You tell it which field and slide to watch. When the figure changes, it shows you the old and new values, the evidence and the proposed edit before the meeting. You decide whether it can suggest the change, ask for approval or apply it automatically.

[Discover related changes](#discover-related-changes) · [Run the demo](#run-the-demo) · [Install](#try-the-alpha) · [Design](#design) · [Implementation plan](#implementation-plan) · [Credits](#credits-and-licensing)

## What works today

The local alpha (0.1.0a3) reads files and SQLite tables, extracts facts from fields, checks their evidence and stores the graph in SQLite. You can ask what applied on a given date and what the team had learned by then. Each answer links back to a source snapshot.

Two workflows run on a CPU using explicit rules. One checks a PowerPoint figure against a project forecast. The other checks whether a public trial record has been updated since a portfolio review. Both use the same journal, graph, workflow controls and decision history. All comparisons and edits are deterministic. The alpha runs without a language model, API key or GPU.

The [research monitor](#discover-related-changes) also discovers connections between changed documents and records through shared identifiers. It produces cited suggestions without a configured destination.

## Design

A spreadsheet holds the forecast, a CRM tracks the account history and a calendar sets the next review date. A team connects these sources once and chooses which workflows to enable. Each workflow specifies what it can read, where it can make changes and who approves them.

The first layer is a self-hosted, industry-independent engine. The second layer adds the definitions, data sources and rules for a particular industry. The first example is [a pharmaceutical portfolio watchlist](#portfolio-watchlist).

### How a change becomes an action

The diagram shows the target architecture. The [implementation plan](#implementation-plan) tracks which parts are running.

```mermaid
flowchart TD
    A[Connected records] --> B[Read-only connectors]
    B --> C[Change journal]
    C --> D[Extraction and identity matching]
    D --> E[Temporal graph and evidence]
    C --> F[Trigger evaluation]
    E --> F
    G[Current work and upcoming commitments] --> F
    H[Enabled workflows and permissions] --> F
    F -->|Relevant change| I[Agent investigates and drafts]
    I --> J{Action policy}
    J -->|Suggest| K[Show evidence and proposed change]
    J -->|Review| L[Approve, edit or decline]
    J -->|Automatic| M[Recheck access and target version]
    L -->|Approved| M
    M --> N[Apply and verify change]
    N --> O[Action history and feedback]
    K --> O
    L -->|Declined| O
    O --> F
```

**Read and detect.** Connectors read authorised sources on a schedule or receive change notifications. Ordinary code handles synchronisation, retries and duplicate detection. A new connector should reuse the same change and evidence contracts, whether the upstream system offers SQL, a file export, an API or tools exposed through the Model Context Protocol (MCP).

**Understand the change.** Keep the original evidence alongside each extracted claim. Match identifiers within their proper scope, preserve conflicting values and flag uncertain matches for review. Track when a fact was true and when the organisation learned it. A correction received today can change last month's figures while preserving what a team knew at its last review.

**Decide when to intervene.** Combine historical decisions, the document or task currently in focus, and future commitments. An upcoming review can make an old discrepancy urgent even when no file changed today. Evaluate changes, scheduled deadlines and explicit requests. Use materiality, confidence, urgency, previous dismissals and the cost of interrupting someone to decide whether to act, wait or stay quiet. Chat is one way to start a workflow. The background path should work without a prompt.

**Delegate the work.** Start a bounded agent run when a workflow qualifies. Give it a clear objective, relevant evidence, permitted tools, a time and cost budget, and a way to report missing information. Long investigations can use a lead agent and isolated workers, temporary workspaces and checkpoints. Keep credentials outside the workers. Save approved outputs and the evidence needed to reproduce the decision.

**Execute and verify.** A separate service enforces access on each operation. It checks the workflow is still enabled, the approval still covers the proposed edit and the target version is current. A stale proposal goes back for review. Record the source versions, decision, reviewer, exact edit and result. Verify the destination, support reversal where available and prevent retries or the system's own writes from triggering duplicate actions.

### What the user controls

The local operator enables each task independently in `workflows.json`. Presentation maintenance and the trial watchlist run today. The table also includes examples of how other workflows could use the same controls.

| Workflow | Trigger | Proposed result | Example setting |
|---|---|---|---|
| Meeting preparation | An upcoming review | Private brief with changes since the last meeting | Automatic draft |
| Presentation maintenance | A referenced figure changes | A proposed edit to the affected slide | Approval required |
| Competitive intelligence | A monitored source publishes a relevant update | Cited summary for the portfolio owner | Suggest only |
| Financial reconciliation | Two records disagree for the same period and unit | Side-by-side comparison with evidence | Suggest only |
| CRM maintenance | An approved account decision is recorded | Update specific fields on the matched account | Approval required |
| Research | A user requests an investigation | Report with sources and unresolved questions | On demand |
| Task management | A commitment appears in meeting notes | Create an assigned task with a due date | Disabled |

## Implementation plan

| Phase | Deliverable | Acceptance check | State |
|---|---|---|---|
| 0 | Source snapshots, evidence, exact entity matching and graph construction | Resolve a shared project ID across two files and retain both citations | Available |
| 1 | Connector interface, folder and SQLite readers, polling and durable change history | Detect corrections, creations and deletions, recover from a failed scan and replay after restart | Available locally |
| 2 | Automatic extraction and persistent graph storage | Consume journal entries, validate claims and rebuild the same graph after a restart without duplicate facts | Available locally |
| 3 | Temporal graph | Answer both “What was true on Tuesday?” and “What did we know on Tuesday?” after a late correction | Available locally |
| 4 | Work context and scheduled events | Match the active document, project and upcoming meeting, including changes to the meeting time | Local files |
| 5 | Bounded investigation | Resume a checkpoint with its evidence, tool budget and deadline | Deterministic runner |
| 6 | Workflow catalogue | Pause one workflow while another continues under its own access and approval rules | Local configuration |
| 7 | Proactive suggestions | Recheck on a timer, suppress small changes and remember dismissals | Polling |
| 8 | Document editing | Verify the exact target, apply an approved change once and reject stale approvals | Named PowerPoint field |
| 9 | Feedback and evaluation | Replay decisions, count false alarms and missed changes, verify the saved edit | Local benchmark |
| 10 | Pharmaceutical application | Match a public registry update to a sample portfolio and prepare a cited brief | First workflow |
| 11 | Contextual research | Follow a change from a brief through a directory to a database and back | Deterministic local discovery |

### What comes next

The next integration steps are to receive focus events from an editor, connect a calendar directly and test more document formats. The wider design also includes model-assisted reasoning and isolated worker processes. The existing scenarios provide a baseline for comparing any future model with the rules.

## Try the alpha

Use Python 3.11 or later. The installer brings in Pydantic, python-pptx and lxml. Run these commands in the repository root.

```sh
python -m pip install .
python -m unittest discover -s tests -v
```

## Discover related changes

Run both directions of the same investigation on a CPU with temporary local data.

```bash
python -m opencortex.research_demo
```

1. Someone adds a June launch for PX-42 to a Markdown brief. A nested JSON directory links PX-42 to supplier V17. A SQLite order reports July delivery. The monitor suggests reviewing the delay.
2. The delivery changes from July to August. The order now starts the investigation. Following V17 back through PX-42 finds the June launch in the brief.

The [demo](opencortex/research_demo.py) prints the source, item and journal sequence for every hop. Neither direction specifies a destination file, field or slide. The dates illustrate why a person might care. The deterministic agent finds the connection and quotes the evidence. It does not infer that the launch must slip.

### Connect local sources

Use a dedicated research database outside monitored directories. Replace the example paths and table details with your own. The first poll establishes a baseline. Leave the process running for inactivity and interval checks.

```python
from pathlib import Path
from opencortex.connectors import FolderConnector, PresentationConnector, SQLiteConnector
from opencortex.research import Monitor, Source, Trigger

monitor = Monitor(Path(".opencortex/research.db"), {
    "slides": Source(PresentationConnector(Path("review.pptx")),
                     Trigger(minimum=12, idle_seconds=300, intent="delivery")),
    "directory": Source(FolderConnector(Path("directory"))),
    "orders": Source(SQLiteConnector(Path("operations.db"), "orders", "id"),
                     Trigger(interval_seconds=3600, intent="launch")),
}, can_decide=True)

for number in monitor.watch(30):
    review = next(r for r in monitor.reviews() if r["id"] == number)
    print(number, review["message"], review["trail"]["links"])
```

For a single poll call `monitor.tick()`. It returns new review IDs. Inspect
`list(monitor.reviews())` after restarting with the same configuration.
Each trail contains the prior sequence, changes, intent, connecting identifiers,
facts and citations. Use `monitor.decide(number, "dismiss", "Already covered")`
or `monitor.decide(number, "accept")` once per review. Decisions record feedback
only. Editing still requires a separate workflow with its own permissions.

- **Access.** Include only sources the user permits. A source without a trigger supplies context only. Omitting a source excludes it from scans, retrieval and reviews that cite it. Decisions require `can_decide=True`. These are local application controls. The database retains historical content in plaintext. Protect the file and use separate databases for different users. Connectors, extractors and backends run as trusted Python code.
- **Versions and triggers.** The journal retains each observed snapshot. PowerPoint snapshots contain top-level text shapes per stable slide ID. They exclude images, notes, grouped text, tables and formatting. The monitor compares extracted values with the last processed revision per item. It sums changed characters using matching blocks, so several small edits can cross `minimum` together. Inactivity means time since the last observed change to that item. The optional interval also checks unchanged items after the idle period. Deletion retires the item. Polling cannot observe unsaved work or distinguish reading from being away.
- **Construction.** The [router](opencortex/pipelines.py) profiles each snapshot using selected [Swaroop Kaza helpers](THIRD_PARTY.md#dataset-profiling-helpers). It preserves labelled fields, cites prose lines by span, expands nested objects and arrays with parent evidence, and maps table cells directly. Pass `router=Router({"orders": extractor})` from `opencortex.pipelines` to override a source. An extractor takes a journal change and returns evidence-backed `Record` objects as in `opencortex.extraction.extract`. Use a fresh state file when changing pipelines. The existing sync CLI uses its own explicit-field projection.
- **Research.** `monitor.contexts(valid_at=..., known_at=...)` exposes the permitted bitemporal view. The [research agent](opencortex/retrieval.py) follows explicit shared identities, JSON references and exact uppercase codes containing digits. It favours identifiers in changed facts, falling back to the subject's context. Breadth-first search visits up to 64 neighbours per root with two hops by default. Codes are retrieval hints and may collide. They never merge entities.
- **Reasoning.** The default backend ranks possible conflicts on shared subjects, intent word overlap and shorter paths. It can stay quiet and emits at most one review per item per poll. A path with identical revisions cannot issue twice. Supply `backend=` with a `recommend(trail, intent)` method returning a priority and message or `None` to abstain. Feedback is retained for evaluation. It does not train a model. General semantic matching, live model inference and editor activity signals remain future work.

## Run the demo

Create a new directory with a two-slide PowerPoint file, a CSV, an active document event, a meeting tomorrow and a sample portfolio. The demo uses local files and fictional financial figures.

```bash
python -m opencortex.workflows --root atlas-demo sample
python -m opencortex.workflows --root atlas-demo run
```

In a fresh workspace, run 1 proposes changing **120 to 135** on slide 2. Look at `atlas-demo/review.pptx` and the cited CSV cell before approving. Close the presentation before saving the edit. Run 2 shows a registry update with a link to the study.

```bash
python -m opencortex.workflows --root atlas-demo approve 1
python -m opencortex.workflows --root atlas-demo accept 2
python -m opencortex.workflows --root atlas-demo run
python -m opencortex.workflows --root atlas-demo report
```

Open the deck again. The number is now 135. The second scan stays quiet. Use the IDs printed by `run` in an existing workspace. To review a proposal with different decimal formatting, use `approve 1 --replacement 135.00` in place of the first approval. The numeric value must match the evidence. Use `dismiss 1` to decline it.

### Watch for changes

```bash
python -m opencortex.workflows --root atlas-demo run --watch 10
```

Change 135 to 160 in `atlas-demo/finance.csv`. Within the next polling cycle a proposal should appear in the terminal. The watcher runs while the process is open. Press Ctrl+C to stop it. Use `history --transitions` to inspect the checkpoints, proposal, reviewer and outcome. Run `run --steps 1` on new inputs to stop after the first checkpoint, then `run` to resume.

### Connect a workspace

Each entry in `workflows.json` has a unique name. Paths are relative to the workspace. Use a trusted, single-user directory. The runner reads the policy again on each poll and before writing.

| Setting | Behaviour |
|---|---|
| `enabled` | Defaults to false. Set it separately for each workflow. |
| `mode` | `suggest` records feedback only. `review` requires the configured local username. `automatic` allows the approved type of slide edit on each qualifying change. |
| `source`, `project`, `field` | Match one file, an exact namespaced `identity_key` and a field in the graph. The sample reads `project:atlas` and `forecast`. |
| `focus`, `calendar` | The focus file contains `{"document":"review.pptx"}`. The calendar file lists events with an ID, project, document and offset-aware start. Set `event_id` to use a timed event from a calendar JSON export with `items[].id` and `start.dateTime`. An editor or another local process supplies these files. |
| `horizon_hours`, `minimum_delta` | The sample checks the next 48 hours and proposes changes of at least 5 in the source units. |
| `deck`, `slide`, `shape` | Select a PPTX, a one-based slide number and a unique text box name from the PowerPoint Selection Pane. The box must contain a single plain numeric text run. |
| `max_calls`, `timeout_seconds` | The two investigation steps gather evidence and compare values. The runner checks the deadline between steps. Waiting for human review is separate. |

Each policy has its own graph directory under `.opencortex/`. This is application-level separation within one operating system account. The state directory contains source snapshots, decisions and a copy of the original deck in `run-<id>/before.pptx`. Keep it private. A change to the evidence, meeting, focus, policy or presentation can invalidate a proposal. The runner checks the saved bytes after replacing the deck and reconciles interrupted writes using the expected file digest.

### Portfolio watchlist

The offline example uses selected public fields from [ClinicalTrials.gov NCT03548935](https://clinicaltrials.gov/study/NCT03548935) and a fictional review date. The rule matches the exact NCT identifier in `portfolio.csv` and compares the registry posting date with the last review. The brief cites the study and reports its registry status. A newer posting alone says nothing about which field changed.

For opt-in live checks, replace the `landscape` entry in `workflows.json` with the following object. The runner requests the public identifier from the [ClinicalTrials.gov v2 API](https://clinicaltrials.gov/data-about-studies/api-migration) and keeps the portfolio on the local machine. Use one rule per watched study. Choose either a local `source` or `refresh_minutes` of at least 60.

```json
{
  "name": "landscape",
  "kind": "trial",
  "enabled": true,
  "mode": "suggest",
  "portfolio": "portfolio.csv",
  "nct_id": "NCT03548935",
  "refresh_minutes": 360
}
```

### Evaluate the workflow

```bash
python -m opencortex.workflows benchmark
```

The benchmark creates a temporary workspace and checks six situations across both workflows. It expects three alerts and nine quiet outcomes. It also reopens the edited presentation, checks the value and replays the feedback history. These checks cover the supplied examples. Real-world accuracy needs a separate labelled dataset. The report counts elapsed time to proposal, workflow steps and external service charges. Time saved comes from optional reviewer input such as `--saved-seconds 45`.

## Try the graph separately

Start with a fresh sample folder and journal. These commands use a POSIX shell.

```sh
mkdir -p .opencortex/demo
printf 'id,forecast\n17,120\n' > .opencortex/demo/budget.csv
python -m opencortex.sync folder budgets .opencortex/demo
printf 'id,forecast\n17,135\n' > .opencortex/demo/budget.csv
python -m opencortex.sync folder budgets .opencortex/demo
python -m opencortex.sync events --after 1
```

The first scan prints a `created` event. The second prints an `updated` event. The final command replays the update from the same journal, starting after sequence 1. Running the same scan again produces no output until the source changes.

```sh
# Poll every 30 seconds until interrupted.
python -m opencortex.sync folder budgets .opencortex/demo --watch 30

# Read an existing SQLite table with a unique integer or text key.
python -m opencortex.sync sqlite portfolio projects.sqlite3 --table projects --key id
```

**Local data handling.** Choose a trusted directory or table. The folder reader walks subdirectories and reads CSV, JSON objects or arrays of records, TXT, Markdown and EML files. It skips symlinks within the directory. The SQLite reader opens a single table in read-only mode. Use a separate database for the journal.

The scan and replay commands print change metadata, including item keys. Graph exports contain actual values and can include document contents. The journal stores full parsed snapshots in plain SQLite, including earlier versions of deleted records. Keep it private and use sample data during evaluation. The default location is `.opencortex/state.sqlite3`, which is ignored by Git. To choose another location, pass `--state PATH` before the subcommand. Deleting a journal removes its history and makes the next scan a fresh baseline.

### Connector contract

Implement [`Connector`](opencortex/connectors.py) with a stable `scope` and a `scan()` iterator yielding one unique key and one `SourceRecord` per item. A source name stays bound to its original scope. Each scan must enumerate the full collection. Raise on partial reads so that [`ChangeJournal`](opencortex/journal.py) rolls back the scan. An empty, successful scan means all prior items in that collection have gone.

- Revisions compare parsed data and stable metadata. Corrections with unchanged or older file timestamps still count. Renaming a file creates a new key and retires the old one.
- Each event has a sequence, source name, key, observation time and previous and current revisions. A deletion keeps the previous revision and has no new snapshot.
- Consumers resume with `events(after=last_sequence)` and save their position after processing. The sequence orders observations across sources in one journal. The graph index tracks effective dates separately.
- This alpha scans bounded local collections in full and serialises writes. Polling can miss intermediate versions between scans. A scan error stops the watcher and preserves the last successful inventory.

```python
from pathlib import Path
from opencortex.journal import ChangeJournal

journal = ChangeJournal(Path(".opencortex/state.sqlite3"))
for event in journal.events(after=0):
    if event.snapshot is not None:
        print(event.sequence, event.key, event.snapshot.source_type)
```

### Automatic extraction and graph storage

The scan commands now index new events automatically. The existing journal remains the source of truth. The [extractor](opencortex/extraction.py) produces evidence-backed assertions and the [graph store](opencortex/store.py) persists each version, its edges and the last processed sequence in the same SQLite database. Graph queries assemble the requested view from these saved records.

```sh
# Show the current graph and its sources separately.
python -m opencortex.sync graph
python -m opencortex.sync graph --evidence

# Index an older journal or rebuild from the retained snapshots.
python -m opencortex.sync index
python -m opencortex.sync index --rebuild
```

- CSV, SQLite and JSON records produce one assertion per populated data field. Text, Markdown and email bodies support explicit lines such as `forecast: 135`. Other prose stays in the journal for manual interpretation.
- Use `identity_key` such as `project:17` to connect records across sources. A JSON field like `"owner": {"$ref": "team:ops"}` creates an edge to a shared entity. Other nested values remain JSON literals. Conflicting sources retain their own evidence.
- The fallback identity uses the collection, item and local `id`. Without an ID, row position becomes part of the identity. Use stable IDs for tables where rows can move.
- Each snapshot supplies one complete row per subject. Duplicate identities, invalid date ranges and malformed references reject that item revision. The previous valid version stays available. `index` reports historical failures by sequence, including those later corrected. A rebuild replaces the derived index in one transaction.

### Two dates for one question

A forecast of 120 was available on Tuesday. On Friday the team recorded a correction to 135 that applied from Tuesday. Asking about Tuesday with a Tuesday knowledge cutoff returns 120. Asking about the same Tuesday with Friday's updated information returns 135.

- **Effective time** (`--valid-at`) selects when a claim applies. Source fields `valid_from` and `valid_to` give an inclusive start and an exclusive end. The default start is the observation time and the default end is open.
- **Knowledge time** (`--known-at`) limits which journal observations can contribute. This is when OpenCortex saw the information, which may differ from when a person first saw it.
- Each query clock defaults to now. Dates mean midnight UTC. Timestamps require an offset. Among eligible versions of the same subject in one item, the latest recorded snapshot wins from its effective start. Expiry or removal closes the record without bringing back an older value.

Run the following after the two budget scans above. It fixes the effective time at the second observation and moves only the knowledge cutoff. The output is `120` followed by `135`.

```python
from pathlib import Path
from opencortex.journal import ChangeJournal
from opencortex.store import GraphStore

journal = ChangeJournal(Path(".opencortex/state.sqlite3"))
store = GraphStore(journal)
store.index()
first, second = [e for e in journal.events() if e.source == "budgets"][:2]
for cutoff in (first.observed_at, second.observed_at):
    view = store.graph(valid_at=second.observed_at, known_at=cutoff)
    for fact in view.batch.facts:
        if fact.predicate == "forecast" and fact.provenance_metadata["collection"] == "budgets":
            print(fact.object)
```

### Build a graph from mapped records

This example uses two in-memory records. For files, use `load_source(path)` in place of `SourceRecord.from_rows(...)`.

```python
from opencortex.knowledge import (
    ConstructionBatch, EntityCandidate, SourceRecord, build_graph, row_evidence,
)

batch = ConstructionBatch()
for filename, name in [("projects.csv", "Atlas"), ("updates.csv", "Atlas Redesign")]:
    row = {"id": "17", "name": name}
    source = SourceRecord.from_rows([row], source_type="csv", source_name=filename)
    batch.source_records.append(source)
    batch.entities.append(EntityCandidate.build(
        entity_type="Project",
        name=row["name"],
        properties={"identity_key": f"project:{row['id']}"},
        evidence=[row_evidence(source, 0, row)],
        extractor_name="project_import",
        technique="column_mapping",
    ))

result = build_graph(batch)
project, = result.graph.nodes
print(project.properties["candidate_names"])  # ['Atlas', 'Atlas Redesign']
print(result.evidence_graph.to_json())
```

Use a shared identity key only where the identifier means the same thing in both systems. The default matching rule keeps identical names from different sources separate. Evidence checks verify the quoted material against the supplied snapshot. The interpretation of that material comes from your mapping.

## Credits and licensing

Thank you to [Swaroop Kaza](https://github.com/swaroop-kaza) for [knowledge_graphs](https://github.com/swaroop-kaza/knowledge_graphs). OpenCortex uses selected source readers, evidence models, entity matching, validation and graph construction code from that project. The [attribution register](THIRD_PARTY.md) links each file and excerpt to its original lines and records our changes.

The original OpenCortex code uses the [MIT licence](LICENSE). The imported code retains the [Apache 2.0 licence](opencortex/_vendor/knowledge_graphs/LICENSE).
