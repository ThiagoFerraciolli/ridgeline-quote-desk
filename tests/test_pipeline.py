import json
from pathlib import Path

import pytest
from pydantic import ValidationError

import pipeline
from catalog import Catalog
from check_submission import _validate_output
from pipeline import OutputDocument, RFQ_FILES, run_pipeline


ROOT = Path(__file__).resolve().parents[1]
EXPECTED_OUTPUTS = {Path(name).stem + ".json" for name in RFQ_FILES}
REQUIRED_LINE_KEYS = {
    "line", "as_written", "quantity", "unit", "ridgeline_part_number",
    "match_method", "confidence", "needs_review", "flags", "note",
}


def load_outputs(directory):
    return {path.name: json.loads(path.read_text()) for path in directory.glob("*.json")}


def test_all_six_outputs_validate_and_require_approval(tmp_path):
    summary = run_pipeline(output_dir=tmp_path)
    assert summary["processed"] == summary["written"] == 6
    assert summary["failed"] == 0
    assert summary["elapsed_seconds"] >= 0
    outputs = load_outputs(tmp_path)
    assert set(outputs) == EXPECTED_OUTPUTS
    for filename, data in outputs.items():
        failures, warnings = _validate_output(data, Path(filename).stem)
        assert failures == [] and warnings == []
        model = OutputDocument.model_validate(data)
        assert model.rfq_id == Path(filename).stem
        assert set(data) == {"rfq_id", "customer_id", "lines", "customer_name", "non_item_rows"}
        assert [line["line"] for line in data["lines"]] == list(range(1, len(data["lines"]) + 1))
        for line in data["lines"]:
            assert set(line) == REQUIRED_LINE_KEYS
            assert line["needs_review"] and "human_approval_required" in line["flags"]
            assert 0 <= line["confidence"] <= 1 if line["confidence"] is not None else True

    handwritten = outputs["rfq_04_handwritten.json"]
    assert len(handwritten["lines"]) == 1
    assert "stub" in handwritten["lines"][0]["flags"]
    assert "transcription" in handwritten["lines"][0]["note"]
    assert handwritten["lines"][0]["ridgeline_part_number"] is None
    assert outputs["rfq_05_forwarded_chain.json"]["lines"][0]["quantity"] == 2
    assert outputs["rfq_05_forwarded_chain.json"]["lines"][1]["quantity"] == 40
    assert outputs["rfq_06_messy.json"]["lines"][1]["quantity"] is None
    assert "mandatory_review" in outputs["rfq_06_messy.json"]["lines"][1]["flags"]


def test_catalog_backed_quote_units_keep_original_evidence_and_review(tmp_path):
    assert run_pipeline(output_dir=tmp_path)["failed"] == 0
    outputs = load_outputs(tmp_path)
    email = outputs["rfq_01_email.json"]["lines"]
    assert email[1]["unit"] == "EA"
    assert email[2]["unit"] == "BX"
    assert email[3]["ridgeline_part_number"] == "RL165435"
    for line in (email[1], email[2]):
        assert "catalog_unit_inferred" in line["flags"]
        assert "mandatory_review" in line["flags"]
        assert "original unit was unstated" in line["note"]
    excel = outputs["rfq_03_tricounty.json"]["lines"]
    assert excel[2]["ridgeline_part_number"] == "RL172063"
    assert "mandatory_review" in excel[2]["flags"]
    assert excel[5]["unit"] == "EA"
    assert "Original unit: PAIL" in excel[5]["note"]
    assert "catalog_unit_inferred" in excel[5]["flags"]
    pdf = outputs["rfq_02_clearwater.json"]["lines"]
    assert pdf[3]["ridgeline_part_number"] == "RL194646"
    assert "mandatory_review" in pdf[3]["flags"]
    assert pdf[2]["ridgeline_part_number"] is None
    assert email[4]["ridgeline_part_number"] is None
    assert excel[7]["ridgeline_part_number"] is None
    assert all(line["needs_review"] and "human_approval_required" in line["flags"]
               for data in outputs.values() for line in data["lines"])


def test_catalog_loads_once(monkeypatch, tmp_path):
    original = Catalog.load
    calls = []

    def counted(directory):
        calls.append(directory)
        return original(directory)

    monkeypatch.setattr(Catalog, "load", counted)
    summary = run_pipeline(output_dir=tmp_path)
    assert summary["failed"] == 0
    assert len(calls) == 1


def test_one_document_failure_does_not_stop_the_others(monkeypatch, tmp_path):
    original = pipeline.parse_rfq

    def one_fails(path, catalog):
        if path.name == "rfq_02_clearwater.pdf":
            raise RuntimeError("deliberate parser failure")
        return original(path, catalog)

    monkeypatch.setattr(pipeline, "parse_rfq", one_fails)
    summary = run_pipeline(output_dir=tmp_path)
    assert summary["processed"] == 6
    assert summary["written"] == 5
    assert summary["failed"] == 1
    assert "deliberate parser failure" in summary["failures"]["rfq_02_clearwater.pdf"]
    assert "rfq_06_messy.json" in load_outputs(tmp_path)
    assert "rfq_02_clearwater.json" not in load_outputs(tmp_path)


def test_threshold_configuration_and_mandatory_review(tmp_path):
    low = tmp_path / "low"
    high = tmp_path / "high"
    assert run_pipeline(output_dir=low, threshold=0)["failed"] == 0
    assert run_pipeline(output_dir=high, threshold=1)["failed"] == 0
    low_lines = load_outputs(low)["rfq_02_clearwater.json"]["lines"]
    high_lines = load_outputs(high)["rfq_02_clearwater.json"]["lines"]
    assert "threshold_review" not in low_lines[0]["flags"]
    assert "threshold_review" in high_lines[0]["flags"]
    assert "mandatory_review" in low_lines[2]["flags"]
    assert "mandatory_review" in high_lines[2]["flags"]
    with pytest.raises(ValueError, match="between 0 and 1"):
        run_pipeline(output_dir=tmp_path / "invalid", threshold=1.1)


def test_invalid_output_is_rejected_before_persistence(tmp_path):
    with pytest.raises(ValidationError):
        OutputDocument.model_validate({
            "rfq_id": "bad", "customer_id": None, "customer_name": None,
            "non_item_rows": [], "lines": [{
                "line": 1, "as_written": "item", "quantity": 1, "unit": "EA",
                "ridgeline_part_number": None, "match_method": None,
                "confidence": 1.5, "needs_review": False, "flags": [], "note": None,
            }],
        })
    assert not list(tmp_path.iterdir())
