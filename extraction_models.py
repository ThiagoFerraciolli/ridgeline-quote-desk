"""Shared, loss-conscious schema for RFQ extraction."""

from __future__ import annotations

from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from catalog import Unit


class ExtractedItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_text: str = Field(min_length=1)
    description: str = Field(min_length=1)
    supplier_reference: str | None = None
    quantity: Decimal | None = Field(default=None, gt=0, allow_inf_nan=False)
    quantity_text: str | None = None
    original_unit: str | None = None
    normalized_unit: Unit | None = None
    specifications: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
    issues: list[str] = Field(default_factory=list)
    needs_review: bool = False

    @model_validator(mode="after")
    def review_uncertain_quantity(self) -> ExtractedItem:
        if self.quantity is None and not self.needs_review:
            raise ValueError("An unresolved quantity requires needs_review")
        return self


class RFQExtraction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_file: str
    source_format: Literal["email", "pdf", "excel", "image"]
    customer_text: str | None = None
    customer_id: str | None = None
    customer_evidence: str | None = None
    customer_details: list[str] = Field(default_factory=list)
    items: list[ExtractedItem] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
    issues: list[str] = Field(default_factory=list)
    needs_review: bool = False
    stub: bool = False

    @model_validator(mode="after")
    def review_unresolved_customer_or_items(self) -> RFQExtraction:
        if self.customer_id is None or any(item.needs_review for item in self.items):
            self.needs_review = True
        if self.stub and not self.needs_review:
            raise ValueError("A stub must require review")
        return self
