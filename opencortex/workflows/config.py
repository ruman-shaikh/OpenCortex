"""Explicit access grants for a trusted, single-user workspace."""

from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_min_length=1)


class Rule(Strict):
    name: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,48}$")
    enabled: bool = False
    mode: Literal["suggest", "review", "automatic"] = "suggest"
    reviewer: str | None = None
    max_calls: int = Field(default=2, ge=1, le=10)
    timeout_seconds: int = Field(default=300, ge=1, le=86400)

    @model_validator(mode="after")
    def approval(self):
        if self.mode == "review" and not self.reviewer:
            raise ValueError("Specify a local reviewer")
        return self


class Slide(Rule):
    kind: Literal["slide"]
    source: str
    project: str = Field(pattern=r"^[^:\s]+:\S+$")
    field: str
    deck: str = Field(pattern=r"\.pptx$")
    slide: int = Field(ge=1)
    shape: str
    calendar: str
    focus: str
    event_id: str | None = None
    horizon_hours: int = Field(default=48, ge=1, le=8760)
    minimum_delta: Decimal = Field(default=Decimal(0), ge=0, allow_inf_nan=False)


class Trial(Rule):
    kind: Literal["trial"]
    source: str | None = None
    mode: Literal["suggest"] = "suggest"
    portfolio: str
    refresh_minutes: int | None = Field(default=None, ge=60)
    nct_id: str = Field(pattern=r"^NCT[0-9]{8}$")

    @model_validator(mode="after")
    def choose_source(self):
        if (self.source is None) == (self.refresh_minutes is None):
            raise ValueError("Choose a local study file or a registry refresh interval")
        return self


class Event(Strict):
    id: str
    project: str
    document: str
    start: datetime
    cancelled: bool = False


class Focus(Strict):
    document: str


Rules = TypeAdapter(list[Annotated[Slide | Trial, Field(discriminator="kind")]])
Events = TypeAdapter(list[Event])


def local(root: Path, name: str) -> Path:
    path = Path(name)
    if (path.is_absolute() or not path.parts or ".." in path.parts
            or path.parts[0] in {".opencortex", "workflows.json"}):
        raise ValueError("Expected a workspace input path")
    target = root / path
    if target.resolve() != target or not target.is_file():
        raise ValueError(f"Expected a regular workspace file: {name}")
    return target


def catalogue(root: Path) -> dict[str, Slide | Trial]:
    path = root / "workflows.json"
    if path.is_symlink():
        raise ValueError("Workflow policy must be local")
    rules = Rules.validate_json(path.read_bytes())
    result = {r.name: r for r in rules}
    if len(result) != len(rules):
        raise ValueError("Duplicate workflow name")
    return result
