"""Validate supplier catalogue rows and match image filenames to SKUs.

The tool is deliberately conservative: it reports uncertain data for review and
never rewrites supplier prices or assigns a missing SKU automatically.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path, PurePosixPath
from typing import Iterable, Sequence


SUPPORTED_IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png"}
SKU_PATTERN = re.compile(r"^[A-Z0-9]+(?:[-_][A-Z0-9]+)*$")
PRICE_ERROR_STATUSES = {"MISSING_PRICE", "NON_NUMERIC_PRICE", "NON_FINITE_PRICE", "NEGATIVE_PRICE"}


@dataclass(frozen=True)
class CatalogueItem:
    sku: str
    description: str


@dataclass
class SupplierResult:
    row_number: int
    original_sku: str
    normalized_sku: str
    description: str
    supplier_price: str
    price_value: str
    catalogue_match: str
    matched_image: str
    validation_status: str
    exception_reasons: list[str] = field(default_factory=list)
    manual_review_required: bool = False
    duplicate_of: int | None = None
    candidate_skus: list[str] = field(default_factory=list)
    accepted_for_import: bool = False


def normalize_sku(value: str | None) -> str:
    """Trim a SKU and normalize letter case; blank values become an empty string."""
    return (value or "").strip().upper()


def normalize_description(value: str | None) -> str:
    """Normalize whitespace and case without changing the wording."""
    return " ".join((value or "").split()).casefold()


def parse_price(value: str | None) -> tuple[Decimal | None, str | None]:
    """Return a finite Decimal and an optional validation reason."""
    raw = (value or "").strip()
    if not raw:
        return None, "MISSING_PRICE"
    try:
        price = Decimal(raw)
    except (InvalidOperation, ValueError):
        return None, "NON_NUMERIC_PRICE"
    if not price.is_finite():
        return None, "NON_FINITE_PRICE"
    if price < 0:
        return price, "NEGATIVE_PRICE"
    if price == 0:
        return price, "ZERO_PRICE_REVIEW"
    return price, None


def _description_candidates(
    description: str,
    catalogue: dict[str, CatalogueItem],
) -> list[str]:
    """Suggest SKUs whose descriptions contain every supplied word.

    These are suggestions only. A missing SKU is never assigned from text.
    """
    words = set(re.findall(r"[a-z0-9]+", normalize_description(description)))
    if not words:
        return []
    candidates: list[str] = []
    for sku, item in catalogue.items():
        catalogue_words = set(re.findall(r"[a-z0-9]+", normalize_description(item.description)))
        if words.issubset(catalogue_words):
            candidates.append(sku)
    return sorted(candidates)


def _duplicate_signature(row: dict[str, str | None]) -> tuple[str, str, str]:
    """Build a normalized signature for duplicate detection."""
    sku = normalize_sku(row.get("SKU"))
    description = normalize_description(row.get("description"))
    raw_price = (row.get("price") or "").strip()
    price, reason = parse_price(raw_price)
    # Numerically equal prices (4.2 and 4.20) are identical. Invalid price text
    # is retained verbatim after trimming so distinct errors are not collapsed.
    normalized_price = str(price.normalize()) if price is not None and reason != "NON_FINITE_PRICE" else raw_price
    return sku, description, normalized_price


def _primary_status(reasons: Sequence[str], sku: str, candidates: Sequence[str]) -> str:
    """Select one display status while the report retains every reason."""
    if "NEGATIVE_PRICE" in reasons or "MISSING_PRICE" in reasons or "NON_NUMERIC_PRICE" in reasons or "NON_FINITE_PRICE" in reasons:
        return "INVALID_PRICE"
    if "MALFORMED_SKU" in reasons:
        return "MALFORMED_SKU"
    if "AMBIGUOUS_SKU" in reasons:
        return "AMBIGUOUS_SKU"
    if "MISSING_SKU" in reasons:
        return "MISSING_SKU"
    if "UNKNOWN_SKU" in reasons:
        return "UNKNOWN_SKU"
    if "ZERO_PRICE_REVIEW" in reasons:
        return "ZERO_PRICE_REVIEW"
    if "DESCRIPTION_MISMATCH" in reasons:
        return "DESCRIPTION_MISMATCH"
    if "CONFLICTING_SUPPLIER_RECORDS" in reasons:
        return "CONFLICTING_RECORDS"
    return "VALID"


def _safe_image_name(filename: str) -> str:
    """Get a basename from either POSIX or Windows-style input paths."""
    return PurePosixPath(filename.strip().replace("\\", "/")).name


def extract_image_sku(filename: str, known_skus: Iterable[str]) -> tuple[str, str | None]:
    """Extract a SKU from an image filename, preferring known SKU prefixes.

    Supports ``SKU.jpg`` and suffixes such as ``SKU_front.jpg``. Known SKUs
    containing separators are checked before applying the generic fallback.
    """
    basename = _safe_image_name(filename)
    path = PurePosixPath(basename)
    extension = path.suffix.casefold()
    stem = path.stem
    normalized_stem = normalize_sku(stem)
    if extension not in SUPPORTED_IMAGE_EXTENSIONS:
        return normalized_stem, "UNSUPPORTED_IMAGE_EXTENSION"

    for sku in sorted((normalize_sku(value) for value in known_skus), key=len, reverse=True):
        if normalized_stem == sku or normalized_stem.startswith((sku + "_", sku + "-")):
            return sku, None

    candidate = re.split(r"[_-]", normalized_stem, maxsplit=1)[0]
    if not candidate or not SKU_PATTERN.fullmatch(candidate):
        return candidate, "MALFORMED_IMAGE_SKU"
    return candidate, None


def validate_catalogue(rows: Sequence[dict[str, str | None]]) -> dict[str, CatalogueItem]:
    """Normalize and validate the catalogue, rejecting ambiguous catalogue keys."""
    catalogue: dict[str, CatalogueItem] = {}
    for row_number, row in enumerate(rows, start=2):
        original_sku = row.get("SKU")
        sku = normalize_sku(original_sku)
        description = (row.get("description") or "").strip()
        if not sku:
            raise ValueError(f"Catalogue row {row_number} has a blank SKU.")
        if not SKU_PATTERN.fullmatch(sku):
            raise ValueError(f"Catalogue row {row_number} has malformed SKU {original_sku!r}.")
        if sku in catalogue:
            raise ValueError(f"Catalogue contains duplicate normalized SKU {sku!r}.")
        if not description:
            raise ValueError(f"Catalogue row {row_number} has a blank description.")
        catalogue[sku] = CatalogueItem(sku=sku, description=description)
    return catalogue


def validate_suppliers(
    rows: Sequence[dict[str, str | None]],
    catalogue: dict[str, CatalogueItem],
    images_by_sku: dict[str, list[str]],
) -> list[SupplierResult]:
    """Validate supplier rows, deduplicate exact normalized records, and flag conflicts."""
    results: list[SupplierResult] = []
    first_by_signature: dict[tuple[str, str, str], int] = {}

    for row_number, row in enumerate(rows, start=2):
        original_sku = row.get("SKU") or ""
        sku = normalize_sku(original_sku)
        description = (row.get("description") or "").strip()
        raw_price = (row.get("price") or "").strip()
        price, price_reason = parse_price(raw_price)
        reasons: list[str] = []
        candidates: list[str] = []

        if not sku:
            candidates = _description_candidates(description, catalogue)
            if len(candidates) > 1:
                reasons.append("AMBIGUOUS_SKU")
                reasons.append("Blank SKU description suggests multiple catalogue items; no SKU was assigned.")
            else:
                reasons.append("MISSING_SKU")
                if candidates:
                    reasons.append("Blank SKU has a description candidate, but the SKU was not assigned automatically.")
                else:
                    reasons.append("SKU is blank and no safe catalogue candidate was found.")
        elif not SKU_PATTERN.fullmatch(sku):
            reasons.extend(["MALFORMED_SKU", "SKU does not match the allowed alphanumeric SKU format."])
        elif sku not in catalogue:
            reasons.extend(["UNKNOWN_SKU", f"Normalized SKU {sku} is not present in the catalogue."])

        if price_reason:
            reasons.append(price_reason)
            if price_reason == "ZERO_PRICE_REVIEW":
                reasons.append("Zero price requires manual review and is not accepted for import.")
            else:
                reasons.append(f"Price is invalid: {price_reason.casefold().replace('_', ' ')}.")

        catalogue_match = ""
        if sku in catalogue:
            catalogue_match = sku
            if normalize_description(description) != normalize_description(catalogue[sku].description):
                reasons.extend([
                    "DESCRIPTION_MISMATCH",
                    f"Supplier description differs from catalogue description {catalogue[sku].description!r}.",
                ])

        status = _primary_status(reasons, sku, candidates)
        manual_review = status != "VALID"
        if status == "VALID":
            reasons = []

        result = SupplierResult(
            row_number=row_number,
            original_sku=original_sku,
            normalized_sku=sku,
            description=description,
            supplier_price=raw_price,
            price_value=str(price) if price is not None else "",
            catalogue_match=catalogue_match,
            matched_image="; ".join(images_by_sku.get(sku, [])),
            validation_status=status,
            exception_reasons=reasons,
            manual_review_required=manual_review,
            candidate_skus=candidates,
        )

        signature = _duplicate_signature(row)
        if signature in first_by_signature:
            result.duplicate_of = first_by_signature[signature]
            result.validation_status = "DUPLICATE"
            result.exception_reasons.insert(
                0,
                f"Identical normalized supplier record duplicates row {result.duplicate_of}; excluded from unique processing.",
            )
            result.accepted_for_import = False
        else:
            first_by_signature[signature] = row_number
            result.accepted_for_import = status == "VALID"
        results.append(result)

    unique_by_sku: dict[str, list[SupplierResult]] = defaultdict(list)
    for result in results:
        if result.duplicate_of is None and result.normalized_sku in catalogue:
            unique_by_sku[result.normalized_sku].append(result)

    for sku, sku_results in unique_by_sku.items():
        distinct_values = {
            (normalize_description(item.description), _duplicate_signature({
                "SKU": item.normalized_sku,
                "description": item.description,
                "price": item.supplier_price,
            })[2])
            for item in sku_results
        }
        if len(distinct_values) > 1:
            row_list = ", ".join(str(item.row_number) for item in sku_results)
            for item in sku_results:
                item.exception_reasons.append(
                    f"CONFLICTING_SUPPLIER_RECORDS: distinct rows for SKU {sku} conflict (rows {row_list})."
                )
                item.manual_review_required = True
                item.accepted_for_import = False
                if item.validation_status == "VALID":
                    item.validation_status = "CONFLICTING_RECORDS"

    return results


def build_report(
    catalogue_rows: Sequence[dict[str, str | None]],
    supplier_rows: Sequence[dict[str, str | None]],
    image_filenames: Sequence[str],
) -> dict[str, object]:
    """Build a report containing supplier, image, and catalogue-gap records."""
    catalogue = validate_catalogue(catalogue_rows)
    image_rows: list[dict[str, object]] = []
    images_by_sku: dict[str, list[str]] = defaultdict(list)

    for filename in image_filenames:
        basename = _safe_image_name(filename)
        sku, extraction_error = extract_image_sku(filename, catalogue.keys())
        reasons: list[str] = []
        if extraction_error:
            reasons.append(extraction_error)
        if not sku:
            status = "INVALID_IMAGE_FILENAME"
            reasons.append("Could not safely extract a SKU from the image filename.")
        elif sku in catalogue and not extraction_error:
            status = "MATCHED_IMAGE"
            images_by_sku[sku].append(basename)
        elif sku not in catalogue and not extraction_error:
            status = "UNKNOWN_IMAGE"
            reasons.append(f"Image filename contains unknown catalogue SKU {sku}.")
        else:
            status = "INVALID_IMAGE_FILENAME"
        image_rows.append({
            "record_type": "IMAGE",
            "row_id": f"IMAGE-{len(image_rows) + 1:03d}",
            "original_sku": sku,
            "normalized_sku": sku,
            "description": "",
            "supplier_price": "",
            "catalogue_match": sku if sku in catalogue else "",
            "matched_image": basename if status == "MATCHED_IMAGE" else "",
            "image_filename": basename,
            "validation_status": status,
            "exception_reason": reasons,
            "manual_review_required": status != "MATCHED_IMAGE",
            "duplicate_of": "",
            "candidate_skus": [],
            "accepted_for_import": False,
        })

    supplier_results = validate_suppliers(supplier_rows, catalogue, images_by_sku)
    supplier_records = [
        {
            "record_type": "SUPPLIER",
            "row_id": f"SUPPLIER-{item.row_number - 1:03d}",
            "original_sku": item.original_sku,
            "normalized_sku": item.normalized_sku,
            "description": item.description,
            "supplier_price": item.supplier_price,
            "catalogue_match": item.catalogue_match,
            "matched_image": item.matched_image,
            "image_filename": "",
            "validation_status": item.validation_status,
            "exception_reason": item.exception_reasons,
            "manual_review_required": item.manual_review_required,
            "duplicate_of": f"SUPPLIER-{item.duplicate_of - 1:03d}" if item.duplicate_of else "",
            "candidate_skus": item.candidate_skus,
            "accepted_for_import": item.accepted_for_import,
        }
        for item in supplier_results
    ]

    observed_skus = {
        item.normalized_sku
        for item in supplier_results
        if item.duplicate_of is None and item.normalized_sku in catalogue
    }
    observed_skus.update(sku for sku in images_by_sku if sku in catalogue)
    catalogue_only = [
        sku for sku in sorted(catalogue) if sku not in observed_skus
    ]
    catalogue_gap_records = [
        {
            "record_type": "CATALOGUE_GAP",
            "row_id": f"CATALOGUE-{sku}",
            "original_sku": sku,
            "normalized_sku": sku,
            "description": catalogue[sku].description,
            "supplier_price": "",
            "catalogue_match": sku,
            "matched_image": "",
            "image_filename": "",
            "validation_status": "CATALOGUE_ONLY",
            "exception_reason": ["Catalogue item has no confirmed supplier record or matching image."],
            "manual_review_required": False,
            "duplicate_of": "",
            "candidate_skus": [],
            "accepted_for_import": False,
        }
        for sku in catalogue_only
    ]

    unique_results = [item for item in supplier_results if item.duplicate_of is None]
    accepted = [item for item in unique_results if item.accepted_for_import]
    summary = {
        "catalogue_records": len(catalogue),
        "total_supplier_records": len(supplier_results),
        "unique_supplier_records": len(unique_results),
        "valid_supplier_records": len(accepted),
        "duplicate_supplier_records": sum(item.duplicate_of is not None for item in supplier_results),
        "unique_supplier_records_requiring_review": sum(item.manual_review_required for item in unique_results),
        "image_files": len(image_rows),
        "matched_images": sum(row["validation_status"] == "MATCHED_IMAGE" for row in image_rows),
        "unknown_images": sum(row["validation_status"] == "UNKNOWN_IMAGE" for row in image_rows),
        "catalogue_only_skus": catalogue_only,
        "accepted_supplier_skus": [item.normalized_sku for item in accepted],
    }
    return {
        "schema_version": "1.0",
        "summary": summary,
        "records": supplier_records + image_rows + catalogue_gap_records,
    }


def read_csv(path: Path, required_columns: set[str]) -> list[dict[str, str | None]]:
    """Load a CSV file and verify that it contains the required columns."""
    with path.open("r", encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file)
        headers = set(reader.fieldnames or [])
        missing = required_columns - headers
        if missing:
            raise ValueError(f"{path} is missing required column(s): {', '.join(sorted(missing))}.")
        return list(reader)


def read_image_filenames(path: Path) -> list[str]:
    """Load one image filename per line, ignoring blank lines and comments."""
    return [
        line.strip()
        for line in path.read_text(encoding="utf-8-sig").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]


def write_reports(report: dict[str, object], output_dir: Path) -> tuple[Path, Path]:
    """Write deterministic JSON and CSV reports."""
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "validation_report.json"
    csv_path = output_dir / "validation_report.csv"
    json_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    columns = [
        "record_type", "row_id", "original_sku", "normalized_sku", "description",
        "supplier_price", "catalogue_match", "matched_image", "image_filename",
        "validation_status", "exception_reason", "manual_review_required", "duplicate_of",
        "candidate_skus", "accepted_for_import",
    ]
    records = report["records"]
    with csv_path.open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        for record in records:  # type: ignore[union-attr]
            row = dict(record)
            row["exception_reason"] = " | ".join(row.get("exception_reason", []))
            row["candidate_skus"] = "; ".join(row.get("candidate_skus", []))
            writer.writerow(row)
    return csv_path, json_path


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    project_dir = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description="Validate supplier catalogue data and match image filenames.")
    parser.add_argument("--catalogue", type=Path, default=project_dir / "data" / "catalogue.csv")
    parser.add_argument("--supplier", type=Path, default=project_dir / "data" / "supplier.csv")
    parser.add_argument("--images", type=Path, default=project_dir / "data" / "image_filenames.txt")
    parser.add_argument("--output-dir", type=Path, default=project_dir / "output")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    try:
        catalogue_rows = read_csv(args.catalogue, {"SKU", "description"})
        supplier_rows = read_csv(args.supplier, {"SKU", "description", "price"})
        image_filenames = read_image_filenames(args.images)
        report = build_report(catalogue_rows, supplier_rows, image_filenames)
        csv_path, json_path = write_reports(report, args.output_dir)
    except (OSError, csv.Error, ValueError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 2

    summary = report["summary"]
    print("Catalogue validation complete.")
    for key, value in summary.items():  # type: ignore[union-attr]
        print(f"  {key}: {value}")
    print(f"  CSV report: {csv_path}")
    print(f"  JSON report: {json_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
