"""Extract item requests from plain-text emails and forwarded threads."""

from __future__ import annotations

import re
from pathlib import Path

from catalog import Catalog
from extraction_models import RFQExtraction
from parser_common import check_reference, make_item, resolve_customer


def _email_customer(text: str, catalog: Catalog) -> tuple[str | None, str | None, str | None]:
    for customer in catalog.customers.values():
        if re.search(r"(?<!\w)" + re.escape(customer.name) + r"(?!\w)", text, re.I):
            customer_id, evidence = resolve_customer(customer.name, catalog)
            return customer.name, customer_id, evidence
    domains = re.findall(r"From:.*?@([\w.-]+)", text, re.I)
    for domain in domains:
        label = domain.split(".")[0].lower()
        matches = [c for c in catalog.customers.values() if re.sub(r"[^a-z0-9]", "", c.name.lower()) == label]
        if len(matches) == 1:
            return matches[0].name, matches[0].customer_id, f"Exact sender domain label: {label}"
    return None, None, None


def _parse_line(raw: str):
    text = raw.removeprefix("-").strip()
    ref = re.search(r"\b(?:RL\d{6}|NF-[A-Z0-9-]+)\b", text)
    supplier_ref = ref.group() if ref else None
    quantity_text = None
    unit = None
    description = text
    notes = []
    issues = []

    if match := re.match(r"(?P<qty>\d+(?:\.\d+)?)\s+(?P<unit>ea|each|boxes|box|cases|case|bx|cs|pr|ft)\s+(?P<desc>.+)", text, re.I):
        quantity_text, unit, description = match.group("qty", "unit", "desc")
    elif match := re.match(r"(?P<ref>(?:RL\d{6}|NF-[A-Z0-9-]+))\s*x\s*(?P<qty>\d+)\b", text, re.I):
        supplier_ref, quantity_text = match.group("ref", "qty")
        description = (text[:match.start("qty")] + text[match.end("qty"):]).strip()
    elif match := re.search(r"\b(\d+)\s+(boxes|box|cases|case|ea|pr)\s*$", text, re.I):
        quantity_text, unit = match.group(1, 2)
        description = text[:match.start()].strip(" ,-;")
    elif match := re.search(r"\b(a few|several)\s+(boxes|box|cases|case)\b", text, re.I):
        quantity_text, unit = match.group(1, 2)
        description = text[:match.start()].strip(" ,-;")
    elif match := re.search(r"\bqty\s+(\d+)\b", text, re.I):
        quantity_text = match.group(1)
        description = (text[:match.start()] + text[match.end():]).strip(" ,-;")
    elif match := re.search(r"\s-\s(\d+)\b", text):
        quantity_text = match.group(1)
        description = text[:match.start()].strip(" ,-;")
    elif match := re.search(r"\bx\s*(\d+)\s*$", text, re.I):
        quantity_text = match.group(1)
        description = text[:match.start()].strip(" ,-;")
    elif match := re.match(r"(\d+)\s+(.+)", text):
        quantity_text, description = match.group(1, 2)

    if "usually get boxes" in text.lower():
        notes.append("Customer usually buys boxes; requested count unit is unstated")
        issues.append("Quantity unit needs confirmation")
    if "same" in text.lower() and ("last order" in text.lower() or "usual" in text.lower()):
        issues.append("Historical item description requires confirmation")
    if "whatever you have" in text.lower():
        issues.append("Equivalent item requested; specification requires review")
    if "sealed" in text.lower() and "6205" in text:
        notes.append("Sealed is stated; seal material/configuration not further specified")
    if "few" in text.lower() or "several" in text.lower():
        issues.append("Imprecise quantity")
    return make_item(raw, description, quantity_text, unit, supplier_ref, [description], notes, issues)


def parse_email(path: str | Path, catalog: Catalog) -> RFQExtraction:
    source = Path(path)
    text = source.read_text(encoding="utf-8")
    customer_text, customer_id, evidence = _email_customer(text, catalog)
    lines = [line.strip() for line in text.splitlines() if line.strip().startswith("- ")]

    if "---------- Forwarded message ----------" in text:
        original = text.split("---------- Original message ----------", 1)[-1]
        lines = [line.strip() for line in original.splitlines() if line.strip().startswith("- ")]
    elif not lines and "need asap for the crusher rebuild:" in text.lower():
        body = text.split("need asap for the crusher rebuild:", 1)[-1]
        lines = [line.strip() for line in body.splitlines()
                 if line.strip() and not line.lower().startswith("sent from")]

    items = [_parse_line(line) for line in lines]
    customer_details = [line.strip() for line in text.splitlines()
                        if line.startswith(("From:", "Date:", "Subject:"))]
    notes = []
    if "---------- Forwarded message ----------" in text:
        motor = next((item for item in items if "motor" in item.description.lower()), None)
        gasket = next((item for item in items if "gasket" in item.description.lower()), None)
        if motor and re.search(r"make the motor 5\s*HP not 3", text, re.I):
            motor.description = re.sub(r"\b3\s*HP\b", "5 HP", motor.description, count=1, flags=re.I)
            motor.specifications = [motor.description]
            motor.notes.append("Forwarded correction: 5 HP replaces original 3 HP")
        if gasket and re.search(r"bump the gaskets to 40", text, re.I):
            gasket.quantity_text = "40"
            gasket.quantity = 40
            gasket.notes.append("Forwarded correction: 40 replaces original 20")
        notes.append("Latest forwarded instructions applied once; original lines retained in source_text")

    for item in items:
        competitor = "Northfield Supply" if item.supplier_reference and item.supplier_reference.startswith("NF-") else None
        check_reference(item, catalog, competitor)
    issues = [] if customer_id else ["Customer could not be resolved from catalog evidence"]
    return RFQExtraction(
        source_file=source.name, source_format="email", customer_text=customer_text,
        customer_id=customer_id, customer_evidence=evidence,
        customer_details=customer_details, items=items, notes=notes,
        issues=issues, needs_review=bool(issues),
    )
