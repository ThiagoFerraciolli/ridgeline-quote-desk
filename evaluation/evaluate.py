"""Evaluate saved outputs only; this is the sole code path that reads answer keys.

Run: .venv/bin/python -m evaluation.evaluate

Definitions (all denominators are reported in results.json):
* Extraction accuracy = correct customer IDs and correct as_written, quantity,
  and normalized unit fields / (labeled customer IDs + 3*labeled lines +
  3*unexpected lines). Missing lines contribute zero correct fields.
* Matching precision = TP/(TP+FP); recall = TP/(TP+FN); F1 is their harmonic
  mean. TP is a selected, correct non-null product. A wrong selected product is
  both FP and FN. A selected product where the key expects null is FP. A missing
  or unmatched expected product is FN. Zero denominators yield 0.
* Coverage = selected products on labeled lines / labeled lines.
* Review rate = labeled output lines with needs_review / labeled output lines.
* Mandatory compliance = key-flagged lines carrying needs_review and the
  mandatory_review output flag / key-flagged lines.
* Threshold review applies only to selected matches with confidence below the
  threshold. Mandatory review and human approval remain in force at every
  threshold; changing a threshold does not change stored product decisions.
"""

from __future__ import annotations

import argparse
import json
import re
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


ROOT = Path(__file__).resolve().parents[1]
THRESHOLDS = (0.70, 0.80, 0.85, 0.90, 0.95)
SEVEN_METRICS = (
    "extraction_accuracy", "match_precision", "match_recall", "matching_f1",
    "matching_coverage", "review_rate", "mandatory_human_review_compliance",
)
UNIT_ALIASES = {
    "EACH": "EA", "EA": "EA", "BOX": "BX", "BOXES": "BX", "BX": "BX",
    "CASE": "CS", "CASES": "CS", "CS": "CS", "PACK": "PK", "PK": "PK",
    "PAIR": "PR", "PR": "PR", "FEET": "FT", "FT": "FT", "RL": "RL",
}


class EvaluationResults(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    threshold: float = Field(ge=0, le=1)
    extraction_accuracy: float = Field(ge=0, le=1)
    match_precision: float = Field(ge=0, le=1)
    match_recall: float = Field(ge=0, le=1)
    additional_metrics: dict[str, Any]


def _read_json(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path}: JSON root must be an object")
    return data


def _normalized_text(text: object) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", str(text or "").lower()))


def _text_evidence_matches(expected: object, observed: object) -> bool:
    expected_norm = _normalized_text(expected)
    observed_norm = _normalized_text(observed)
    return bool(expected_norm) and expected_norm in observed_norm


def _normalized_unit(value: object) -> str | None:
    if value is None:
        return None
    raw = str(value).strip().upper()
    return UNIT_ALIASES.get(raw, raw)


def _quantity_equal(expected: object, observed: object) -> bool:
    if expected is None or observed is None:
        return expected is None and observed is None
    if isinstance(expected, bool) or isinstance(observed, bool):
        return False
    try:
        return Decimal(str(expected)) == Decimal(str(observed))
    except InvalidOperation:
        return False


def _line_index(lines: list) -> tuple[dict[int, dict], int, int]:
    indexed = {}
    extras = 0
    selected_extras = 0
    for line in lines:
        if not isinstance(line, dict) or not isinstance(line.get("line"), int) or isinstance(line.get("line"), bool):
            extras += 1
            selected_extras += isinstance(line, dict) and line.get("ridgeline_part_number") is not None
            continue
        number = line["line"]
        if number in indexed:
            extras += 1
            selected_extras += line.get("ridgeline_part_number") is not None
        else:
            indexed[number] = line
    return indexed, extras, selected_extras


def _ratio(numerator: int, denominator: int) -> float:
    return round(numerator / denominator, 6) if denominator else 0.0


def evaluate(output_dir: str | Path, key_dir: str | Path,
             threshold: float = 0.85) -> EvaluationResults:
    if not 0 <= threshold <= 1:
        raise ValueError("Threshold must be between 0 and 1")
    output_dir, key_dir = Path(output_dir), Path(key_dir)
    key_paths = sorted(key_dir.glob("*.json"))
    if not key_paths:
        raise ValueError(f"No labeled answer keys found in {key_dir}")

    counts = {name: 0 for name in (
        "labeled_documents", "correct_customer_ids", "expected_lines", "observed_labeled_lines",
        "missing_lines", "unexpected_lines", "correct_text_fields", "correct_quantity_fields",
        "correct_unit_fields", "true_positives", "false_positives", "false_negatives",
        "selected_labeled_lines", "reviewed_labeled_lines", "mandatory_labeled_lines",
        "mandatory_compliant_lines",
    )}
    comparisons = []
    document_details = []
    for key_path in key_paths:
        key = _read_json(key_path)
        output_path = output_dir / key_path.name
        output = _read_json(output_path) if output_path.exists() else {}
        expected_lines = key.get("lines", [])
        observed_lines = output.get("lines", [])
        if not isinstance(expected_lines, list) or not isinstance(observed_lines, list):
            raise ValueError(f"{key_path.name}: lines must be arrays")
        expected_index, bad_key_lines, _ = _line_index(expected_lines)
        if bad_key_lines:
            raise ValueError(f"{key_path.name}: labeled lines have duplicate or invalid line numbers")
        observed_index, duplicate_or_invalid, duplicate_or_invalid_selected = _line_index(observed_lines)
        missing = set(expected_index) - set(observed_index)
        unexpected = (set(observed_index) - set(expected_index))
        extra_count = len(unexpected) + duplicate_or_invalid
        counts["labeled_documents"] += 1
        counts["correct_customer_ids"] += output.get("customer_id") == key.get("customer_id")
        counts["expected_lines"] += len(expected_lines)
        counts["observed_labeled_lines"] += len(observed_lines)
        counts["reviewed_labeled_lines"] += sum(
            isinstance(line, dict) and line.get("needs_review") is True for line in observed_lines
        )
        counts["missing_lines"] += len(missing)
        counts["unexpected_lines"] += extra_count
        counts["false_positives"] += duplicate_or_invalid_selected
        document_details.append({
            "rfq_id": key.get("rfq_id", key_path.stem), "expected_lines": len(expected_lines),
            "observed_lines": len(observed_lines), "missing_lines": len(missing),
            "unexpected_lines": extra_count, "customer_id_correct": output.get("customer_id") == key.get("customer_id"),
        })
        for number, expected in expected_index.items():
            observed = observed_index.get(number)
            if observed is None:
                if expected.get("expected_part_number") is not None:
                    counts["false_negatives"] += 1
                if expected.get("flags"):
                    counts["mandatory_labeled_lines"] += 1
                continue
            counts["correct_text_fields"] += _text_evidence_matches(expected.get("as_written"), observed.get("as_written"))
            counts["correct_quantity_fields"] += _quantity_equal(expected.get("quantity"), observed.get("quantity"))
            counts["correct_unit_fields"] += _normalized_unit(expected.get("unit")) == _normalized_unit(observed.get("unit"))
            reviewed = observed.get("needs_review") is True
            mandatory = bool(expected.get("flags"))
            if mandatory:
                counts["mandatory_labeled_lines"] += 1
                counts["mandatory_compliant_lines"] += reviewed and "mandatory_review" in observed.get("flags", [])
            selected = observed.get("ridgeline_part_number")
            expected_part = expected.get("expected_part_number")
            if selected is not None:
                counts["selected_labeled_lines"] += 1
                if selected == expected_part:
                    counts["true_positives"] += 1
                else:
                    counts["false_positives"] += 1
                    if expected_part is not None:
                        counts["false_negatives"] += 1
            elif expected_part is not None:
                counts["false_negatives"] += 1
            comparisons.append({
                "rfq_id": key_path.stem, "line": number, "expected_part": expected_part,
                "selected_part": selected, "correct_match": selected is not None and selected == expected_part,
                "mandatory": mandatory or "mandatory_review" in observed.get("flags", []),
                "needs_review": reviewed,
                "human_approval": "human_approval_required" in observed.get("flags", []),
                "confidence": observed.get("confidence") if isinstance(observed.get("confidence"), (float, int)) else None,
            })
        for number in unexpected:
            if observed_index[number].get("ridgeline_part_number") is not None:
                counts["false_positives"] += 1

    extraction_denominator = counts["labeled_documents"] + 3 * (counts["expected_lines"] + counts["unexpected_lines"])
    extraction_correct = (counts["correct_customer_ids"] + counts["correct_text_fields"] +
                          counts["correct_quantity_fields"] + counts["correct_unit_fields"])
    tp, fp, fn = (counts[name] for name in ("true_positives", "false_positives", "false_negatives"))
    precision = _ratio(tp, tp + fp)
    recall = _ratio(tp, tp + fn)
    f1 = round(2 * precision * recall / (precision + recall), 6) if precision + recall else 0.0

    threshold_rows = []
    for value in THRESHOLDS:
        threshold_only = sum(
            row["selected_part"] is not None and row["confidence"] is not None and row["confidence"] < value
            for row in comparisons
        )
        triage = [row for row in comparisons if row["mandatory"] or
                  (row["selected_part"] is not None and row["confidence"] is not None and row["confidence"] < value)]
        untriaged = [row for row in comparisons if row["selected_part"] is not None and row not in triage]
        incorrect_untriaged = sum(not row["correct_match"] for row in untriaged)
        threshold_rows.append({
            "threshold": value, "matching_precision": precision, "matching_recall": recall,
            "matching_f1": f1, "threshold_review_lines": threshold_only,
            "mandatory_review_lines": sum(row["mandatory"] for row in comparisons),
            "triage_review_lines": len(triage),
            "triage_review_rate": _ratio(len(triage), len(comparisons)),
            "human_approval_rate": _ratio(sum(row["needs_review"] and row["human_approval"] for row in comparisons),
                                          len(comparisons)),
            "untriaged_selected_lines": len(untriaged),
            "incorrect_untriaged_matches": incorrect_untriaged,
        })

    # Favor the highest threshold that adds no triage workload above the minimum
    # and leaves no observed incorrect match untriaged. Ties prefer more caution.
    eligible = [row for row in threshold_rows if row["incorrect_untriaged_matches"] == 0]
    if eligible:
        minimum_triage = min(row["triage_review_lines"] for row in eligible)
        recommended = max(row["threshold"] for row in eligible if row["triage_review_lines"] == minimum_triage)
    else:
        recommended = max(THRESHOLDS)

    all_output_lines = []
    for path in sorted(output_dir.glob("*.json")):
        data = _read_json(path)
        all_output_lines.extend(line for line in data.get("lines", []) if isinstance(line, dict))
    approval_count = sum(line.get("needs_review") is True and
                         "human_approval_required" in line.get("flags", []) for line in all_output_lines)
    internal_mandatory = [line for line in all_output_lines if "mandatory_review" in line.get("flags", [])]
    internal_mandatory_compliant = sum(line.get("needs_review") is True for line in internal_mandatory)

    return EvaluationResults(
        threshold=threshold,
        extraction_accuracy=_ratio(extraction_correct, extraction_denominator),
        match_precision=precision, match_recall=recall,
        additional_metrics={
            "matching_f1": f1,
            "matching_coverage": _ratio(counts["selected_labeled_lines"], counts["expected_lines"]),
            "review_rate": _ratio(counts["reviewed_labeled_lines"], counts["observed_labeled_lines"]),
            "mandatory_human_review_compliance": _ratio(counts["mandatory_compliant_lines"], counts["mandatory_labeled_lines"]),
            "all_output_human_approval_rate": _ratio(approval_count, len(all_output_lines)),
            "all_output_mandatory_review_compliance": _ratio(internal_mandatory_compliant, len(internal_mandatory)),
            "counts": {**counts, "extraction_correct_fields": extraction_correct,
                       "extraction_denominator": extraction_denominator,
                       "all_output_lines": len(all_output_lines),
                       "all_output_human_approval_lines": approval_count,
                       "all_output_mandatory_lines": len(internal_mandatory)},
            "threshold_comparison": threshold_rows,
            "recommended_threshold": recommended,
            "recommendation_reason": (
                "Highest tested threshold with the minimum observed triage workload and no incorrect "
                "untriaged selected matches. Threshold changes review triage, not matching decisions; "
                "every quote still needs human approval. Three labeled RFQs are too few to estimate future error rates."
            ),
            "classification": {
                "true_positive": "Selected non-null product equals labeled non-null product",
                "false_positive": "Selected product differs from label, or label is null; unexpected selected line also counts",
                "false_negative": "Labeled product is non-null but missing, unmatched, or incorrectly matched",
                "mandatory": "Labeled line has nonempty flags; compliant only when output needs_review is true and includes mandatory_review",
                "threshold_review": "Selected confidence is strictly less than threshold; mandatory conditions remain active",
                "text_evidence": "Normalized labeled as_written text appears in normalized output as_written text",
                "unit": "Case-insensitive EA/BX/CS/PK/PR/FT/RL aliases normalize; unknown units remain distinct",
            },
            "formulas": {
                "extraction_accuracy": "(correct customer IDs + correct text + quantity + normalized unit fields) / (labeled documents + 3*(labeled lines + unexpected lines))",
                "precision": "TP/(TP+FP), or 0 if denominator is zero",
                "recall": "TP/(TP+FN), or 0 if denominator is zero",
                "f1": "2*precision*recall/(precision+recall), or 0 if denominator is zero",
                "coverage": "selected products on labeled lines / labeled lines",
                "review_rate": "labeled output lines with needs_review=true / observed labeled output lines",
                "mandatory_compliance": "compliant labeled mandatory lines / labeled mandatory lines",
            },
            "documents": document_details,
            "limitations": [
                "Only files with labeled answer keys contribute to accuracy and matching metrics.",
                "The other three RFQs contribute to all-output approval checks only.",
                "Threshold comparisons reclassify saved confidences and do not rerun or alter the pipeline.",
            ],
        },
    )


def compare_baseline(current: EvaluationResults, baseline: dict) -> dict[str, dict[str, float]]:
    current_values = current.model_dump(mode="json")
    comparison = {}
    for name in SEVEN_METRICS:
        old = baseline[name] if name in baseline else baseline["additional_metrics"][name]
        new = current_values[name] if name in current_values else current_values["additional_metrics"][name]
        delta = round(new - old, 6)
        comparison[name] = {
            "baseline": old, "current": new, "change": delta,
            "absolute_change": round(abs(delta), 6),
        }
    return comparison


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Evaluate saved RFQ JSON drafts against labeled keys")
    parser.add_argument("--outputs", type=Path, default=ROOT / "outputs")
    parser.add_argument("--answer-keys", type=Path, default=ROOT / "answer_key")
    parser.add_argument("--results", type=Path, default=ROOT / "evaluation" / "results.json")
    parser.add_argument("--baseline", type=Path, default=ROOT / "evaluation" / "baseline.json")
    parser.add_argument("--threshold", type=float, default=0.85)
    args = parser.parse_args(argv)
    if not 0 <= args.threshold <= 1:
        parser.error("--threshold must be between 0 and 1")
    results = evaluate(args.outputs, args.answer_keys, args.threshold)
    if args.baseline.exists():
        results.additional_metrics["baseline_comparison"] = compare_baseline(
            results, _read_json(args.baseline)
        )
    payload = results.model_dump(mode="json")
    args.results.parent.mkdir(parents=True, exist_ok=True)
    args.results.write_text(json.dumps(payload, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(json.dumps({
        "results": str(args.results), "extraction_accuracy": results.extraction_accuracy,
        "match_precision": results.match_precision, "match_recall": results.match_recall,
        "matching_f1": results.additional_metrics["matching_f1"],
        "recommended_threshold": results.additional_metrics["recommended_threshold"],
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
