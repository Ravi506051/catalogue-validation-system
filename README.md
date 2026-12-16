# Python Catalogue Validation and Matching System

A small, reproducible Python tool for cleaning supplier catalogue rows, validating prices, finding duplicates and conflicts, and matching image filenames to known SKUs. It produces CSV and JSON audit reports and keeps uncertain records out of the accepted set.

## Candidate

- **Name:** Ravi Kumar Rao
- **Degree:** B.Tech in Information Technology
- **University:** Guru Ghasidas Vishwavidyalaya (Central University)
- **Assessment:** Softkom Solutions

## Problem

Supplier files can contain inconsistent SKU casing, repeated rows, invalid prices, catalogue mismatches, and images that cannot be confidently tied to an existing product. The system validates those inputs against a small catalogue and reports what can be accepted versus what needs a human decision.

## Features

- Normalizes SKU whitespace and case; flags blank and malformed values.
- Detects identical supplier rows after SKU, description, and numeric-price normalization. Duplicate rows remain visible in the report but are excluded from unique processing.
- Flags conflicting rows for the same SKU for manual review.
- Parses prices with `Decimal`; rejects missing, non-numeric, non-finite, and negative prices. A zero price is retained as a manual-review case.
- Matches only known normalized SKUs and exact normalized descriptions. A description can suggest candidates for a missing SKU, but never assigns one automatically.
- Extracts SKUs from JPG, JPEG, and PNG filenames, including lowercase names and suffixes such as `_front`.
- Reports supplier, image, and catalogue-gap records separately. An unknown image or SKU does not become a valid catalogue match.
- Writes a UTF-8-with-BOM CSV for spreadsheet compatibility and a structured JSON report.
- Uses only the Python standard library; no API key, GPU, network service, or database is required.

## Project structure

```text
catalogue-validation-system/
├── main.py
├── data/
│   ├── catalogue.csv
│   ├── supplier.csv
│   └── image_filenames.txt
├── output/
│   ├── validation_report.csv
│   └── validation_report.json
├── tests/
│   └── test_validation.py
├── README.md
├── SUBMISSION_NOTES.md
└── .gitignore
```

## Validation logic

1. **Catalogue:** SKU keys are trimmed, uppercased, and checked for a conservative alphanumeric format. Blank, malformed, or duplicate normalized catalogue keys stop the run because they make matching unsafe.
2. **Supplier rows:** prices are parsed as `Decimal`. Each row is checked for SKU validity, catalogue membership, exact normalized description equality, and price validity. Multiple reasons are retained in the report.
3. **Duplicates and conflicts:** exact normalized records are marked `DUPLICATE` and point to the first row. Distinct records that reuse one known SKU are marked for review; the system does not choose which price or description is correct.
4. **Missing SKU suggestions:** description words may identify one or more possible catalogue rows. These candidates are shown for review, never written into the SKU field. In the sample, the blank row could be P001 or P004, so it is `AMBIGUOUS_SKU`.
5. **Images:** a filename is matched by its SKU prefix against known catalogue SKUs. Supported suffixes include `_front`; extension matching is case-insensitive. An image containing an unknown SKU is `UNKNOWN_IMAGE`, even if a supplier row uses that same unknown SKU.
6. **Import eligibility:** only unique supplier rows with a known catalogue SKU, matching description, and positive valid price are marked `accepted_for_import: true`.

### Statuses

| Status | Meaning |
|---|---|
| `VALID` | Unique supplier row has a known SKU, matching description, and positive price. |
| `DUPLICATE` | Same normalized supplier record already appeared; retained for audit, excluded from unique processing. |
| `INVALID_PRICE` | Price is missing, non-numeric, non-finite, or negative. |
| `ZERO_PRICE_REVIEW` | Zero price needs a human decision. |
| `UNKNOWN_SKU` | Supplier SKU is not in the catalogue. |
| `MALFORMED_SKU` / `MISSING_SKU` | SKU is present but malformed, or blank with no multiple candidates. |
| `AMBIGUOUS_SKU` | Blank SKU has multiple description candidates; no assignment is made. |
| `DESCRIPTION_MISMATCH` | Known SKU has a different supplier description. |
| `CONFLICTING_RECORDS` | Multiple distinct supplier records reuse a known SKU. |
| `MATCHED_IMAGE` / `UNKNOWN_IMAGE` | Image filename points to a known / unknown catalogue SKU. |
| `CATALOGUE_ONLY` | Catalogue item has no confirmed supplier record or image. |

An exception list may include more detail than the single display status. For example, an unknown SKU with a bad price retains both reasons.

## Sample input and output

The bundled sample has four catalogue SKUs, six supplier rows, and four image filenames. Run the program to regenerate both reports from those files.

```text
catalogue_records: 4
total_supplier_records: 6
unique_supplier_records: 5
valid_supplier_records: 2
duplicate_supplier_records: 1
unique_supplier_records_requiring_review: 3
image_files: 4
matched_images: 3
unknown_images: 1
catalogue_only_skus: ['P004']
accepted_supplier_skus: ['P001', 'P002']
```

Expected supplier outcomes:

| Supplier row | Result | Reason |
|---|---|---|
| ` p001 ` | `VALID` | Normalized to P001; catalogue description and image match. |
| First P002 | `VALID` | Known SKU, matching description and image. |
| Repeated P002 | `DUPLICATE` | Identical normalized row; points to the first P002 row. |
| P003 | `INVALID_PRICE` | Negative price; SKU and image still match. |
| P999 | `UNKNOWN_SKU` | SKU is not in the catalogue. |
| Blank SKU | `AMBIGUOUS_SKU` | Description suggests both P001 and P004; no SKU is assigned. |

`P999.jpg` is reported as `UNKNOWN_IMAGE`. P004 is listed as `CATALOGUE_ONLY`; no supplier record or image confirms it.

## Install and run

Requires Python 3.10 or newer. There are no third-party packages to install.

From this directory:

```powershell
py main.py
```

The command writes `output/validation_report.csv` and `output/validation_report.json`. Optional paths can be supplied when processing other files:

```powershell
py main.py --catalogue .\data\catalogue.csv --supplier .\data\supplier.csv --images .\data\image_filenames.txt --output-dir .\output
```

CSV files must contain the named headers. The image manifest accepts one filename per line; blank lines and lines beginning with `#` are ignored. Input and output paths may be absolute or relative.

## Tests

Run the three focused unit tests with:

```powershell
py -m unittest discover -s tests -v
```

The tests cover normalized duplicate detection, price validation, and known/unknown/ambiguous SKU plus image matching.

## OCR extension

For scanned stationery lists, OpenCV can deskew, denoise, and increase contrast before Tesseract OCR or PaddleOCR extracts text. Regular expressions can identify likely SKU tokens; table or layout parsing can associate quantities with those tokens. Keep OCR confidence scores and route low-confidence or conflicting rows to a person. OCR output must still be validated against the catalogue before import; OCR should never create or update catalogue products by itself.

## Django and PostgreSQL integration

Keep this validator as a staging step. Load proposed rows into a staging table, then use Django ORM code inside `transaction.atomic()` to import only approved records. Enforce a unique constraint on normalized SKUs and make the import idempotent so retries do not create duplicate products. Use `get_or_create()` only where creation is explicitly allowed; do not use an update path that overwrites an existing catalogue price. Require manual approval for price changes and invalid or ambiguous rows, record decisions in an audit log, and roll back the transaction if an import fails.

## Limitations and next steps

- Description matching is exact after whitespace and case normalization; it intentionally does not infer equivalence from fuzzy similarity.
- Candidate descriptions for a blank SKU use exact word containment and are suggestions only.
- The demo reads image filenames, not image pixels or EXIF metadata.
- The sample conflict rules are implemented, but a production importer, approval UI, OCR pipeline, and database connection are intentionally out of scope.
- Larger deployments could add configurable SKU formats, source-file provenance, an explicit review queue, and additional tests for malformed CSV inputs.


