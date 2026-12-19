"""Generate standalone inputs using fictional figures and public registry metadata."""

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

from pptx import Presentation
from pptx.util import Inches, Pt

from .engine import _actor


def create(root: Path):
    root.mkdir(mode=0o700, parents=True, exist_ok=False)

    def write(name, data):
        (root / name).write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

    write("workflows.json", [
        {"name": "forecast", "kind": "slide", "enabled": True, "mode": "review",
         "reviewer": _actor(), "source": "finance.csv", "project": "project:atlas",
         "field": "forecast", "deck": "review.pptx", "slide": 2, "shape": "forecast",
         "focus": "active.json", "calendar": "calendar.json", "minimum_delta": "5"},
        {"name": "landscape", "kind": "trial", "enabled": True, "mode": "suggest",
         "nct_id": "NCT03548935", "source": "study.json", "portfolio": "portfolio.csv"},
    ])
    write("active.json", {"document": "review.pptx"})
    write("calendar.json", [{"id": "atlas-review", "project": "project:atlas",
                             "document": "review.pptx",
                             "start": (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()}])
    (root / "finance.csv").write_text("identity_key,forecast\nproject:atlas,135\n")
    (root / "portfolio.csv").write_text(
        "portfolio,nct_id,reviewed\nExample portfolio,NCT03548935,2021-10-01\n")
    # Hand-selected public fields, https://clinicaltrials.gov/study/NCT03548935
    write("study.json", {"protocolSection": {
        "identificationModule": {"nctId": "NCT03548935"},
        "statusModule": {"overallStatus": "COMPLETED",
                         "lastUpdatePostDateStruct": {"date": "2021-11-19"}}}})
    deck = Presentation()
    cover = deck.slides.add_slide(deck.slide_layouts[0])
    cover.shapes.title.text = "Atlas project review"
    cover.placeholders[1].text = "Finance  /  Forecast review"
    page = deck.slides.add_slide(deck.slide_layouts[5])
    page.shapes.title.text = "Annual forecast (GBP thousands)"
    shape = page.shapes.add_textbox(Inches(1), Inches(2), Inches(5), Inches(2))
    shape.name = "forecast"
    shape.text = "120"
    run = shape.text_frame.paragraphs[0].runs[0]
    run.font.size = Pt(60)
    run.font.bold = True
    deck.save(root / "review.pptx")
