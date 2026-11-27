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
"""Unit tests for models and input schema validation."""

from photosynthesis.models import CatalogItem
from photosynthesis.models import compute_net_additional_angles
from photosynthesis.models import compute_usage_cost
from photosynthesis.models import estimate_cost_per_image
from photosynthesis.models import MODEL_FLASH_IMAGE
from photosynthesis.models import MODEL_FLASH_LITE
from photosynthesis.models import MODEL_LANCZOS
from photosynthesis.models import parse_target_size
from photosynthesis.models import pick_vertex_image_size
from photosynthesis.models import safe_filename_id
from photosynthesis.models import sanitize_csv_cell
from photosynthesis.schema import build_sample_csv
from photosynthesis.schema import is_safe_public_url
from photosynthesis.schema import parse_csv_bytes
from photosynthesis.schema import parse_field_urls_and_exclude
from photosynthesis.schema import validate_and_normalize_rows
import pytest


def test_parse_target_size_valid_and_invalid():
  assert parse_target_size("1500x1500") == (1500, 1500)
  assert parse_target_size("1000X800") == (1000, 800)
  with pytest.raises(ValueError):
    parse_target_size("1500")
  with pytest.raises(ValueError):
    parse_target_size("32x32")
  with pytest.raises(ValueError):
    parse_target_size("9999x9999")


def test_pick_vertex_image_size_and_cost():
  assert pick_vertex_image_size(1500, 1500, MODEL_FLASH_LITE) == "1K"
  assert pick_vertex_image_size(1500, 1500, MODEL_FLASH_IMAGE) == "2K"
  assert pick_vertex_image_size(2500, 2500, MODEL_FLASH_IMAGE) == "4K"
  assert estimate_cost_per_image(MODEL_LANCZOS, 1500, 1500) == 0.0
  assert (
      pytest.approx(
          estimate_cost_per_image(MODEL_FLASH_LITE, 1500, 1500, is_batch=True),
          abs=0.001,
      )
      == 0.01695
  )
  assert (
      pytest.approx(
          estimate_cost_per_image(MODEL_FLASH_IMAGE, 1500, 1500, is_batch=True),
          abs=0.001,
      )
      == 0.0507
  )


def test_compute_usage_cost_handles_dict_and_missing():
  in_t, out_t, usd = compute_usage_cost(
      {
          "promptTokenCount": 1000,
          "candidatesTokensDetails": [
              {"modality": "IMAGE", "tokenCount": 1680},
              {"modality": "TEXT", "tokenCount": 100},
          ],
      },
      MODEL_FLASH_IMAGE,
      1500,
      1500,
      is_batch=True,
  )
  assert in_t == 1000
  assert out_t == 1680
  assert usd > 0.05

  assert compute_usage_cost(None, MODEL_LANCZOS, 1500, 1500) == (0, 0, 0.0)


def test_safe_filename_and_csv_sanitization():
  assert safe_filename_id("../../etc/passwd") == "etc_passwd"
  assert safe_filename_id("  SKU/123..45 ") == "SKU_123_45"
  assert sanitize_csv_cell("=CMD|' /C calc'!A0").startswith("'")
  assert sanitize_csv_cell("+123").startswith("'")
  assert sanitize_csv_cell("@SUM(A1:A2)").startswith("'")
  assert sanitize_csv_cell("Normal Product Title") == "Normal Product Title"


def test_is_safe_public_url_blocks_ssrf_targets():
  assert is_safe_public_url("https://cdn.example.com/item.jpg")[0] is True
  assert is_safe_public_url("http://assets.kogan.com/a.jpg?w=753")[0] is True
  for bad in (
      "",
      "file:///etc/passwd",
      "javascript:alert(1)",
      "http://169.254.169.254/latest/meta-data/",
      "http://metadata.google.internal/computeMetadata/v1/",
      "http://127.0.0.1:8080/admin",
      "http://10.0.0.5/internal.jpg",
      "http://192.168.1.1/cam.jpg",
      "http://localhost/secret.png",
      "http://internalhost/img.jpg",
  ):
    ok, _ = is_safe_public_url(bad)
    assert ok is False, f"Expected SSRF/invalid URL to be rejected: {bad}"


def test_parse_exclude_and_multi_urls():
  assert parse_field_urls_and_exclude("exclude") == ([], True)
  assert parse_field_urls_and_exclude("EXCLUDE, https://a.com/1.jpg") == (
      ["https://a.com/1.jpg"],
      True,
  )
  urls, excl = parse_field_urls_and_exclude(
      "https://a.com/1.jpg?a=1,2, https://a.com/2.jpg; https://a.com/3.jpg"
  )
  assert excl is False
  assert urls == [
      "https://a.com/1.jpg?a=1,2",
      "https://a.com/2.jpg",
      "https://a.com/3.jpg",
  ]


def test_compute_net_additional_angles():
  base = CatalogItem(id="1", title="Stool", image_link="https://a.com/1.jpg")
  assert compute_net_additional_angles(base, generating_lifestyle=True) == 2
  assert compute_net_additional_angles(base, generating_lifestyle=False) == 3

  excl_life = CatalogItem(
      id="2",
      title="Stool",
      image_link="https://a.com/1.jpg",
      exclude_lifestyle=True,
  )
  assert (
      compute_net_additional_angles(excl_life, generating_lifestyle=True) == 3
  )

  has_two = CatalogItem(
      id="3",
      title="Stool",
      image_link="https://a.com/1.jpg",
      additional_image_urls=["https://a.com/2.jpg", "https://a.com/3.jpg"],
  )
  assert compute_net_additional_angles(has_two, generating_lifestyle=True) == 0


def test_validate_sample_csv_passes():
  raw = parse_csv_bytes(build_sample_csv().encode("utf-8"))
  report = validate_and_normalize_rows(raw)
  assert report.valid is True
  assert report.valid_rows == 2
  assert report.skipped_rows == 0
  assert report.items[0].id == "SKU-1001"
  assert report.items[1].exclude_main is True
  assert (
      report.items[1].image_link
      == "https://example.com/images/sku-1002-main.jpg"
  )
  assert report.items[1].prompt_profile == "packaged_cpg_beauty"


def test_validate_missing_required_headers_gives_fuzzy_hint():
  rows = [{"offer_id": "1", "image_lnk": "https://cdn.example.com/1.jpg"}]
  report = validate_and_normalize_rows(rows)
  assert report.valid is False
  assert any(e.code == "MISSING_REQUIRED_COLUMN" for e in report.errors)
  err = next(e for e in report.errors if e.code == "MISSING_REQUIRED_COLUMN")
  assert "image_lnk" in err.message


def test_validate_row_level_diagnostics():
  rows = [
      {
          "id": "SKU-1",
          "image_link": "https://cdn.example.com/1.jpg",
          "google_product_category": "436",
      },
      {
          "id": "SKU-1",  # duplicate
          "image_link": "https://cdn.example.com/1b.jpg",
          "google_product_category": "436",
      },
      {
          "id": "SKU-2",
          "image_link": "http://169.254.169.254/latest/meta-data/",
          "google_product_category": "436",
      },
      {
          "id": "SKU-3",
          "image_link": "exclude",
          "google_product_category": "",
      },
      {
          "id": "",
          "image_link": "https://cdn.example.com/4.jpg",
          "google_product_category": "436",
      },
  ]
  report = validate_and_normalize_rows(rows)
  assert report.valid is True
  assert report.valid_rows == 2  # SKU-1 and SKU-3
  assert report.skipped_rows == 3
  codes_err = {e.code for e in report.errors}
  codes_warn = {w.code for w in report.warnings}
  assert "INVALID_IMAGE_URL" in codes_err
  assert "MISSING_SKU_ID" in codes_err
  assert "DUPLICATE_SKU_ID" in codes_warn
  assert "EXCLUDE_MAIN_NO_REF_URL" in codes_warn
  assert "EMPTY_GPC_FALLBACK" in codes_warn
