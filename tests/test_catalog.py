import csv
import tempfile
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path

from pydantic import ValidationError

from catalog import Catalog, CatalogError, CrossReference, Customer, Product


CUSTOMER = {
    "customer_id": "C1001", "name": "Acme", "region": "West", "pricing_tier": "contract"
}
PRODUCT = {
    "part_number": "RL100001", "description": "Bearing", "category": "Bearings",
    "unit": "EA", "list_price": "1.25", "status": "active", "replaced_by": "",
    "primary_warehouse": "DAL",
}
REFERENCE = {
    "competitor": "Supplier", "competitor_part_number": "S-1",
    "ridgeline_part_number": "RL100001", "notes": "", "last_verified": "",
}


def write_csv(path, rows, headers):
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=headers)
        writer.writeheader()
        writer.writerows(rows)


class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.customers = [CUSTOMER.copy()]
        self.products = [PRODUCT.copy()]
        self.references = [REFERENCE.copy()]

    def load(self):
        write_csv(self.root / "customers.csv", self.customers, list(CUSTOMER))
        write_csv(self.root / "products.csv", self.products, list(PRODUCT))
        write_csv(self.root / "cross_reference.csv", self.references, list(REFERENCE))
        return Catalog.load(self.root)

    def test_valid_records_and_blank_optional_fields(self):
        catalog = self.load()
        self.assertEqual(catalog.customers["C1001"].name, "Acme")
        self.assertEqual(catalog.products["RL100001"].list_price, Decimal("1.25"))
        self.assertIsNone(catalog.products["RL100001"].replaced_by)
        self.assertIsNone(catalog.cross_references[0].notes)
        self.assertIsNone(catalog.cross_references[0].last_verified)
        self.assertEqual(len(catalog.supplier_candidates("Supplier", "S-1")), 1)

    def test_invalid_fields(self):
        for field, invalid in [
            ("part_number", "BAD"), ("unit", "PALLET"),
            ("list_price", "0"), ("list_price", "NaN"),
            ("status", "obsolete"), ("description", ""),
        ]:
            with self.subTest(field=field, invalid=invalid):
                with self.assertRaises(ValidationError):
                    Product.model_validate({**PRODUCT, field: invalid})
        with self.assertRaises(ValidationError):
            Customer.model_validate({**CUSTOMER, "customer_id": "BAD"})
        with self.assertRaises(ValidationError):
            CrossReference.model_validate({**REFERENCE, "last_verified": "2026-99-99"})
        self.assertEqual(
            CrossReference.model_validate({**REFERENCE, "last_verified": "2026-10-06"}).last_verified,
            date(2026, 10, 6),
        )

    def test_duplicate_customer_and_product_identifiers(self):
        self.customers.append(CUSTOMER.copy())
        with self.assertRaisesRegex(CatalogError, "Duplicate customer_id"):
            self.load()
        self.customers.pop()
        self.products.append(PRODUCT.copy())
        with self.assertRaisesRegex(CatalogError, "Duplicate part_number"):
            self.load()

    def test_broken_references(self):
        self.references[0]["ridgeline_part_number"] = "RL999999"
        with self.assertRaisesRegex(CatalogError, "Broken cross-reference target"):
            self.load()
        self.references[0]["ridgeline_part_number"] = "RL100001"
        self.products[0]["replaced_by"] = "RL999999"
        with self.assertRaisesRegex(CatalogError, "Broken replacement reference"):
            self.load()

    def test_conflicting_supplier_mapping_keeps_both_candidates(self):
        self.products.append({**PRODUCT, "part_number": "RL100002"})
        self.references.append({**REFERENCE, "ridgeline_part_number": "RL100002"})
        catalog = self.load()
        key = ("Supplier", "S-1")
        self.assertEqual(len(catalog.supplier_candidates(*key)), 2)
        self.assertIn(key, catalog.ambiguous_supplier_parts)

    def test_repeated_identical_mapping_is_not_conflicting(self):
        self.references.append(REFERENCE.copy())
        catalog = self.load()
        self.assertEqual(len(catalog.supplier_candidates("Supplier", "S-1")), 2)
        self.assertFalse(catalog.ambiguous_supplier_parts)

    def test_whitespace_only_optional_fields_are_blank(self):
        self.products[0]["replaced_by"] = "  "
        self.references[0].update(notes="  ", last_verified="  ")
        catalog = self.load()
        self.assertIsNone(catalog.products["RL100001"].replaced_by)
        self.assertIsNone(catalog.cross_references[0].notes)
        self.assertIsNone(catalog.cross_references[0].last_verified)

    def test_discontinued_product_and_notes_are_preserved(self):
        self.products[0].update(status="discontinued", replaced_by="RL100002")
        self.products.append({**PRODUCT, "part_number": "RL100002"})
        self.references[0]["notes"] = "check spec"
        catalog = self.load()
        old = catalog.products["RL100001"]
        self.assertEqual(old.status, "discontinued")
        self.assertEqual(old.replaced_by, "RL100002")
        self.assertEqual(catalog.supplier_candidates("Supplier", "S-1")[0].ridgeline_part_number, "RL100001")
        self.assertEqual(catalog.cross_references[0].notes, "check spec")

    def test_original_csvs_load_without_discarding_ambiguity(self):
        original = Path(__file__).resolve().parents[1]
        catalog = Catalog.load(original)
        self.assertEqual((len(catalog.customers), len(catalog.products), len(catalog.cross_references)), (10, 200, 52))
        self.assertEqual(len(catalog.ambiguous_supplier_parts[("Northfield Supply", "NF-610338")]), 2)
        self.assertEqual(catalog.products["RL150432"].replaced_by, "RL120374")


if __name__ == "__main__":
    unittest.main()
