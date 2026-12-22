"""Bounded research over a permission-filtered temporal graph."""

from collections import defaultdict, deque
from dataclasses import dataclass
import re
from typing import Protocol

from .knowledge import GraphFact


@dataclass(frozen=True)
class Context:
    source: str
    key: str
    subject: str
    facts: tuple[GraphFact, ...]

    def identifiers(self):
        if self.subject.startswith("ref:"):
            yield self.subject
        for fact in self.facts:
            if fact.properties.get("rdf_object_type") == "iri":
                yield fact.object
            else:
                # Case-sensitive codes with letters and digits, e.g. A17 or PX-42.
                for word in re.findall(r"\b[A-Z][A-Z0-9]*(?:-[A-Z0-9]+)*\b", fact.object):
                    if any(c.isdigit() for c in word):
                        yield word


@dataclass(frozen=True)
class Trail:
    nodes: tuple[Context, ...]
    links: tuple[str, ...] = ()


class ResearchAgent:
    def __init__(self, contexts: list[Context]):
        self.index = defaultdict(list)
        for node in contexts:
            for identifier in sorted(set(node.identifiers())):
                self.index[identifier].append(node)

    def search(self, root: Context, hops: int, budget: int = 64, *, anchors=None):
        """Return shortest evidence paths. Never infer identity from name similarity."""
        queue = deque([Trail((root,))])
        visited = {(root.source, root.key, root.subject)}
        while queue and budget:
            path = queue.popleft()
            if len(path.links) >= hops:
                continue
            links = set(path.nodes[-1].identifiers())
            if not path.links and anchors:
                links &= anchors
            for link in sorted(links):
                for node in self.index[link]:
                    identity = node.source, node.key, node.subject
                    if identity in visited:
                        continue
                    visited.add(identity)
                    trail = Trail((*path.nodes, node), (*path.links, link))
                    yield trail
                    queue.append(trail)
                    budget -= 1
                    if not budget:
                        return


class Reasoner(Protocol):
    def recommend(self, trail: Trail, intent: str) -> tuple[int, str] | None:
        """Return a priority and suggestion, or abstain."""


class Deterministic:
    def recommend(self, trail: Trail, intent: str) -> tuple[int, str] | None:
        root, target = trail.nodes[0], trail.nodes[-1]
        prior = {(f.predicate, f.object) for f in root.facts}
        words = set(re.findall(r"\w+", intent.casefold()))
        identifiers = set(target.identifiers())
        choices = []
        for fact in target.facts:
            if (fact.predicate, fact.object) in prior or fact.predicate == "id":
                continue
            if fact.object in identifiers or fact.properties.get("rdf_object_type") == "iri":
                continue
            claim = f"{fact.predicate} = {fact.object}"
            conflict = root.subject == target.subject and any(
                f.predicate == fact.predicate and f.object != fact.object for f in root.facts
            )
            overlap = len(words.intersection(re.findall(r"\w+", claim.casefold())))
            priority = 100 * conflict + 10 * overlap - len(trail.links)
            action = "Reconcile conflicting values" if conflict else "Review related evidence"
            choices.append((priority, f"{action} for {root.key} via {' → '.join(trail.links)}. "
                                      f"{target.source}/{target.key} reports {claim}"))
        return max(choices, default=None)


class RecommendationAgent:
    def __init__(self, backend: Reasoner):
        self.backend = backend

    def choose(self, trails, intent):
        ranked = []
        for trail in trails:
            result = self.backend.recommend(trail, intent)
            if result is not None:
                score, message = result
                ranked.append((score, message, trail))
        return max(ranked, key=lambda item: item[0], default=None)
