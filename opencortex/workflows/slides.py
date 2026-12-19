"""Change a single numeric PowerPoint text run while preserving other package parts."""

from decimal import Decimal
from io import BytesIO
from pathlib import Path
import os
import re
import tempfile
from zipfile import ZipFile

from lxml import etree
from pptx import Presentation

from .config import Slide


def number(text: str) -> Decimal:
    if len(text) > 64 or not re.fullmatch(r"[+-]?[0-9]+(?:\.[0-9]+)?", text):
        raise ValueError("Expected a plain decimal number")
    return Decimal(text)


def _target(data: bytes, rule: Slide):
    with ZipFile(BytesIO(data)) as archive:
        parts = archive.infolist()
        if len(parts) != len(set(archive.namelist())) or sum(p.file_size for p in parts) > 128 << 20:
            raise ValueError("Ambiguous or oversized presentation")
        if any(p.filename.startswith("_xmlsignatures/") for p in parts):
            raise ValueError("Signed presentations require separate review")
    # Resolve actual display order through the presentation relationships.
    deck = Presentation(BytesIO(data))
    # Accessing deck.slides renames slide parts in memory. Keep the original
    # relationship so an author can reorder slides without renaming ZIP entries.
    ids = deck._element.get_or_add_sldIdLst()
    if len(ids) < rule.slide:
        raise ValueError("Slide missing")
    slide = deck.part.related_part(ids[rule.slide - 1].rId).slide
    matches = [s for s in slide.shapes if s.name == rule.shape]
    if len(matches) != 1 or not matches[0].has_text_frame:
        raise ValueError("Expected exactly one named text shape")
    shape = matches[0]
    runs = shape._element.xpath("./p:txBody/a:p/a:r/a:t")
    if len(runs) != 1 or runs[0].text != shape.text:
        raise ValueError("Use one numeric run in the named shape")
    number(shape.text)
    return str(slide.part.partname).lstrip("/"), shape.text, shape.shape_id


def current(data: bytes, rule: Slide) -> str:
    return _target(data, rule)[1]


def render(data: bytes, rule: Slide, old: str, new: str) -> bytes:
    number(new)
    part, value, shape_id = _target(data, rule)
    if value != old:
        raise ValueError("Target value changed")
    output = BytesIO()
    with ZipFile(BytesIO(data)) as src, ZipFile(output, "w") as dst:
        dst.comment = src.comment
        for info in src.infolist():
            raw = src.read(info)
            if info.filename == part:
                xml = etree.fromstring(raw, etree.XMLParser(resolve_entities=False, no_network=True))
                ns = {"p": "http://schemas.openxmlformats.org/presentationml/2006/main",
                      "a": "http://schemas.openxmlformats.org/drawingml/2006/main"}
                nodes = xml.xpath(
                    "./p:cSld/p:spTree/p:sp[p:nvSpPr/p:cNvPr/@id=$id]/p:txBody/a:p/a:r/a:t",
                    namespaces=ns, id=str(shape_id))
                if len(nodes) != 1 or nodes[0].text != old:
                    raise ValueError("Ambiguous target run")
                nodes[0].text = new
                raw = etree.tostring(xml, encoding="UTF-8", xml_declaration=True, standalone=True)
            dst.writestr(info, raw)
    result = output.getvalue()
    if current(result, rule) != new:
        raise ValueError("PowerPoint verification failed")
    return result


def replace(path: Path, before: bytes, after: bytes) -> None:
    """Stage on the same filesystem and check again immediately before replacement."""
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        pending = Path(temp.name)
        try:
            temp.write(after)
            temp.flush()
            os.fsync(temp.fileno())
            temp.close()
            if path.is_symlink() or path.read_bytes() != before:
                raise ValueError("Presentation changed during review")
            os.replace(pending, path)
            if path.read_bytes() != after:
                raise OSError("Destination verification failed")
        finally:
            pending.unlink(missing_ok=True)
