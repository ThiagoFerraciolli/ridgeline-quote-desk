"""Extract text-table RFQs from PDFs; scanned PDFs require review."""

from __future__ import annotations

import re
from pathlib import Path

from pypdf import PdfReader

from catalog import Catalog
from extraction_models import RFQExtraction
from parser_common import check_reference, make_item, resolve_customer


ROW = re.compile(r"^\s*(\d+)\s+(APX-[A-Z0-9-]+)\s{2,}(.+?)\s{2,}(\d+(?:\.\d+)?)\s+(EA|BX|PK|CS|RL|PR|FT)\s*$")


def parse_pdf(path: str | Path, catalog: Catalog) -> RFQExtraction:
    source = Path(path)
    reader = PdfReader(source)
    text = "\n".join(page.extract_text(extraction_mode="layout") or "" for page in reader.pages)
    if not text.strip():
        return RFQExtraction(
            source_file=source.name, source_format="pdf", issues=["No extractable PDF text; manual review required"],
            needs_review=True, stub=True,
        )
    customer_text = next((c.name for c in catalog.customers.values() if c.name.lower() in text.lower()), None)
    customer_id, evidence = resolve_customer(customer_text, catalog)
    supplier_match = re.search(r"current supplier\s*\(([^)]+)\)", text, re.I)
    competitor = supplier_match.group(1) if supplier_match else None
    customer_details = [line.strip() for line in text.splitlines()
                        if line.strip().startswith(("Ship to:", "kellis@", "2210 Industrial"))]
    items = []
    for line in text.splitlines():
        match = ROW.match(line)
        if not match:
            continue
        _, reference, description, quantity, unit = match.groups()
        item = make_item(line.strip(), description, quantity, unit, reference, [description])
        check_reference(item, catalog, competitor)
        items.append(item)
    issues = []
    if not customer_id:
        issues.append("Customer could not be resolved from catalog evidence")
    if not items:
        issues.append("No PDF item rows could be extracted")
    return RFQExtraction(
        source_file=source.name, source_format="pdf", customer_text=customer_text,
        customer_id=customer_id, customer_evidence=evidence,
        customer_details=customer_details, items=items,
        notes=[f"Supplier: {competitor}" if competitor else "Supplier not stated"],
        issues=issues, needs_review=bool(issues),
    )
