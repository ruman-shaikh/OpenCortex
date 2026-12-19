# OpenCortex

OpenCortex is a self-hosted project for connecting what an organisation knows with the work people are doing. The goal is to recognise when a change in one system affects work in another and suggest an action while it is still useful.

## What works today

Suppose a project appears as “Atlas” in a spreadsheet and “Atlas Redesign” in a progress report. If both records carry the same project ID, OpenCortex can connect them and show where each name came from.

The Python library reads CSV, JSON, plain text, Markdown and email files (.eml). Your code maps records to entities and relationships. OpenCortex checks the cited cells, rows or passages, resolves exact identities and returns two graphs. One describes the entities and their relationships. The other traces the evidence back to the original files.

## Try it locally

Use Python 3.11 or later. Pydantic is the only direct runtime dependency.

```sh
python -m pip install .
python -m unittest discover -s tests -v
```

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
