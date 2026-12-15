"""Validated, read-only access to the three reference CSV datasets."""

from __future__ import annotations

import csv
from collections import defaultdict
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator


CustomerId = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^C\d{4}$")]
PartNumber = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^RL\d{6}$")]
NonBlank = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Unit = Literal["EA", "BX", "PK", "CS", "RL", "PR", "FT"]
Status = Literal["active", "discontinued"]


class CatalogRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Customer(CatalogRecord):
    customer_id: CustomerId
    name: NonBlank
    region: NonBlank
    pricing_tier: NonBlank


class Product(CatalogRecord):
    part_number: PartNumber
    description: NonBlank
    category: NonBlank
    unit: Unit
    list_price: Decimal = Field(gt=0, allow_inf_nan=False)
    status: Status
    replaced_by: PartNumber | None
    primary_warehouse: NonBlank

    @field_validator("replaced_by", mode="before")
    @classmethod
    def blank_replacement_is_none(cls, value: object) -> object:
        return None if isinstance(value, str) and not value.strip() else value


class CrossReference(CatalogRecord):
    competitor: NonBlank
    competitor_part_number: NonBlank
    ridgeline_part_number: PartNumber
    notes: str | None
    last_verified: date | None

    @field_validator("notes", "last_verified", mode="before")
    @classmethod
    def blank_optional_is_none(cls, value: object) -> object:
        return None if isinstance(value, str) and not value.strip() else value


class CatalogError(ValueError):
    """A CSV record or relationship prevents reliable catalog loading."""


def _read_records(path: Path, model: type[CatalogRecord]) -> list[CatalogRecord]:
    expected = list(model.model_fields)
    try:
        with path.open(newline="", encoding="utf-8-sig") as stream:
            reader = csv.DictReader(stream)
            if reader.fieldnames != expected:
                raise CatalogError(f"{path}: expected headers {expected}, got {reader.fieldnames}")
            records = []
            for line, row in enumerate(reader, start=2):
                try:
                    records.append(model.model_validate(row))
                except ValueError as exc:
                    raise CatalogError(f"{path}:{line}: {exc}") from exc
            return records
    except OSError as exc:
        raise CatalogError(f"Cannot read {path}: {exc}") from exc


class Catalog:
    """Indexes validated records without making substitution decisions."""

    def __init__(
        self,
        customers: list[Customer],
        products: list[Product],
        cross_references: list[CrossReference],
    ) -> None:
        self.customers: dict[str, Customer] = {}
        for customer in customers:
            if customer.customer_id in self.customers:
                raise CatalogError(f"Duplicate customer_id: {customer.customer_id}")
            self.customers[customer.customer_id] = customer

        self.products: dict[str, Product] = {}
        for product in products:
            if product.part_number in self.products:
                raise CatalogError(f"Duplicate part_number: {product.part_number}")
            self.products[product.part_number] = product

        for product in products:
            if product.replaced_by is not None and product.replaced_by not in self.products:
                raise CatalogError(
                    f"Broken replacement reference: {product.part_number} -> {product.replaced_by}"
                )

        references: defaultdict[tuple[str, str], list[CrossReference]] = defaultdict(list)
        for reference in cross_references:
            if reference.ridgeline_part_number not in self.products:
                raise CatalogError(
                    "Broken cross-reference target: "
                    f"{reference.competitor}/{reference.competitor_part_number} -> "
                    f"{reference.ridgeline_part_number}"
                )
            references[(reference.competitor, reference.competitor_part_number)].append(reference)

        self.cross_references = tuple(cross_references)
        self.references_by_supplier_part = {
            key: tuple(candidates) for key, candidates in references.items()
        }
        self.ambiguous_supplier_parts = {
            key: candidates
            for key, candidates in self.references_by_supplier_part.items()
            if len({candidate.ridgeline_part_number for candidate in candidates}) > 1
        }

    @classmethod
    def load(cls, directory: str | Path) -> Catalog:
        root = Path(directory)
        return cls(
            customers=_read_records(root / "customers.csv", Customer),
            products=_read_records(root / "products.csv", Product),
            cross_references=_read_records(root / "cross_reference.csv", CrossReference),
        )

    def supplier_candidates(self, competitor: str, part_number: str) -> tuple[CrossReference, ...]:
        return self.references_by_supplier_part.get((competitor, part_number), ())
