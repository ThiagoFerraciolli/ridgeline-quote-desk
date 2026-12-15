"""Route RFQ files to format-specific parsers."""

from __future__ import annotations

from pathlib import Path

from catalog import Catalog
from email_parser import parse_email
from excel_parser import parse_excel
from image_parser import parse_handwritten_image
from pdf_parser import parse_pdf


def parse_rfq(path: str | Path, catalog: Catalog):
    source = Path(path)
    suffix = source.suffix.lower()
    if suffix == ".txt":
        return parse_email(source, catalog)
    if suffix == ".pdf":
        return parse_pdf(source, catalog)
    if suffix == ".xlsx":
        return parse_excel(source, catalog)
    if suffix == ".png":
        return parse_handwritten_image(source)
    raise ValueError(f"Unsupported RFQ format: {suffix or '(none)'}")
