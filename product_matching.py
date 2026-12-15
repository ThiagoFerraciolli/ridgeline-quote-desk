"""Deterministic, explainable catalog matching; no substitutions or quoting."""

from __future__ import annotations

import re
from fractions import Fraction
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from catalog import Catalog, Product
from extraction_models import ExtractedItem


class MatchCandidate(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    product_id: str
    confidence: float = Field(ge=0, le=1)
    source: Literal["exact_product_id", "supplier_cross_reference", "description"]
    rationale: list[str]
    review_reasons: list[str] = Field(default_factory=list)


class MatchResult(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["matched", "ambiguous", "unmatched"]
    selected_product_id: str | None = None
    confidence: float = Field(ge=0, le=1)
    candidates: list[MatchCandidate] = Field(default_factory=list)
    rationale: list[str]
    extraction_needs_review: bool
    extraction_issues: list[str] = Field(default_factory=list)
    mandatory_review: bool
    threshold_review: bool
    needs_review: bool

    @model_validator(mode="after")
    def consistent_result(self) -> MatchResult:
        if (self.status == "matched") != (self.selected_product_id is not None):
            raise ValueError("Only matched results may select a product")
        if self.selected_product_id and self.selected_product_id not in {c.product_id for c in self.candidates}:
            raise ValueError("Selected product must be a candidate")
        if self.needs_review != (self.mandatory_review or self.threshold_review):
            raise ValueError("Review flags are inconsistent")
        return self


_STOP = {"a", "an", "and", "as", "for", "in", "of", "the", "to", "with", "x", "qty", "ea", "each"}
_CATEGORY_WORDS = {
    "bearing": "Bearings", "belt": "Power Transmission", "chain": "Power Transmission",
    "bolt": "Fasteners", "screw": "Fasteners", "gasket": "Sealing", "oring": "Sealing",
    "o-ring": "Sealing", "valve": "Valves", "motor": "Motors", "glove": "Safety",
    "filter": "Filtration", "grease": "Lubrication", "oil": "Lubrication",
}


def _tokens(text: str) -> set[str]:
    return {token for token in re.findall(r"[a-z]+\d*[a-z]*|\d+[a-z]+", text.lower()) if token not in _STOP}


def _attributes(text: str) -> dict[str, str]:
    """Extract only recognizable, product-defining specifications."""
    lower = text.lower()
    attributes = {}
    patterns = {
        "bearing_series": r"\b(62\d{2})\b",
        "bearing_seal": r"\b(2rs|zz)\b",
        "belt_size": r"\b([ab]\d{2})\b",
        "motor_hp": r"\b(\d+(?:\.\d+)?)\s*hp\b",
        "grade": r"\b(?:grade|gr)\s*([58])\b",
        "thread": r"\b(\d/\d-\d{2})\b",
        "micron": r"\b(\d+)\s*micron\b",
        "merv": r"\bmerv\s*(\d+)\b",
        "aw_oil": r"\baw\s*(\d+)\b",
        "chain_size": r"#\s*(\d{2})\b",
        "gasket_rating": r"\b(150)\s*(?:#|lb)\b",
    }
    for name, pattern in patterns.items():
        if match := re.search(pattern, lower):
            attributes[name] = match.group(1)
    if re.search(r"\b\d/\d-\d{2}\b", lower):
        if match := re.search(r"\b\d/\d-\d{2}\s*x\s*(\d+(?:-\d+/\d+|/\d+)?)\b", lower):
            raw_length = match.group(1)
            if "-" in raw_length:
                whole, fraction = raw_length.split("-", 1)
                length = Fraction(int(whole)) + Fraction(fraction)
            else:
                length = Fraction(raw_length)
            attributes["fastener_length_in"] = str(float(length))
    if "stainless" in lower or re.search(r"\b316\s*ss\b", lower):
        attributes["material"] = "stainless"
    elif "brass" in lower:
        attributes["material"] = "brass"
    if "cellulose" in lower:
        attributes["filter_media"] = "cellulose"
    elif "glass fiber" in lower:
        attributes["filter_media"] = "glass fiber"
    if "food grade" in lower or "food-grade" in lower or "h1 grease" in lower:
        attributes["food_grade"] = "yes"
    if match := re.search(r"\b(\d+(?:/\d+)?)\s*(?:in|\")(?=[^,;]{0,30}\b(?:valve|gasket)\b)", lower):
        attributes["nominal_size"] = match.group(1)
    elif match := re.search(r"\b(?:valve|gasket),?\s*(\d+(?:/\d+)?)\s*(?:in|\")", lower):
        attributes["nominal_size"] = match.group(1)
    if match := re.search(r"\b(\d+x\d+x\d+)\b", lower):
        attributes["filter_size"] = match.group(1)
    if match := re.search(r"\b(?:size\s*)?(s|m|l|xl)\b", lower):
        if "glove" in lower:
            attributes["glove_size"] = match.group(1)
    return attributes


def _requested_category(text: str) -> str | None:
    lower = text.lower()
    for word, category in _CATEGORY_WORDS.items():
        if re.search(r"\b" + re.escape(word) + r"s?\b", lower):
            return category
    return None


def _package_count(text: str) -> int | None:
    if match := re.search(r"\b(?:case|box|pack)\s+of\s+(\d+)\b", text.lower()):
        return int(match.group(1))
    return None


def _compatibility(item: ExtractedItem, product: Product) -> tuple[list[str], list[str]]:
    requested = _attributes(" ".join([item.description, *item.specifications]))
    offered = _attributes(product.description)
    conflicts = [f"{key}: requested {value}, catalog {offered[key]}"
                 for key, value in requested.items() if key in offered and offered[key] != value]
    category = _requested_category(item.description)
    if category and category != product.category:
        conflicts.append(f"category: requested {category}, catalog {product.category}")
    review = []
    if item.normalized_unit and item.normalized_unit != product.unit:
        review.append(f"Unit/packaging differs: requested {item.normalized_unit}, catalog {product.unit}")
    if item.original_unit and item.normalized_unit is None:
        review.append(f"Requested unit needs conversion: {item.original_unit}")
    requested_pack = _package_count(" ".join([item.description, *item.specifications]))
    offered_pack = _package_count(product.description)
    if requested_pack and offered_pack and requested_pack != offered_pack:
        review.append(f"Pack count differs: requested {requested_pack}, catalog {offered_pack}")
    return conflicts, review


def _description_score(item: ExtractedItem, product: Product) -> tuple[float, list[str]]:
    requested = _tokens(item.description)
    offered = _tokens(product.description)
    overlap = len(requested & offered) / len(requested | offered) if requested and offered else 0
    requested_attrs = _attributes(item.description)
    offered_attrs = _attributes(product.description)
    shared = sum(1 for key, value in requested_attrs.items() if offered_attrs.get(key) == value)
    category = _requested_category(item.description)
    category_credit = 0.10 if category and category == product.category else 0
    unit_credit = 0.05 if item.normalized_unit and item.normalized_unit == product.unit else 0
    # At least one defining specification, or substantial word overlap, is required.
    if shared == 0 and overlap < 0.45:
        return 0, ["Insufficient shared description evidence"]
    score = min(0.89, 0.25 + 0.30 * overlap + 0.30 * min(shared, 2) + category_credit + unit_credit)
    return round(score, 3), [f"Description token overlap {overlap:.2f}",
                             f"Matching specifications {shared}",
                             f"Score = min(0.89, 0.25 + 0.30*overlap + 0.30*specifications + category credit {category_credit:.2f} + unit credit {unit_credit:.2f})"]


class ProductMatcher:
    def __init__(self, catalog: Catalog, review_threshold: float = 0.85,
                 fallback_minimum: float = 0.68, ambiguity_margin: float = 0.08):
        if not all(0 <= value <= 1 for value in (review_threshold, fallback_minimum, ambiguity_margin)):
            raise ValueError("Matching thresholds must be between 0 and 1")
        self.catalog = catalog
        self.review_threshold = review_threshold
        self.fallback_minimum = fallback_minimum
        self.ambiguity_margin = ambiguity_margin

    def _result(self, status: str, item: ExtractedItem, candidates: list[MatchCandidate],
                rationale: list[str], mandatory_reasons: list[str]) -> MatchResult:
        selected = candidates[0].product_id if status == "matched" else None
        confidence = candidates[0].confidence if candidates else 0.0
        mandatory = bool(item.needs_review or mandatory_reasons or status != "matched" or
                         (candidates and candidates[0].review_reasons))
        threshold = status == "matched" and confidence < self.review_threshold
        return MatchResult(
            status=status, selected_product_id=selected, confidence=confidence,
            candidates=candidates, rationale=rationale + mandatory_reasons,
            extraction_needs_review=item.needs_review, extraction_issues=list(item.issues),
            mandatory_review=mandatory, threshold_review=threshold,
            needs_review=mandatory or threshold,
        )

    def match(self, item: ExtractedItem, competitor: str | None = None) -> MatchResult:
        ref = item.supplier_reference
        if ref and ref.startswith("RL"):
            product = self.catalog.products.get(ref)
            if product is None:
                return self._result("unmatched", item, [], [f"Unknown product identifier {ref}"], [])
            return self._authoritative(item, [(product, None)], "exact_product_id", 1.0)
        if ref:
            if not competitor:
                return self._result("unmatched", item, [],
                                    [f"Supplier identity required to validate {ref}"], [])
            references = self.catalog.supplier_candidates(competitor, ref)
            if not references:
                return self._fallback(item, unresolved_reference=f"{competitor}/{ref}")
            unique = {}
            for reference in references:
                unique.setdefault(reference.ridgeline_part_number, reference)
            pairs = [(self.catalog.products[pid], reference) for pid, reference in unique.items()]
            return self._authoritative(item, pairs, "supplier_cross_reference", 0.94)
        return self._fallback(item)

    def _authoritative(self, item: ExtractedItem, pairs, source: str,
                       base_score: float) -> MatchResult:
        candidates = []
        conflicts_found = []
        for product, reference in pairs:
            conflicts, review = _compatibility(item, product)
            rationale = ["Exact product identifier" if source == "exact_product_id"
                         else f"Catalog supplier cross-reference to {product.part_number}"]
            if conflicts:
                conflicts_found.extend(f"{product.part_number}: {conflict}" for conflict in conflicts)
                continue
            if product.status == "discontinued":
                review.append(f"Discontinued product; replacement reference {product.replaced_by or 'none'} is not substituted")
            if reference and reference.notes:
                review.append(f"Qualified mapping: {reference.notes}")
            confidence = base_score - (0.10 if reference and reference.notes else 0)
            candidates.append(MatchCandidate(
                product_id=product.part_number, confidence=round(confidence, 3), source=source,
                rationale=rationale, review_reasons=review,
            ))
        candidates.sort(key=lambda c: (-c.confidence, c.product_id))
        if len(pairs) > 1:
            return self._result("ambiguous", item, candidates,
                                ["Conflicting authoritative supplier mappings"], conflicts_found)
        if not candidates:
            return self._result("unmatched", item, [],
                                ["Authoritative reference conflicts with requested specifications"], conflicts_found)
        if self.catalog.products[candidates[0].product_id].status == "discontinued":
            return self._result("unmatched", item, candidates,
                                ["Referenced product is discontinued; no automatic substitution"], [])
        return self._result("matched", item, candidates, candidates[0].rationale, [])

    def _fallback(self, item: ExtractedItem, unresolved_reference: str | None = None) -> MatchResult:
        candidates = []
        for product in self.catalog.products.values():
            if product.status != "active":
                continue
            conflicts, review = _compatibility(item, product)
            if conflicts:
                continue
            score, rationale = _description_score(item, product)
            if unresolved_reference:
                requested_attrs = _attributes(item.description)
                offered_attrs = _attributes(product.description)
                shared = sum(value == offered_attrs.get(key) for key, value in requested_attrs.items())
                requested_tokens = _tokens(item.description)
                offered_tokens = _tokens(product.description)
                overlap = (len(requested_tokens & offered_tokens) / len(requested_tokens | offered_tokens)
                           if requested_tokens and offered_tokens else 0)
                if shared < 2 and overlap < 0.65:
                    continue
            if score >= self.fallback_minimum:
                candidates.append(MatchCandidate(
                    product_id=product.part_number, confidence=score, source="description",
                    rationale=rationale, review_reasons=review,
                ))
        candidates.sort(key=lambda c: (-c.confidence, c.product_id))
        reason = ([f"No authoritative cross-reference for {unresolved_reference}; description requires human confirmation"]
                  if unresolved_reference else [])
        if not candidates:
            return self._result("unmatched", item, [],
                                ["No description candidate has sufficient compatible evidence"], reason)
        if len(candidates) > 1 and candidates[0].confidence - candidates[1].confidence < self.ambiguity_margin:
            return self._result("ambiguous", item, candidates[:5],
                                ["Top description candidates are too close"], reason)
        return self._result("matched", item, candidates[:5], candidates[0].rationale, reason)
