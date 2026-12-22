"""Adapted from Swaroop Kaza, knowledge_graphs (Apache-2.0).
Selected scoring helpers only. See THIRD_PARTY.md for revision and changes.
"""
import json
from typing import Any, Literal

DatasetKind = Literal["structured", "semi_structured", "unstructured", "mixed", "unknown"]


def clamp(value: float) -> float:
    """Clamp a score to the 0..1 range."""

    return max(0.0, min(1.0, value))


class DatasetProfiler:
    @staticmethod
    def _nestedness(records: list[dict[str, Any]], text: str) -> float:
        nested_values = 0
        total_values = 0
        for row in records:
            for value in row.values():
                total_values += 1
                if isinstance(value, dict | list):
                    nested_values += 1
        if total_values:
            return clamp(nested_values / total_values)
        if text.strip().startswith(("{", "[")):
            try:
                payload = json.loads(text)
            except json.JSONDecodeError:
                return 0.0
            return 0.7 if isinstance(payload, dict | list) else 0.0
        return 0.0

    @staticmethod
    def _text_density(records: list[dict[str, Any]], text: str) -> float:
        row_chars = sum(len(repr(row)) for row in records)
        text_chars = len(text)
        return text_chars / max(1, text_chars + row_chars)

    @staticmethod
    def _structuredness(records: list[dict[str, Any]], source_types: set[str]) -> float:
        if records:
            return 0.95 if {"csv", "excel", "sql"} & source_types else 0.75
        return 0.2

    @staticmethod
    def _data_type(
        structuredness_score: float,
        text_density: float,
        nestedness_score: float,
        source_types: set[str],
    ) -> DatasetKind:
        if len(source_types) > 1:
            return "mixed"
        if structuredness_score >= 0.7 and text_density < 0.6:
            return "structured"
        if nestedness_score >= 0.2:
            return "semi_structured"
        if text_density >= 0.6:
            return "unstructured"
        return "unknown"
