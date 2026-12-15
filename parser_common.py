"""Shared evidence checks; no product matching or substitution."""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

from catalog import Catalog
from extraction_models import ExtractedItem


UNIT_ALIASES = {
    "ea": "EA", "each": "EA", "bx": "BX", "box": "BX", "boxes": "BX",
    "pk": "PK", "pack": "PK", "cs": "CS", "case": "CS", "cases": "CS",
    "pr": "PR", "pair": "PR", "ft": "FT", "feet": "FT", "rl": "RL",
}


def normalize_unit(raw: str | None) -> str | None:
    return UNIT_ALIASES.get(raw.strip().lower()) if raw else None


def quantity_value(raw: object) -> Decimal | None:
    if raw is None or str(raw).strip() == "":
        return None
    try:
        value = Decimal(str(raw).strip())
    except InvalidOperation:
        return None
    return value if value.is_finite() and value > 0 else None


def resolve_customer(text: str | None, catalog: Catalog) -> tuple[str | None, str | None]:
    if not text:
        return None, None
    normalized = re.sub(r"[^a-z0-9]", "", text.lower())
    matches = [c for c in catalog.customers.values() if re.sub(r"[^a-z0-9]", "", c.name.lower()) == normalized]
    if len(matches) == 1:
        return matches[0].customer_id, f"Exact customer name: {matches[0].name}"
    return None, None


def check_reference(item: ExtractedItem, catalog: Catalog, competitor: str | None = None) -> None:
    ref = item.supplier_reference
    if not ref:
        return
    if ref.startswith("RL"):
        if ref not in catalog.products:
            item.issues.append(f"Unresolved Ridgeline reference: {ref}")
    elif competitor:
        candidates = catalog.supplier_candidates(competitor, ref)
        if not candidates:
            item.issues.append(f"Unresolved supplier reference: {competitor}/{ref}")
        elif (competitor, ref) in catalog.ambiguous_supplier_parts:
            item.issues.append(f"Conflicting supplier reference: {competitor}/{ref}")
        for candidate in candidates:
            if candidate.notes:
                item.notes.append(f"Catalog cross-reference note: {candidate.notes}")
                item.issues.append(f"Qualified supplier reference requires review: {competitor}/{ref}")
        if any(catalog.products[c.ridgeline_part_number].status == "discontinued" for c in candidates):
            item.issues.append(f"Supplier reference targets a discontinued product: {competitor}/{ref}")
    else:
        item.issues.append(f"Supplier unknown for reference: {ref}")
    if item.issues:
        item.needs_review = True


def make_item(
    source_text: str, description: str, quantity_text: str | None,
    original_unit: str | None, supplier_reference: str | None = None,
    specifications: list[str] | None = None, notes: list[str] | None = None,
    issues: list[str] | None = None,
) -> ExtractedItem:
    quantity = quantity_value(quantity_text)
    problems = list(issues or [])
    if quantity is None:
        problems.append("Missing or imprecise quantity")
    normalized = normalize_unit(original_unit)
    if original_unit and normalized is None:
        problems.append(f"Unrecognized unit: {original_unit}")
    if original_unit is None:
        problems.append("Unit not stated")
    return ExtractedItem(
        source_text=source_text, description=description, supplier_reference=supplier_reference,
        quantity=quantity, quantity_text=quantity_text, original_unit=original_unit,
        normalized_unit=normalized, specifications=specifications or [], notes=notes or [],
        issues=problems, needs_review=bool(problems),
    )
