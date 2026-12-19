# OpenCortex

![Development status](https://img.shields.io/badge/status-alpha-orange)
![Python](https://img.shields.io/badge/python-3.11%2B-blue)

Suppose you have a project review tomorrow. You prepared the presentation last week. Finance has since revised the forecast in a spreadsheet and the number on slide 7 is out of date. Who goes back to check the presentation every time somebody changes the spreadsheet?

OpenCortex aims to do that work in the background. It should find the affected slide, show you the old and new figures with their sources, and prepare the edit before the meeting. You decide whether it can suggest the change, ask for approval or apply it automatically.

[Try the alpha](#try-the-alpha) · [Design](#design) · [Implementation plan](#implementation-plan) · [Credits](#credits-and-licensing)

## What works today

The local alpha (0.1.0a2) reads files and SQLite tables, extracts facts from fields, checks their evidence and stores the graph in SQLite. You can ask what applied on a given date and what the team had learned by then. Each answer links back to a source snapshot.

Phases 0 through 3 work locally. The next milestone connects those facts to a meeting and a document in progress. The meeting and slide example above describes the planned workflow.

## Design

A spreadsheet holds the forecast, a CRM tracks the account history and a calendar sets the next review date. A team connects these sources once and chooses which workflows to enable. Each workflow specifies what it can read, where it can make changes and who approves them.

The first layer is a self-hosted, industry-independent engine. The second layer will add industry-specific definitions, connectors, decision rules and evaluation cases. Pharmaceutical commercial intelligence will be the first application. The core should also work for a finance, operations or engineering team without changing its data model for each industry.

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

The planned workflow catalogue lets a team enable each task independently. Connecting a source grants no automatic permission to edit it. Each workflow specifies its trigger, readable sources, permitted destinations, allowed actions, reviewer, budget and pause switch. These are example configurations.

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
| 4 | Live work context and scheduled events | Connect a changed figure to an active document and a future meeting within the user's permissions | Next |
| 5 | Agent runs, tools and isolated workspaces | Resume an interrupted investigation within its budget and retain its evidence | Planned |
| 6 | Configurable workflow catalogue | Enable one workflow, disable another and verify their access and approval rules independently | Planned |
| 7 | Proactive intervention | Surface relevant changes without prompting and suppress duplicates and immaterial updates | Planned |
| 8 | Document editing and write-back | Apply an approved edit once, verify it, preserve surrounding content and reject stale approvals | Planned |
| 9 | Feedback and evaluation | Replay accepted, edited and dismissed suggestions and measure relevance, missed changes, cost and time saved | Planned |
| 10 | Pharmaceutical application | Link a public trial update to a sample portfolio and prepare a cited landscape update using the same core | Later |

Each phase includes tests for source access, traceability and failure recovery. The first complete demonstration will replay the project review above with a spreadsheet, presentation and calendar event. A successful run catches the changed figure without prompting, proposes the correct slide edit, waits for the configured approval, leaves every other slide intact and records the outcome. Replaying the event must leave the presentation unchanged.

### Working timeline

These are cumulative estimates from the end of Phase 3 for one full-time engineer working on a local prototype. The first demonstration uses sample data, one calendar format and one presentation format.

| Target | Milestone |
|---|---|
| Week 1 | Phase 4 links a scheduled review to a project, a document and a changed figure. |
| Weeks 2–3 | Phases 5–6 run bounded tasks and expose individual workflow controls. |
| Weeks 4–6 | Phases 7–8 surface a useful correction, show a preview and apply an approved edit once. |
| Weeks 7–8 | Phase 9 measures missed changes, false alarms, latency and edit accuracy on replayed scenarios. |
| After the core demonstration | Phase 10 adds the first industry application. Its schedule depends on the selected workflow and data access. |

## Try the alpha

Use Python 3.11 or later. Pydantic is the only direct runtime dependency. Run these commands in the repository root.

```sh
python -m pip install .
python -m unittest discover -s tests -v
```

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
