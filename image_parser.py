"""Explicit manual-review boundary for handwritten image RFQs."""

from __future__ import annotations

from pathlib import Path

from extraction_models import RFQExtraction


def parse_handwritten_image(path: str | Path) -> RFQExtraction:
    source = Path(path)
    return RFQExtraction(
        source_file=source.name, source_format="image", stub=True, needs_review=True,
        issues=["Handwritten RFQ requires human transcription and verification; no items guessed"],
    )
