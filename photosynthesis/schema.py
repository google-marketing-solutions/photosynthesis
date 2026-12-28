# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     https://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
"""Input Google Sheet / CSV schema specification and friendly validator."""

import csv
import difflib
import io
import ipaddress
import os
import re
from typing import Any
from urllib.parse import urlparse

from photosynthesis.models import CatalogItem
from photosynthesis.models import ValidationIssue
from photosynthesis.models import ValidationReport
from photosynthesis.taxonomy import FALLBACK_L1_GPC_MAP
from photosynthesis.taxonomy import resolve_and_route_gpc

SCHEMA_SPEC: list[dict[str, Any]] = [
    {
        "name": "id",
        "requirement": "required",
        "aliases": [
            "id",
            "offer_id",
            "item_id",
            "product_id",
            "merchant_offer_id",
            "sku",
            "sku_id",
        ],
        "description": (
            "Merchant Center offer/item ID (1-128 chars). Unique SKU primary"
            " key used in filenames and cost manifest."
        ),
        "example": "11052464",
    },
    {
        "name": "image_link",
        "requirement": "required",
        "aliases": [
            "image_link",
            "main_image_url",
            "main_image_link",
            "image_url",
        ],
        "description": (
            "Public HTTP(S) URL of current main product image. Supports"
            " 'exclude' or 'exclude, <url>' to skip main upscaling while"
            " keeping the reference URL for Step 3 generation."
        ),
        "example": "https://cdn.example.com/products/11052464_hero.jpg",
    },
    {
        "name": "title",
        "requirement": "recommended",
        "aliases": ["title", "product_title", "name"],
        "description": (
            "Product title for display and manifest reporting (falls back to"
            " id if omitted)."
        ),
        "example": "Modern White Accent Stool",
    },
    {
        "name": "google_product_category",
        "requirement": "recommended",
        "aliases": [
            "google_product_category",
            "gpc",
            "gpc_id",
            "category",
            "product_type",
        ],
        "description": (
            "Numeric Google Product Category ID (e.g. 469) or breadcrumb path"
            " (e.g. Health & Beauty > Personal Care). Drives 6-vertical"
            " anti-hallucination prompt routing (falls back to general_retail)."
        ),
        "example": "4299",
    },
    {
        "name": "additional_image_link",
        "requirement": "optional",
        "aliases": [
            "additional_image_link",
            "additional_image_links",
            "additional_image_url",
            "additional_images",
        ],
        "description": (
            "Comma-, semicolon-, pipe-, or newline-separated existing"
            " additional image URLs. Supports 'exclude' or 'exclude, <urls>'."
        ),
        "example": "https://cdn.example.com/products/11052464_2.jpg",
    },
    {
        "name": "lifestyle_image_link",
        "requirement": "optional",
        "aliases": [
            "lifestyle_image_link",
            "lifestyle_image_url",
            "lifestyle_image",
        ],
        "description": (
            "Existing lifestyle image URL (non-empty skips generation), or"
            " 'exclude' to skip lifestyle generation."
        ),
        "example": "",
    },
]

_EXCLUDE_PATTERN = re.compile(r"(?i)(?:^|[,;|\s])exclude(?:$|[,;|\s])")
_EXCLUDE_STRIP_PATTERN = re.compile(r"(?i)(?:^|[,;|\s])exclude(?=$|[,;|\s])")
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")
_BLOCKED_HOSTNAMES = frozenset({
    "localhost",
    "localhost.localdomain",
    "metadata.google.internal",
    "metadata",
    "metadata.goog",
})
_NUMERIC_IPV4_PART_RE = re.compile(r"^(?:0x[0-9a-f]+|0[0-7]+|\d+)$", re.I)


def _is_non_public_ip(
    ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address,
) -> bool:
  """Returns True if an IP (or its IPv4-mapped address) is non-global."""
  mapped = getattr(ip_obj, "ipv4_mapped", None)
  target = mapped if mapped is not None else ip_obj
  return (not target.is_global) or target.is_multicast


def _looks_like_obfuscated_ipv4(host: str) -> bool:
  """Detects shorthand/octal/hex IPv4 literals such as 127.1 or 0x7f.0.0.1."""
  labels = host.split(".")
  if 1 <= len(labels) <= 4 and all(
      _NUMERIC_IPV4_PART_RE.match(p) for p in labels
  ):
    return True
  return False


def normalize_header(header: str) -> str:
  """Normalizes a column header to lower_snake_case."""
  text = str(header or "").strip().lower()
  text = re.sub(r"[\s\-]+", "_", text)
  return re.sub(r"_+", "_", text).strip("_")


def is_safe_public_url(url: str) -> tuple[bool, str]:
  """Validates that a URL uses http(s) and does not target private hosts.

  Args:
    url: Candidate image URL string.

  Returns:
    Tuple of (is_valid, reason_if_invalid).
  """
  cleaned = (url or "").strip()
  if not cleaned:
    return False, "URL is empty."
  if len(cleaned) > 4096:
    return False, "URL exceeds maximum length of 4096 characters."
  if _CONTROL_CHARS_RE.search(cleaned):
    return False, "URL contains illegal control characters."
  parsed = urlparse(cleaned)
  if parsed.scheme not in ("http", "https"):
    return (
        False,
        (
            f"Unsupported URL scheme '{parsed.scheme or 'none'}'; only"
            " http/https allowed."
        ),
    )
  if parsed.username or parsed.password:
    return False, "Embedded URL credentials are not allowed."
  host = (parsed.hostname or "").strip().lower().rstrip(".")
  if not host:
    return False, "URL is missing a hostname."
  if (
      host in _BLOCKED_HOSTNAMES
      or host.endswith(".internal")
      or host.endswith(".localhost")
      or host.endswith(".local")
  ):
    return False, f"Blocked internal/metadata hostname '{host}'."
  try:
    ip_obj = ipaddress.ip_address(host)
  except ValueError:
    if _looks_like_obfuscated_ipv4(host):
      return False, f"Blocked non-standard IP literal '{host}'."
    # Domain name (not raw IP literal); require at least one dot for public DNS.
    if "." not in host:
      return (
          False,
          f"Hostname '{host}' must be a fully qualified public domain.",
      )
    return True, ""

  if _is_non_public_ip(ip_obj):
    return False, f"Blocked non-public IP address '{host}'."
  return True, ""


def parse_url_list(raw_value: Any) -> list[str]:
  """Splits a multi-URL cell value into distinct trimmed tokens."""
  if raw_value is None:
    return []
  text = str(raw_value).strip()
  if not text:
    return []
  # Split on newlines, pipes, semicolons, or commas before http(s)://.
  tokens = re.split(r"[\r\n|;]+|,\s*(?=https?://)", text)
  seen: set[str] = set()
  result: list[str] = []
  for token in tokens:
    cleaned = token.strip().strip(",")
    if cleaned and cleaned not in seen:
      seen.add(cleaned)
      result.append(cleaned)
  return result


def parse_field_urls_and_exclude(raw_value: Any) -> tuple[list[str], bool]:
  """Parses a spreadsheet cell for URLs and optional 'exclude' directive."""
  if raw_value is None:
    return [], False
  text = str(raw_value).strip()
  if not text:
    return [], False
  if text.lower() == "exclude":
    return [], True
  if _EXCLUDE_PATTERN.search(text):
    remainder = _EXCLUDE_STRIP_PATTERN.sub(" ", text).strip(" ,;|\t\r\n")
    return parse_url_list(remainder), True
  return parse_url_list(text), False


def build_sample_csv() -> str:
  """Generates a ready-to-use sample CSV template demonstrating the schema."""
  buf = io.StringIO()
  writer = csv.writer(buf)
  writer.writerow([
      "id",
      "title",
      "google_product_category",
      "image_link",
      "additional_image_link",
      "lifestyle_image_link",
  ])
  writer.writerow([
      "SKU-1001",
      "Modern Oak Coffee Table",
      "1395",
      "https://example.com/images/sku-1001-main.jpg",
      "https://example.com/images/sku-1001-angle2.jpg",
      "",
  ])
  writer.writerow([
      "SKU-1002",
      "Vitamin C Serum 50ml (Exclude AI Main Upscale)",
      "Health & Beauty > Personal Care > Cosmetics",
      "exclude, https://example.com/images/sku-1002-main.jpg",
      "exclude",
      "exclude",
  ])
  return buf.getvalue()


def _strip_leading_blank_lines(text: str) -> str:
  """Drops leading blank or whitespace-only lines while keeping header text."""
  lines = text.splitlines(keepends=True)
  for idx, line in enumerate(lines):
    if line.strip():
      return "".join(lines[idx:])
  return ""


def _detect_delimiter(text: str, filename: str | None = None) -> str:
  """Selects ',' or tab delimiter from filename extension or header line."""
  if filename:
    base = os.path.basename(filename.replace("\\", "/")).strip()
    _, ext = os.path.splitext(base.lower())
    if ext == ".tsv":
      return "\t"
    if ext == ".csv":
      return ","
  header_line = text.splitlines()[0] if text else ""
  if "\t" in header_line and (
      "," not in header_line
      or header_line.count("\t") >= header_line.count(",")
  ):
    return "\t"
  return ","


def parse_csv_bytes(
    content: bytes, *, filename: str | None = None
) -> list[dict[str, Any]]:
  """Decodes UTF-8 CSV or TSV bytes into a list of row dicts.

  Args:
    content: Raw UTF-8 (optionally with BOM) encoded CSV or TSV bytes.
    filename: Optional source filename or path used to infer the delimiter
      (`.tsv` selects tab; `.csv` selects comma). When None or lacking a
      `.csv`/`.tsv` extension, the delimiter is inferred from the first
      non-empty header line.

  Returns:
    List of non-empty row dictionaries keyed by column header.

  Raises:
    ValueError: If `content` is not valid UTF-8.
  """
  try:
    text = content.decode("utf-8-sig")
  except UnicodeDecodeError as exc:
    raise ValueError(
        "CSV/TSV file must be UTF-8 encoded. Please re-export as UTF-8."
    ) from exc
  cleaned = _strip_leading_blank_lines(text)
  if not cleaned:
    return []
  delimiter = _detect_delimiter(cleaned, filename=filename)
  reader = csv.DictReader(io.StringIO(cleaned, newline=""), delimiter=delimiter)
  if not reader.fieldnames:
    return []
  rows: list[dict[str, Any]] = []
  for row in reader:
    # Skip completely blank trailing lines.
    if any(str(v or "").strip() for v in row.values()):
      rows.append(dict(row))
  return rows


def validate_and_normalize_rows(
    raw_rows: list[dict[str, Any]],
    gpc_map: dict[str, str] | None = None,
    prompt_config: dict[str, Any] | None = None,
) -> ValidationReport:
  """Validates raw input rows against SCHEMA_SPEC and builds CatalogItems.

  Args:
    raw_rows: List of dictionaries keyed by spreadsheet/CSV column headers.
    gpc_map: Optional Google Product Taxonomy ID-to-path lookup map.
    prompt_config: Optional global prompt/category configuration for routing.

  Returns:
    ValidationReport containing matched columns, structured errors/warnings,
    and normalized valid CatalogItems.
  """
  taxonomy_map = gpc_map if gpc_map is not None else FALLBACK_L1_GPC_MAP
  errors: list[ValidationIssue] = []
  warnings: list[ValidationIssue] = []

  if not raw_rows:
    errors.append(
        ValidationIssue(
            severity="error",
            code="EMPTY_INPUT",
            message="Input table has no data rows.",
            suggestion="Ensure the sheet/CSV has a header row and >=1 item.",
        )
    )
    return ValidationReport(
        valid=False,
        total_rows=0,
        valid_rows=0,
        skipped_rows=0,
        matched_columns={},
        extra_columns=[],
        errors=errors,
        warnings=warnings,
        items=[],
    )

  raw_headers = [k for k in raw_rows[0].keys() if k is not None]
  norm_to_orig: dict[str, str] = {}
  for header in raw_headers:
    norm = normalize_header(header)
    if norm and norm not in norm_to_orig:
      norm_to_orig[norm] = header

  matched_columns: dict[str, str] = {}
  used_orig_headers: set[str] = set()
  for spec in SCHEMA_SPEC:
    canonical = spec["name"]
    for alias in spec["aliases"]:
      if alias in norm_to_orig:
        orig = norm_to_orig[alias]
        matched_columns[canonical] = orig
        used_orig_headers.add(orig)
        break

  extra_columns = [h for h in raw_headers if h not in used_orig_headers]
  all_norm_headers = list(norm_to_orig.keys())

  # 1. Header-level checks.
  for spec in SCHEMA_SPEC:
    canonical = spec["name"]
    if canonical in matched_columns:
      continue
    close = difflib.get_close_matches(
        canonical, all_norm_headers, n=1, cutoff=0.6
    )
    hint = (
        f" Did you mean column '{norm_to_orig[close[0]]}'?"
        if close
        else f" Accepted aliases: {', '.join(spec['aliases'][:4])}."
    )
    if spec["requirement"] == "required":
      errors.append(
          ValidationIssue(
              severity="error",
              code="MISSING_REQUIRED_COLUMN",
              column=canonical,
              message=f"Required column '{canonical}' is missing.{hint}",
              suggestion=f"Add a '{canonical}' column to your Sheet or CSV.",
          )
      )
    elif spec["requirement"] == "recommended":
      warnings.append(
          ValidationIssue(
              severity="warning",
              code="MISSING_RECOMMENDED_COLUMN",
              column=canonical,
              message=(
                  f"Recommended column '{canonical}' is missing; safe defaults"
                  f" will be used.{hint}"
              ),
          )
      )

  if errors:
    return ValidationReport(
        valid=False,
        total_rows=len(raw_rows),
        valid_rows=0,
        skipped_rows=len(raw_rows),
        matched_columns=matched_columns,
        extra_columns=extra_columns,
        errors=errors,
        warnings=warnings,
        items=[],
    )

  # 2. Row-level checks.
  items: list[CatalogItem] = []
  seen_ids: dict[str, int] = {}
  skipped_rows = 0
  fallback_gpc_count = 0

  id_col = matched_columns["id"]
  img_col = matched_columns["image_link"]
  title_col = matched_columns.get("title")
  gpc_col = matched_columns.get("google_product_category")
  add_col = matched_columns.get("additional_image_link")
  life_col = matched_columns.get("lifestyle_image_link")

  for idx, row in enumerate(raw_rows, start=2):
    raw_id = str(row.get(id_col, "") or "").strip()
    if not raw_id:
      skipped_rows += 1
      errors.append(
          ValidationIssue(
              severity="error",
              code="MISSING_SKU_ID",
              row_number=idx,
              column="id",
              message=f"Row {idx}: missing required 'id' value.",
              suggestion="Populate a unique Merchant Center offer ID.",
          )
      )
      continue

    if len(raw_id) > 128 or _CONTROL_CHARS_RE.search(raw_id):
      skipped_rows += 1
      errors.append(
          ValidationIssue(
              severity="error",
              code="INVALID_SKU_ID",
              row_number=idx,
              column="id",
              sku_id=raw_id[:64],
              message=(
                  f"Row {idx}: invalid SKU ID (must be <=128 printable chars)."
              ),
          )
      )
      continue

    if raw_id in seen_ids:
      skipped_rows += 1
      warnings.append(
          ValidationIssue(
              severity="warning",
              code="DUPLICATE_SKU_ID",
              row_number=idx,
              column="id",
              sku_id=raw_id,
              message=(
                  f"Row {idx}: duplicate SKU id '{raw_id}' (first seen on row"
                  f" {seen_ids[raw_id]}); keeping first occurrence."
              ),
          )
      )
      continue
    seen_ids[raw_id] = idx

    main_urls, excl_main = parse_field_urls_and_exclude(row.get(img_col))
    main_url = main_urls[0] if main_urls else ""

    if not main_url and not excl_main:
      skipped_rows += 1
      errors.append(
          ValidationIssue(
              severity="error",
              code="MISSING_IMAGE_LINK",
              row_number=idx,
              column="image_link",
              sku_id=raw_id,
              message=(
                  f"Row {idx} (SKU {raw_id}): 'image_link' is empty and not"
                  " marked 'exclude'."
              ),
              suggestion="Provide a public http(s) URL or enter 'exclude'.",
          )
      )
      continue

    if main_url:
      ok_url, reason = is_safe_public_url(main_url)
      if not ok_url:
        skipped_rows += 1
        errors.append(
            ValidationIssue(
                severity="error",
                code="INVALID_IMAGE_URL",
                row_number=idx,
                column="image_link",
                sku_id=raw_id,
                message=(
                    f"Row {idx} (SKU {raw_id}): invalid image_link — {reason}"
                ),
                suggestion=(
                    "Use a publicly reachable https:// product image URL."
                ),
            )
        )
        continue
    elif excl_main:
      warnings.append(
          ValidationIssue(
              severity="warning",
              code="EXCLUDE_MAIN_NO_REF_URL",
              row_number=idx,
              column="image_link",
              sku_id=raw_id,
              message=(
                  f"Row {idx} (SKU {raw_id}): 'image_link' is 'exclude' without"
                  " a reference URL; Step 3 generation will also skip this SKU."
              ),
              suggestion=(
                  "Use 'exclude, https://...' if Step 3 should still generate"
                  " studio/lifestyle images."
              ),
          )
      )

    title = (
        str(row.get(title_col, "") or "").strip()[:500] if title_col else ""
    ) or raw_id

    gpc_raw = str(row.get(gpc_col, "") or "").strip() if gpc_col else ""
    gpc_resolved, prompt_profile = resolve_and_route_gpc(
        gpc_raw, "", taxonomy_map, prompt_config=prompt_config
    )
    if not gpc_raw:
      fallback_gpc_count += 1

    add_urls_raw, excl_add = (
        parse_field_urls_and_exclude(row.get(add_col))
        if add_col
        else ([], False)
    )
    valid_add_urls: list[str] = []
    for candidate in add_urls_raw:
      ok_u, reason = is_safe_public_url(candidate)
      if ok_u:
        valid_add_urls.append(candidate)
      else:
        warnings.append(
            ValidationIssue(
                severity="warning",
                code="INVALID_ADDITIONAL_URL",
                row_number=idx,
                column="additional_image_link",
                sku_id=raw_id,
                message=(
                    f"Row {idx} (SKU {raw_id}): skipped invalid"
                    f" additional_image_link URL — {reason}"
                ),
            )
        )

    life_urls_raw, excl_life = (
        parse_field_urls_and_exclude(row.get(life_col))
        if life_col
        else ([], False)
    )
    life_url = ""
    if life_urls_raw:
      ok_l, reason = is_safe_public_url(life_urls_raw[0])
      if ok_l:
        life_url = life_urls_raw[0]
      else:
        warnings.append(
            ValidationIssue(
                severity="warning",
                code="INVALID_LIFESTYLE_URL",
                row_number=idx,
                column="lifestyle_image_link",
                sku_id=raw_id,
                message=(
                    f"Row {idx} (SKU {raw_id}): ignored invalid"
                    f" lifestyle_image_link URL — {reason}"
                ),
            )
        )

    items.append(
        CatalogItem(
            id=raw_id,
            title=title,
            image_link=main_url,
            gpc_raw=gpc_raw,
            gpc_resolved=gpc_resolved,
            prompt_profile=prompt_profile,
            additional_image_urls=valid_add_urls,
            lifestyle_image_link=life_url,
            exclude_main=excl_main,
            exclude_additional=excl_add,
            exclude_lifestyle=excl_life,
        )
    )

  if fallback_gpc_count and gpc_col:
    warnings.append(
        ValidationIssue(
            severity="warning",
            code="EMPTY_GPC_FALLBACK",
            column="google_product_category",
            message=(
                f"{fallback_gpc_count} row(s) have empty"
                " google_product_category and defaulted to 'general_retail'."
            ),
        )
    )

  is_valid = len(items) > 0
  if not items and not errors:
    errors.append(
        ValidationIssue(
            severity="error",
            code="NO_VALID_ROWS",
            message="No valid product rows remained after validation.",
        )
    )

  return ValidationReport(
      valid=is_valid,
      total_rows=len(raw_rows),
      valid_rows=len(items),
      skipped_rows=skipped_rows,
      matched_columns=matched_columns,
      extra_columns=extra_columns,
      errors=errors,
      warnings=warnings,
      items=items,
  )
