"""Build review-only RFQ JSON drafts from the six supplied documents.

Run: .venv/bin/python pipeline.py --threshold 0.85
"""

from __future__ import annotations

import argparse
import json
import os
import tempfile
import time
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from catalog import Catalog
from extraction_models import ExtractedItem, RFQExtraction
from product_matching import MatchResult, ProductMatcher
from rfq_parsers import parse_rfq


ROOT = Path(__file__).resolve().parent
RFQ_FILES = (
    "rfq_01_email.txt",
    "rfq_02_clearwater.pdf",
    "rfq_03_tricounty.xlsx",
    "rfq_04_handwritten.png",
    "rfq_05_forwarded_chain.txt",
    "rfq_06_messy.txt",
)
MatchMethod = Literal["ridgeline_part_number", "cross_reference", "description", "llm"]


class OutputLine(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    line: int = Field(ge=1)
    as_written: str = Field(min_length=1)
    quantity: float | int | None
    unit: str | None
    ridgeline_part_number: str | None
    match_method: MatchMethod | None
    confidence: float | int | None = Field(ge=0, le=1)
    needs_review: bool
    flags: list[str]
    note: str | None = None

    @model_validator(mode="after")
    def approval_required(self) -> OutputLine:
        if not self.needs_review or "human_approval_required" not in self.flags:
            raise ValueError("Every quote line requires human approval")
        if (self.ridgeline_part_number is None) != (self.match_method is None):
            raise ValueError("Only a selected match may have a match method")
        return self


class OutputDocument(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    rfq_id: str = Field(min_length=1)
    customer_id: str | None
    lines: list[OutputLine] = Field(min_length=1)
    customer_name: str | None = None
    non_item_rows: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def sequential_lines(self) -> OutputDocument:
        if [line.line for line in self.lines] != list(range(1, len(self.lines) + 1)):
            raise ValueError("Output lines must be numbered consecutively from 1")
        return self


def _line_note(item: ExtractedItem, match: MatchResult, doc: RFQExtraction,
               unit_note: str | None = None) -> str:
    details = [f"Original description: {item.description}"]
    if item.supplier_reference:
        details.append(f"Supplier reference: {item.supplier_reference}")
    if item.quantity_text is not None:
        details.append(f"Original quantity: {item.quantity_text}")
    if item.original_unit is not None:
        details.append(f"Original unit: {item.original_unit}")
    if unit_note:
        details.append(unit_note)
    if item.specifications:
        details.append("Specifications: " + "; ".join(item.specifications))
    if item.notes:
        details.append("Extraction notes: " + "; ".join(item.notes))
    if item.issues:
        details.append("Extraction issues: " + "; ".join(item.issues))
    if doc.issues:
        details.append("Document issues: " + "; ".join(doc.issues))
    if match.rationale:
        details.append("Matching rationale: " + "; ".join(match.rationale))
    if match.candidates:
        details.append("Candidates: " + "; ".join(
            f"{candidate.product_id} ({candidate.confidence:.3f}; "
            f"{', '.join(candidate.review_reasons) or 'no candidate qualifications'})"
            for candidate in match.candidates
        ))
    details.append("Human approval required before issuing a quote")
    return " | ".join(details)


def _output_line(number: int, item: ExtractedItem, match: MatchResult,
                 doc: RFQExtraction, catalog: Catalog) -> OutputLine:
    method = None
    if match.status == "matched":
        method = {
            "exact_product_id": "ridgeline_part_number",
            "supplier_cross_reference": "cross_reference",
            "description": "description",
        }[match.candidates[0].source]
    unit = item.normalized_unit or item.original_unit
    unit_note = None
    if match.selected_product_id and item.normalized_unit is None:
        product = catalog.products[match.selected_product_id]
        if item.original_unit is None:
            unit = product.unit
            unit_note = f"Quote unit {unit} inferred from selected catalog product; original unit was unstated"
        elif (item.original_unit.strip().upper() == "PAIL" and product.unit == "EA"
              and "pail" in product.description.lower()):
            unit = product.unit
            unit_note = "Customer PAIL corresponds to one catalog EA containing a pail; confirm conversion"
    flags = ["human_approval_required"]
    if match.status != "matched":
        flags.append(match.status)
    if item.needs_review or doc.customer_id is None or doc.issues or match.mandatory_review or unit_note:
        flags.append("mandatory_review")
    if unit_note:
        flags.append("catalog_unit_inferred")
    if match.threshold_review:
        flags.append("threshold_review")
    if item.issues:
        flags.append("extraction_issue")
    if any(candidate.review_reasons for candidate in match.candidates):
        flags.append("qualified_candidate")
    return OutputLine(
        line=number, as_written=item.source_text, quantity=float(item.quantity) if item.quantity is not None else None,
        unit=unit,
        ridgeline_part_number=match.selected_product_id,
        match_method=method, confidence=match.confidence,
        needs_review=True, flags=flags, note=_line_note(item, match, doc, unit_note),
    )


def build_output(doc: RFQExtraction, matcher: ProductMatcher, rfq_id: str) -> OutputDocument:
    non_item_rows = [*doc.customer_details, *doc.notes, *doc.issues]
    if doc.stub:
        reason = "; ".join(doc.issues) or "Manual transcription required"
        line = OutputLine(
            line=1, as_written="Handwritten image RFQ; item details not transcribed",
            quantity=None, unit=None, ridgeline_part_number=None, match_method=None,
            confidence=None, needs_review=True,
            flags=["stub", "human_approval_required", "mandatory_review"],
            note=f"{reason}. Human approval required before issuing a quote.",
        )
        return OutputDocument(rfq_id=rfq_id, customer_id=doc.customer_id,
                              customer_name=doc.customer_text, lines=[line],
                              non_item_rows=non_item_rows)
    if not doc.items:
        raise ValueError(f"{rfq_id}: no extracted items")
    lines = []
    for number, item in enumerate(doc.items, start=1):
        competitor = None
        if item.supplier_reference and not item.supplier_reference.startswith("RL"):
            if doc.source_format == "pdf":
                competitor = "Apex Industrial"
            elif doc.source_format == "excel" or item.supplier_reference.startswith("NF-"):
                competitor = "Northfield Supply"
        match = matcher.match(item, competitor)
        lines.append(_output_line(number, item, match, doc, matcher.catalog))
    return OutputDocument(rfq_id=rfq_id, customer_id=doc.customer_id,
                          customer_name=doc.customer_text, lines=lines,
                          non_item_rows=non_item_rows)


def _persist_validated(output: OutputDocument, path: Path) -> None:
    payload = output.model_dump(mode="json", exclude_none=False)
    # Round-trip validation catches serialization changes before touching the destination.
    OutputDocument.model_validate(json.loads(json.dumps(payload, allow_nan=False)))
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_name = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent,
                                         prefix=f".{path.stem}.", suffix=".tmp",
                                         delete=False) as stream:
            temp_name = stream.name
            json.dump(payload, stream, indent=2, ensure_ascii=False, allow_nan=False)
            stream.write("\n")
        os.replace(temp_name, path)
    finally:
        if temp_name and os.path.exists(temp_name):
            os.unlink(temp_name)


def run_pipeline(catalog_dir: Path = ROOT, rfq_dir: Path = ROOT / "rfqs",
                 output_dir: Path = ROOT / "outputs", threshold: float = 0.85) -> dict:
    started = time.perf_counter()
    if not 0 <= threshold <= 1:
        raise ValueError("Confidence threshold must be between 0 and 1")
    catalog = Catalog.load(catalog_dir)
    matcher = ProductMatcher(catalog, review_threshold=threshold)
    failures = {}
    written = []
    for filename in RFQ_FILES:
        source = rfq_dir / filename
        try:
            document = parse_rfq(source, catalog)
            output = build_output(document, matcher, source.stem)
            _persist_validated(output, output_dir / f"{source.stem}.json")
            written.append(f"{source.stem}.json")
        except Exception as exc:
            failures[filename] = f"{type(exc).__name__}: {exc}"
    return {
        "processed": len(RFQ_FILES), "written": len(written), "failed": len(failures),
        "outputs": written, "failures": failures,
        "elapsed_seconds": round(time.perf_counter() - started, 3),
        "approval": "All generated quotes require human approval before issue",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build review-only RFQ JSON drafts")
    parser.add_argument("--threshold", type=float, default=0.85,
                        help="Review confidence threshold from 0 to 1 (default: 0.85)")
    parser.add_argument("--catalog-dir", type=Path, default=ROOT)
    parser.add_argument("--rfq-dir", type=Path, default=ROOT / "rfqs")
    parser.add_argument("--output-dir", type=Path, default=ROOT / "outputs")
    args = parser.parse_args(argv)
    if not 0 <= args.threshold <= 1:
        parser.error("--threshold must be between 0 and 1")
    summary = run_pipeline(args.catalog_dir, args.rfq_dir, args.output_dir, args.threshold)
    print(json.dumps(summary, indent=2))
    return 1 if summary["failed"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
