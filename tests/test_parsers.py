from pathlib import Path

import pytest
from pydantic import ValidationError

from catalog import Catalog
from email_parser import parse_email
from excel_parser import parse_excel
from extraction_models import ExtractedItem
from image_parser import parse_handwritten_image
from parser_common import normalize_unit, resolve_customer
from pdf_parser import parse_pdf
from rfq_parsers import parse_rfq


ROOT = Path(__file__).resolve().parents[1]
RFQS = ROOT / "rfqs"


@pytest.fixture(scope="module")
def catalog():
    return Catalog.load(ROOT)


@pytest.mark.parametrize(
    ("filename", "customer_id", "count", "format_name"),
    [
        ("rfq_01_email.txt", "C1003", 5, "email"),
        ("rfq_02_clearwater.pdf", "C1007", 6, "pdf"),
        ("rfq_03_tricounty.xlsx", "C1010", 8, "excel"),
        ("rfq_04_handwritten.png", None, 0, "image"),
        ("rfq_05_forwarded_chain.txt", "C1009", 3, "email"),
        ("rfq_06_messy.txt", "C1008", 6, "email"),
    ],
)
def test_all_original_rfqs(filename, customer_id, count, format_name, catalog):
    result = parse_rfq(RFQS / filename, catalog)
    assert result.customer_id == customer_id
    assert len(result.items) == count
    assert result.source_format == format_name
    assert result.needs_review


def test_email_preserves_original_quantity_and_units(catalog):
    result = parse_email(RFQS / "rfq_01_email.txt", catalog)
    assert result.items[0].source_text == "- 20 ea 6204-2RS bearings"
    assert result.items[0].quantity == 20
    assert (result.items[0].original_unit, result.items[0].normalized_unit) == ("ea", "EA")
    assert result.items[2].supplier_reference == "RL159429"
    assert result.items[3].original_unit == "boxes"
    assert result.items[3].normalized_unit == "BX"
    assert result.items[4].needs_review
    assert any("From:" in detail for detail in result.customer_details)


def test_pdf_supplier_references_and_review_flags(catalog):
    result = parse_pdf(RFQS / "rfq_02_clearwater.pdf", catalog)
    assert result.items[0].supplier_reference == "APX-BB-6206ZZ"
    assert result.items[0].quantity == 12
    assert any("discontinued" in issue for issue in result.items[2].issues)
    assert any("Unresolved supplier" in issue for issue in result.items[3].issues)
    assert any("Ship to:" in detail for detail in result.customer_details)


def test_excel_conflict_notes_and_unit(catalog):
    result = parse_excel(RFQS / "rfq_03_tricounty.xlsx", catalog)
    assert result.items[2].needs_review
    assert result.items[2].supplier_reference is None
    assert result.items[2].description == '1/2" brass ball valve FP'
    assert 'same as above but 1/2"' in result.items[2].source_text
    assert any("previous line" in issue for issue in result.items[2].issues)
    assert result.items[4].needs_review
    assert any("check thickness" in note for note in result.items[4].notes)
    assert result.items[5].original_unit == "PAIL"
    assert result.items[5].normalized_unit is None
    assert result.items[6].normalized_unit == "CS"
    assert any("Unresolved supplier" in issue for issue in result.items[7].issues)
    assert any("Dock closes" in note for note in result.notes)
    assert any("Contact:" in detail for detail in result.customer_details)


def test_forwarded_corrections_replace_original_values_once(catalog):
    result = parse_email(RFQS / "rfq_05_forwarded_chain.txt", catalog)
    motor, gasket, grease = result.items
    assert "3 HP" in motor.source_text and "5 HP" in motor.description
    assert motor.quantity == 2
    assert gasket.quantity == 40 and "qty 20" in gasket.source_text
    assert grease.quantity == 3 and grease.normalized_unit == "CS"


def test_messy_quantities_and_unresolved_reference(catalog):
    result = parse_email(RFQS / "rfq_06_messy.txt", catalog)
    assert result.items[0].quantity == 300 and result.items[0].needs_review
    assert result.items[1].quantity is None and result.items[1].quantity_text == "a few"
    assert result.items[2].supplier_reference == "NF-778812"
    assert any("Unresolved supplier" in issue for issue in result.items[2].issues)
    assert result.items[-1].quantity is None and result.items[-1].needs_review


def test_handwritten_stub_has_no_guessed_items(catalog):
    result = parse_handwritten_image(RFQS / "rfq_04_handwritten.png")
    assert result.stub and result.needs_review
    assert not result.items and result.customer_id is None
    assert "transcription" in result.issues[0]


def test_schema_and_customer_evidence(catalog):
    assert normalize_unit("cases") == "CS"
    assert resolve_customer("Kowalski Machine", catalog) == (None, None)
    with pytest.raises(ValidationError):
        ExtractedItem(source_text="request", description="unknown", quantity=None)
    with pytest.raises(ValueError, match="Unsupported RFQ format"):
        parse_rfq(RFQS / "unsupported.doc", catalog)
