from pathlib import Path

import pytest
from pydantic import ValidationError

from catalog import Catalog, CrossReference, Product
from extraction_models import ExtractedItem
from parser_common import make_item
from product_matching import MatchResult, ProductMatcher


ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def matcher():
    return ProductMatcher(Catalog.load(ROOT))


def item(description, quantity="1", unit="EA", reference=None, issues=None):
    return make_item(description, description, quantity, unit, reference,
                     [description], issues=issues)


def test_exact_identifier_precedes_description(matcher):
    request = item("ANSI #40 roller chain, 10 ft box", reference="RL159429")
    result = matcher.match(request)
    assert result.status == "matched"
    assert result.selected_product_id == "RL159429"
    assert result.confidence == 1
    assert result.candidates[0].source == "exact_product_id"


def test_authoritative_supplier_reference(matcher):
    request = item("Ball bearing 6206 ZZ shielded", reference="APX-BB-6206ZZ")
    result = matcher.match(request, "Apex Industrial")
    assert result.status == "matched"
    assert result.selected_product_id == "RL178907"
    assert result.confidence == 0.94


def test_description_fallback_uses_model_and_specification(matcher):
    result = matcher.match(item("6204-2RS bearing"))
    assert result.status == "matched"
    assert result.selected_product_id == "RL171482"
    assert result.candidates[0].source == "description"
    belt = matcher.match(item("A42 v-belts", unit=None))
    assert belt.status == "matched"
    assert belt.selected_product_id == "RL112676"


def test_fastener_length_disambiguates_same_thread_and_grade(matcher):
    result = matcher.match(item('1/2-13 x 2" grade 8 hex bolts', unit="BX"))
    assert result.status == "matched"
    assert result.selected_product_id == "RL165435"
    incompatible = matcher.match(item('1/2-13 x 2" grade 8 hex bolts', unit="BX",
                                      reference="RL194098"))
    assert incompatible.status == "unmatched"
    assert any("fastener_length_in" in reason for reason in incompatible.rationale)


def test_unmapped_supplier_reference_uses_only_strong_description_evidence(matcher):
    supported = matcher.match(item("Hyd. return element 10 micron cellulose",
                                   reference="APX-FL-HE10"), "Apex Industrial")
    assert supported.status == "matched"
    assert supported.selected_product_id == "RL194646"
    assert supported.mandatory_review
    assert any("No authoritative cross-reference" in reason for reason in supported.rationale)
    insufficient = matcher.match(item("Chlorine residual test kit", reference="NF-999120"),
                                 "Northfield Supply")
    assert insufficient.status == "unmatched"
    assert insufficient.selected_product_id is None


def test_conflicting_supplier_mappings_are_ambiguous(matcher):
    request = item("3/8 push-to-connect fitting", reference="NF-610338")
    result = matcher.match(request, "Northfield Supply")
    assert result.status == "ambiguous"
    assert result.selected_product_id is None
    assert result.mandatory_review
    assert {c.product_id for c in result.candidates} == {"RL177128", "RL107716"}


def test_incompatible_specification_blocks_authoritative_match(matcher):
    request = item("6205-2RS bearing", reference="RL171482")
    result = matcher.match(request)
    assert result.status == "unmatched"
    assert result.selected_product_id is None
    assert any("bearing_series" in reason for reason in result.rationale)


def test_discontinued_product_is_not_substituted(matcher):
    result = matcher.match(item("JIC -08 x 1/2 NPT 90 elbow", reference="APX-HF-JIC08-90"),
                           "Apex Industrial")
    assert result.status == "unmatched"
    assert result.selected_product_id is None
    assert result.candidates[0].product_id == "RL150432"
    assert "RL120374" in result.candidates[0].review_reasons[0]
    assert result.mandatory_review
    direct = matcher.match(item("JIC -08 x 1/2 NPT 90 elbow", reference="RL150432"))
    assert direct.status == "unmatched"
    assert direct.candidates[0].product_id == "RL150432"


def test_packaging_mismatch_and_mapping_note_require_review(matcher):
    result = matcher.match(item("3/4 brass ball valve FP", unit="BX", reference="NF-220418"),
                           "Northfield Supply")
    assert result.status == "matched"
    assert result.mandatory_review
    assert any("Unit/packaging" in reason for reason in result.candidates[0].review_reasons)
    qualified = matcher.match(item('3" flange gasket 150#', reference="NF-118204"),
                              "Northfield Supply")
    assert qualified.status == "matched"
    assert qualified.mandatory_review
    assert any("check thickness" in reason for reason in qualified.candidates[0].review_reasons)
    pack_count = matcher.match(item("Food-grade H1 grease, case of 12", unit="CS",
                                    reference="RL184696"))
    assert pack_count.status == "matched"
    assert pack_count.mandatory_review
    assert any("Pack count differs" in reason for reason in pack_count.candidates[0].review_reasons)


def test_threshold_review_is_separate_from_mandatory_review(matcher):
    low = matcher.match(item("food grade grease cartridges", unit="CS"))
    assert low.status == "matched"
    assert low.threshold_review and not low.mandatory_review
    high_threshold = ProductMatcher(matcher.catalog, review_threshold=0.95)
    exact = high_threshold.match(item("Ball bearing 6206 ZZ shielded", reference="APX-BB-6206ZZ"),
                                 "Apex Industrial")
    assert exact.threshold_review and not exact.mandatory_review
    flagged = matcher.match(item("6204-2RS bearing", issues=["Original quantity needs confirmation"]))
    assert flagged.extraction_needs_review and flagged.mandatory_review
    assert "Original quantity needs confirmation" in flagged.extraction_issues


def test_unmatched_and_reference_without_supplier(matcher):
    assert matcher.match(item("forklift tires 18x7-8")).status == "unmatched"
    assert matcher.match(item("unknown", reference="RL999999")).status == "unmatched"
    assert matcher.match(item("ball bearing", reference="APX-BB-6206ZZ")).status == "unmatched"


def test_ambiguous_description_candidates_are_not_forced():
    base = Product.model_validate({
        "part_number": "RL100001", "description": "Bearing 6204-2RS", "category": "Bearings",
        "unit": "EA", "list_price": "5.00", "status": "active", "replaced_by": None,
        "primary_warehouse": "DAL",
    })
    twin = base.model_copy(update={"part_number": "RL100002"})
    catalog = Catalog([], [base, twin], [])
    result = ProductMatcher(catalog).match(item("Bearing 6204-2RS"))
    assert result.status == "ambiguous"
    assert result.selected_product_id is None


def test_result_schema_rejects_invalid_confidence_and_selection():
    with pytest.raises(ValidationError):
        MatchResult(status="matched", selected_product_id="RL100001", confidence=1.2,
                    rationale=[], extraction_needs_review=False, mandatory_review=False,
                    threshold_review=False, needs_review=False)
    with pytest.raises(ValidationError):
        MatchResult(status="matched", selected_product_id="RL100001", confidence=1,
                    rationale=[], extraction_needs_review=False, mandatory_review=False,
                    threshold_review=False, needs_review=False)
