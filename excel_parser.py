"""Extract item rows from the supplied tabular Excel RFQ format."""

from __future__ import annotations

import re
from pathlib import Path

from openpyxl import load_workbook

from catalog import Catalog
from extraction_models import RFQExtraction
from parser_common import check_reference, make_item, resolve_customer


def parse_excel(path: str | Path, catalog: Catalog) -> RFQExtraction:
    source = Path(path)
    workbook = load_workbook(source, read_only=True, data_only=True)
    try:
        sheet = workbook.active
        title = str(sheet["A1"].value or "")
        customer_text = title.split(" - Request", 1)[0].strip() or None
        customer_id, evidence = resolve_customer(customer_text, catalog)
        customer_details = [title, str(sheet["A2"].value or "")]
        headers = [sheet.cell(4, col).value for col in range(1, 6)]
        if headers != ["Item #", "Desc.", "Qty", "UOM", "Notes"]:
            raise ValueError(f"Unexpected Excel RFQ headers: {headers}")
        items = []
        document_notes = []
        for row in sheet.iter_rows(min_row=5, max_col=5, values_only=True):
            reference, description, quantity, unit, note = row
            if not any(value is not None and value != "" for value in row):
                continue
            if description and quantity is None and reference is None:
                document_notes.append(str(description))
                continue
            if not description:
                raise ValueError("Excel item row has no description")
            original_description = str(description)
            description = original_description
            notes = [str(note)] if note else []
            issues = []
            if "same as above" in description.lower():
                override = re.search(r"\b(\d+(?:/\d+)?)\s*(in|\")", description, re.I)
                referenced_line = re.search(r"same spec as line\s+(\d+)", str(note or ""), re.I)
                previous = items[-1].description if items else None
                previous_size = re.search(r"\b(\d+(?:/\d+)?)\s*(in|\")", previous or "", re.I)
                if (override and previous_size and
                        (not referenced_line or int(referenced_line.group(1)) == len(items))):
                    description = (previous[:previous_size.start()] + override.group(1) + previous_size.group(2)
                                   + previous[previous_size.end():])
                    notes.append(f"Relative source description: {original_description}")
                    issues.append("Relative specification resolved from previous line; human confirmation required")
                else:
                    issues.append("Relative description cannot be resolved safely")
            if note and "check" in str(note).lower():
                issues.append("Specification qualification in customer note requires confirmation")
            source_text = " | ".join("" if value is None else str(value) for value in row)
            item = make_item(
                source_text, description, str(quantity) if quantity is not None else None,
                str(unit) if unit is not None else None,
                str(reference) if reference else None, [description], notes, issues,
            )
            check_reference(item, catalog, "Northfield Supply" if reference else None)
            items.append(item)
        issues = [] if customer_id else ["Customer could not be resolved from catalog evidence"]
        return RFQExtraction(
            source_file=source.name, source_format="excel", customer_text=customer_text,
            customer_id=customer_id, customer_evidence=evidence,
            customer_details=customer_details, items=items,
            notes=document_notes, issues=issues, needs_review=bool(issues),
        )
    finally:
        workbook.close()
