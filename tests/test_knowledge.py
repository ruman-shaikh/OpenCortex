import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from opencortex.knowledge import (
    ConstructionBatch, DocumentRef, EntityCandidate, Evidence, EvidenceKind,
    RelationCandidate, SourceRecord, TextSpan, build_graph, cell_evidence,
    load_source, row_evidence, span_evidence,
)


def project(name, evidence, key=None):
    return EntityCandidate.build(
        entity_type="Project", name=name, evidence=evidence, extractor_name="test",
        technique="manual", properties={"identity_key": key} if key else {},
    )


class KnowledgeTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def load(self, name, data):
        path = self.root / name
        path.write_text(data, encoding="utf-8")
        return load_source(path)

    def test_cross_file_resolution_keeps_both_citations(self):
        csv = self.load("projects.csv", "id,name\n17,Atlas\n")
        record = self.load("updates.json", '[{"name":"Atlas Redesign","id":17}]')
        a = project("Atlas", [cell_evidence(csv, row_index=0, column="name", value="Atlas")], "project:17")
        b = project("Atlas Redesign", [row_evidence(record, 0, record.records[0])], "project:17")
        result = build_graph(ConstructionBatch(source_records=[csv, record], entities=[a, b]))
        node, = result.graph.nodes
        self.assertCountEqual(node.properties["candidate_ids"], [a.candidate_id, b.candidate_id])
        self.assertEqual(len(node.properties["evidence_ids"]), 2)
        edges = result.evidence_graph.edges
        self.assertCountEqual([e.source_id for e in edges if e.type == "HAS_EVIDENCE"],
                              [csv.source_id, record.source_id])
        self.assertCountEqual([e.source_id for e in edges if e.type == "EVIDENCED_BY"],
                              [a.candidate_id, b.candidate_id])
        self.assertEqual(json.loads(result.graph.to_json())["nodes"][0]["node_id"], node.node_id)

    def test_unrelated_namesakes_and_case_sensitive_keys(self):
        sources = [self.load(name, "Atlas") for name in ("draft.md", "other.txt")]
        for keys in [(None, None), ("project:A", "project:a")]:
            items = [project("Atlas", [span_evidence(s, start=0, end=5, text="Atlas")], k)
                     for s, k in zip(sources, keys)]
            result = build_graph(ConstructionBatch(source_records=sources, entities=items))
            self.assertEqual(len(result.graph.nodes), 2)

    def test_snapshot_and_quote_change_after_correction(self):
        source = self.load("brief.md", "Budget £50")
        doc = DocumentRef.from_source(source)
        quote = Evidence.build(doc, kind=EvidenceKind.PASSAGE, span=TextSpan(start=7, end=10, text="£50"))
        self.assertTrue(quote.is_exact_for(doc, source.content))
        revised = self.load("brief.md", "Budget £51")
        self.assertNotEqual(revised.source_id, source.source_id)
        self.assertFalse(quote.is_exact_for(DocumentRef.from_source(revised), revised.content))

    def test_email(self):
        msg = self.load("note.eml", "Subject: Review\nMessage-ID: <1@example.org>\n\nAtlas")
        self.assertEqual(msg.content, "Atlas")
        self.assertEqual(msg.metadata["headers"]["subject"], "Review")
        self.assertEqual(msg.metadata["source_evidence"][0]["source_id"], msg.source_id)

    def test_relation_resolution_preserves_distinct_occurrences(self):
        s = self.load("dependencies.txt", "Alpha depends on Beta")
        refs = [span_evidence(s, start=0, end=len(s.content), text=s.content)]
        a, b = project("Alpha", refs), project("Beta", refs)
        def relation(target, event):
            return RelationCandidate.build(
                source=a.candidate_id, target=target, relation_type="DEPENDS_ON",
                evidence=refs, properties={"event_id": event}, extractor_name="test", technique="manual",
            )
        batch = ConstructionBatch(source_records=[s], entities=[a, b],
                                  relations=[relation(b.candidate_id, i) for i in (1, 2)])
        graph = build_graph(batch).graph
        self.assertEqual(len(graph.edges), 2)
        projects = {n.node_id for n in graph.nodes if "Project" in n.labels}
        self.assertEqual(len(projects), 2)
        for edge in graph.edges:
            self.assertEqual({edge.source_id, edge.target_id}, projects)
        self.assertEqual(sum("RelationshipFact" in n.labels for n in graph.nodes), 2)
        batch.relations = [relation("missing", 3)]
        with self.assertRaisesRegex(ValueError, "endpoint"):
            build_graph(batch)

    def test_reject_missing_or_wrong_evidence(self):
        s = self.load("brief.txt", "Atlas")
        for refs in [[], [span_evidence(s, start=0, end=5, text="Alice")],
                     [span_evidence(SourceRecord.from_text("Atlas"), start=0, end=5, text="Atlas")]]:
            with self.assertRaises(ValueError):
                build_graph(ConstructionBatch(source_records=[s], entities=[project("Atlas", refs)]))

    def test_reject_bad_cells_and_rows(self):
        s = self.load("brief.csv", "name\nAtlas\n")
        for ref in [cell_evidence(s, row_index=0, column="name", value="Alice"),
                    row_evidence(s, -1, s.records[0]), row_evidence(s, 0, {"name":"other"})]:
            with self.assertRaises(ValueError):
                build_graph(ConstructionBatch(source_records=[s], entities=[project("Atlas", [ref])]))

    def test_reject_unsupported_file(self):
        with self.assertRaisesRegex(ValueError, "Unsupported"):
            load_source("image.png")
