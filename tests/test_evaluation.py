import json

import pytest

from evaluation.evaluate import THRESHOLDS, EvaluationResults, compare_baseline, evaluate


def write_pair(tmp_path, key_lines, output_lines, customer_id="C1001"):
    keys = tmp_path / "keys"
    outputs = tmp_path / "outputs"
    keys.mkdir()
    outputs.mkdir()
    (keys / "rfq_sample.json").write_text(json.dumps({
        "rfq_id": "rfq_sample", "customer_id": customer_id, "lines": key_lines,
    }))
    (outputs / "rfq_sample.json").write_text(json.dumps({
        "rfq_id": "rfq_sample", "customer_id": customer_id, "lines": output_lines,
    }))
    return outputs, keys


def key_line(number, part, quantity=1, unit="EA", flags=None):
    return {
        "line": number, "as_written": f"item {number}", "quantity": quantity,
        "unit": unit, "expected_part_number": part, "flags": flags or [],
    }


def output_line(number, part, quantity=1, unit="EA", confidence=0.9,
                reviewed=True, flags=None):
    return {
        "line": number, "as_written": f"- item {number}", "quantity": quantity,
        "unit": unit, "ridgeline_part_number": part, "confidence": confidence,
        "needs_review": reviewed, "flags": flags or ["human_approval_required"],
    }


def test_metric_denominators_incorrect_and_unexpected_matches(tmp_path):
    outputs, keys = write_pair(
        tmp_path,
        [key_line(1, "RL100001"), key_line(2, "RL100002", quantity=5, unit="BX", flags=["human_review"])],
        [output_line(1, "RL100001"),
         output_line(2, "RL100003", quantity=6, unit="boxes", reviewed=False),
         output_line(3, "RL100004", reviewed=False)],
    )
    results = evaluate(outputs, keys)
    extra = results.additional_metrics
    assert results.extraction_accuracy == 0.6  # 6 correct / (1 customer + 3*(2 expected + 1 extra))
    assert results.match_precision == pytest.approx(1 / 3, abs=1e-6)
    assert results.match_recall == 0.5
    assert extra["matching_f1"] == 0.4
    assert extra["matching_coverage"] == 1.0
    assert extra["review_rate"] == pytest.approx(1 / 3, abs=1e-6)
    assert extra["mandatory_human_review_compliance"] == 0
    assert extra["counts"]["unexpected_lines"] == 1
    assert extra["counts"]["false_positives"] == 2
    assert extra["counts"]["false_negatives"] == 1


def test_missing_line_is_false_negative_and_extraction_miss(tmp_path):
    outputs, keys = write_pair(
        tmp_path,
        [key_line(1, "RL100001"), key_line(2, "RL100002", flags=["human_review"])],
        [output_line(1, "RL100001")],
    )
    results = evaluate(outputs, keys)
    assert results.extraction_accuracy == pytest.approx(4 / 7, abs=1e-6)
    assert results.match_precision == 1
    assert results.match_recall == 0.5
    assert results.additional_metrics["counts"]["missing_lines"] == 1
    assert results.additional_metrics["mandatory_human_review_compliance"] == 0


def test_null_expected_product_and_unit_normalization(tmp_path):
    outputs, keys = write_pair(
        tmp_path,
        [key_line(1, None, unit="CS", flags=["human_review"])],
        [output_line(1, None, unit="cases", confidence=None,
                     flags=["human_approval_required", "mandatory_review"])],
    )
    results = evaluate(outputs, keys)
    assert results.extraction_accuracy == 1
    assert results.additional_metrics["counts"]["correct_unit_fields"] == 1
    assert results.additional_metrics["mandatory_human_review_compliance"] == 1
    assert results.match_precision == 0 and results.match_recall == 0


def test_threshold_sweep_preserves_mandatory_review(tmp_path):
    outputs, keys = write_pair(
        tmp_path,
        [key_line(1, "RL100001"), key_line(2, "RL100002", flags=["human_review"])],
        [output_line(1, "RL100001", confidence=0.79),
         output_line(2, "RL100002", confidence=0.96,
                     flags=["human_approval_required", "mandatory_review"])],
    )
    results = evaluate(outputs, keys)
    rows = results.additional_metrics["threshold_comparison"]
    assert [row["threshold"] for row in rows] == list(THRESHOLDS)
    assert rows[0]["triage_review_lines"] == 1
    assert rows[1]["triage_review_lines"] == 2
    assert all(row["mandatory_review_lines"] == 1 for row in rows)
    assert all(row["matching_precision"] == 1 for row in rows)
    assert all(row["human_approval_rate"] == 1 for row in rows)
    assert results.additional_metrics["recommended_threshold"] == 0.7


def test_result_schema_and_threshold_validation(tmp_path):
    outputs, keys = write_pair(tmp_path, [key_line(1, "RL100001")], [output_line(1, "RL100001")])
    result = evaluate(outputs, keys)
    assert EvaluationResults.model_validate(result.model_dump()) == result
    with pytest.raises(ValueError, match="between 0 and 1"):
        evaluate(outputs, keys, threshold=1.1)


def test_baseline_comparison_reports_signed_and_absolute_changes(tmp_path):
    outputs, keys = write_pair(tmp_path, [key_line(1, "RL100001")], [output_line(1, "RL100001")])
    current = evaluate(outputs, keys)
    baseline = current.model_dump(mode="json")
    baseline["match_recall"] = 0.5
    comparison = compare_baseline(current, baseline)
    assert set(comparison) == {
        "extraction_accuracy", "match_precision", "match_recall", "matching_f1",
        "matching_coverage", "review_rate", "mandatory_human_review_compliance",
    }
    assert comparison["match_recall"] == {
        "baseline": 0.5, "current": 1.0, "change": 0.5, "absolute_change": 0.5,
    }


def test_duplicate_unexpected_selected_line_counts_false_positive(tmp_path):
    outputs, keys = write_pair(
        tmp_path, [key_line(1, "RL100001")],
        [output_line(1, "RL100001"), output_line(1, "RL100002")],
    )
    results = evaluate(outputs, keys)
    assert results.additional_metrics["counts"]["unexpected_lines"] == 1
    assert results.additional_metrics["counts"]["false_positives"] == 1
