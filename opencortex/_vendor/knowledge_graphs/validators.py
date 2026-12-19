# SPDX-License-Identifier: Apache-2.0
# Adapted by OpenCortex from Swaroop Kaza’s knowledge_graphs (62088ee71e03).
# Upstream: src/knowledge_graphs/capabilities/validation_constraints/validation.py
# Changes: Keep evidence and reference checks. Adjust imports and remove registry wiring. See THIRD_PARTY.md for exact source lines.

"""Validation layer for candidate graph objects."""

from __future__ import annotations

from .models import ConstructionBatch
from .validation import (
    ValidationFinding,
    ValidationPolicy,
    ValidationReport,
)


# "sfe9b1f51392",  # A Provenance-Aware Agentic Framework for Knowledge Graph Augmentation Using RDF 1.2 and SHACL (2026)
# "s26d79294cf4",  # A Provenance-Aware Agentic Framework for Knowledge Graph Augmentation Using RDF 1.2 and SHACL
class EvidenceRequiredValidator:
    """Require every entity, relation, and fact to have evidence."""

    name = "evidence_required_validator"

    def __init__(self, policy: ValidationPolicy = "reject") -> None:
        self.policy = policy

    def validate(self, batch: ConstructionBatch) -> ValidationReport:
        findings: list[ValidationFinding] = []
        for entity in batch.entities:
            if not entity.evidence:
                findings.append(
                    ValidationFinding(
                        object_id=entity.candidate_id,
                        object_type="entity",
                        rule="evidence_required",
                        message="Entity candidate has no evidence.",
                        policy=self.policy,
                    )
                )
        for relation in batch.relations:
            if not relation.evidence:
                findings.append(
                    ValidationFinding(
                        object_id=relation.candidate_id,
                        object_type="relation",
                        rule="evidence_required",
                        message="Relation candidate has no evidence.",
                        policy=self.policy,
                    )
                )
        for fact in batch.facts:
            if not fact.evidence:
                findings.append(
                    ValidationFinding(
                        object_id=fact.fact_id,
                        object_type="fact",
                        rule="evidence_required",
                        message="Graph fact has no evidence.",
                        policy=self.policy,
                    )
                )
        return ValidationReport(
            findings=findings,
            checked_count=len(batch.entities) + len(batch.relations) + len(batch.facts),
        )


class ReferentialIntegrityValidator:
    """Require materialized relationship endpoints to reference current entity IDs."""

    name = "referential_integrity_validator"

    def __init__(self, policy: ValidationPolicy = "reject") -> None:
        self.policy = policy

    def validate(self, batch: ConstructionBatch) -> ValidationReport:
        current_entity_ids = {
            str(entity.properties.get("canonical_entity_id", entity.candidate_id))
            for entity in batch.entities
        }
        known_entity_references = {
            entity.candidate_id
            for entity in batch.entities
        } | current_entity_ids
        aliases = batch.metadata.get("entity_resolution_aliases", {})
        if isinstance(aliases, dict):
            known_entity_references.update(str(alias) for alias in aliases)
            known_entity_references.update(str(target) for target in aliases.values())

        findings: list[ValidationFinding] = []
        checked_count = 0
        for relation in batch.relations:
            for role, endpoint in (("source", relation.source), ("target", relation.target)):
                checked_count += 1
                if endpoint not in current_entity_ids:
                    findings.append(
                        ValidationFinding(
                            object_id=relation.candidate_id,
                            object_type="relation",
                            rule="referential_integrity",
                            message=(
                                f"Relationship {role} endpoint does not reference a current "
                                f"entity node: {endpoint}"
                            ),
                            policy=self.policy,
                        )
                    )

        for fact in batch.facts:
            fact_endpoints = [("subject", fact.subject)]
            if str(fact.properties.get("rdf_object_type", "iri")) != "literal":
                fact_endpoints.append(("object", fact.object))
            for role, endpoint in fact_endpoints:
                checked_count += 1
                if _is_internal_entity_reference(endpoint, known_entity_references) and (
                    endpoint not in current_entity_ids
                ):
                    findings.append(
                        ValidationFinding(
                            object_id=fact.fact_id,
                            object_type="fact",
                            rule="referential_integrity",
                            message=(
                                f"Fact {role} endpoint refers to a non-current entity ID: "
                                f"{endpoint}"
                            ),
                            policy=self.policy,
                        )
                    )

        return ValidationReport(findings=findings, checked_count=checked_count)


def _is_internal_entity_reference(value: str, known_references: set[str]) -> bool:
    return (
        value in known_references
        or value.startswith("canonical_entity_")
        or value.startswith("entity_")
    )
