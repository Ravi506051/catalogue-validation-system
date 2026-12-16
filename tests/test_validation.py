"""Focused unit tests for the assessment's core validation rules."""

import unittest

from main import build_report, normalize_sku, parse_price


class CatalogueValidationTests(unittest.TestCase):
    def test_sku_normalization_and_duplicate_detection(self) -> None:
        self.assertEqual(normalize_sku("  p001 "), "P001")
        report = build_report(
            [{"SKU": "P001", "description": "A4 ruled exercise book 72 pages"}],
            [
                {"SKU": " p001 ", "description": "A4 ruled exercise book 72 pages", "price": "12.50"},
                {"SKU": "P001", "description": "A4 ruled exercise book 72 pages", "price": "12.5"},
            ],
            ["P001_front.jpg"],
        )
        summary = report["summary"]
        self.assertEqual(summary["unique_supplier_records"], 1)
        self.assertEqual(summary["duplicate_supplier_records"], 1)
        self.assertEqual(summary["valid_supplier_records"], 1)
        supplier_records = [row for row in report["records"] if row["record_type"] == "SUPPLIER"]
        self.assertEqual(supplier_records[0]["normalized_sku"], "P001")
        self.assertEqual(supplier_records[1]["validation_status"], "DUPLICATE")

    def test_invalid_and_review_prices(self) -> None:
        cases = [
            ("-1.00", "NEGATIVE_PRICE"),
            ("", "MISSING_PRICE"),
            ("abc", "NON_NUMERIC_PRICE"),
            ("NaN", "NON_FINITE_PRICE"),
            ("0", "ZERO_PRICE_REVIEW"),
        ]
        for raw_price, expected_reason in cases:
            with self.subTest(price=raw_price):
                _, reason = parse_price(raw_price)
                self.assertEqual(reason, expected_reason)

        report = build_report(
            [{"SKU": "P003", "description": "HB pencil"}],
            [{"SKU": "P003", "description": "HB pencil", "price": "-1.00"}],
            ["P003.jpg"],
        )
        supplier = next(row for row in report["records"] if row["record_type"] == "SUPPLIER")
        self.assertEqual(supplier["validation_status"], "INVALID_PRICE")
        self.assertTrue(supplier["manual_review_required"])
        self.assertFalse(supplier["accepted_for_import"])

    def test_known_unknown_ambiguous_skus_and_image_matching(self) -> None:
        report = build_report(
            [
                {"SKU": "P001", "description": "A4 ruled exercise book 72 pages"},
                {"SKU": "P004", "description": "A4 plain exercise book 72 pages"},
            ],
            [
                {"SKU": "P001", "description": "A4 ruled exercise book 72 pages", "price": "12.50"},
                {"SKU": "P999", "description": "Pencil sharpener", "price": "8.50"},
                {"SKU": "", "description": "A4 exercise book 72 pages", "price": "10.00"},
            ],
            ["P001_front.jpg", "p002.png", "P999.jpg"],
        )
        supplier = [row for row in report["records"] if row["record_type"] == "SUPPLIER"]
        self.assertEqual(supplier[0]["validation_status"], "VALID")
        self.assertEqual(supplier[0]["matched_image"], "P001_front.jpg")
        self.assertEqual(supplier[1]["validation_status"], "UNKNOWN_SKU")
        self.assertEqual(supplier[2]["validation_status"], "AMBIGUOUS_SKU")
        self.assertEqual(supplier[2]["candidate_skus"], ["P001", "P004"])

        images = [row for row in report["records"] if row["record_type"] == "IMAGE"]
        self.assertEqual(images[0]["validation_status"], "MATCHED_IMAGE")
        self.assertEqual(images[1]["validation_status"], "UNKNOWN_IMAGE")
        self.assertEqual(images[2]["validation_status"], "UNKNOWN_IMAGE")


if __name__ == "__main__":
    unittest.main()
