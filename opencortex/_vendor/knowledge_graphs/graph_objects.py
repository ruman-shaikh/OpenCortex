# SPDX-License-Identifier: Apache-2.0
# Adapted by OpenCortex from Swaroop Kaza’s knowledge_graphs (62088ee71e03).
# Upstream: src/knowledge_graphs/domain/graph_objects.py
# Changes: Keep the property graph types and their JSON export. Adjust imports. See THIRD_PARTY.md for exact source lines.

"""Portable property graph objects."""

from __future__ import annotations

import json
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from .models import JsonDict


def _json_default(value: object) -> str:
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


class GraphObject(BaseModel):
    """Base model for serializable graph objects."""

    model_config = ConfigDict(extra="forbid")


class PropertyNode(GraphObject):
    """A labeled property graph node."""

    node_id: str
    labels: list[str]
    properties: JsonDict = Field(default_factory=dict)


class PropertyEdge(GraphObject):
    """A labeled property graph relationship."""

    edge_id: str
    source_id: str
    target_id: str
    type: str
    properties: JsonDict = Field(default_factory=dict)


class PropertyGraph(GraphObject):
    """Portable property graph that can be exported to graph stores."""

    nodes: list[PropertyNode] = Field(default_factory=list)
    edges: list[PropertyEdge] = Field(default_factory=list)
    metadata: JsonDict = Field(default_factory=dict)

    def to_dict(self) -> JsonDict:
        return self.model_dump(mode="json")

    def to_json(self, *, indent: int | None = 2) -> str:
        return json.dumps(self.to_dict(), indent=indent, sort_keys=True, default=_json_default)
