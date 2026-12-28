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
"""Unit tests for lossy SKU filename disambiguation and collision prevention."""

import base64
import csv
import io
import json
import re
import types
import zipfile

from photosynthesis.exporter import collect_status_and_export
from photosynthesis.exporter import export_chunked_zips_to_gcs
from photosynthesis.exporter import poll_and_unpack_batch_step
from photosynthesis.exporter import validate_archive_subpath
from photosynthesis.exporter import write_manifest_csv
from photosynthesis.gcs_store import GcsRunStore
from photosynthesis.models import CatalogItem
from photosynthesis.models import MODEL_FLASH_IMAGE
from photosynthesis.models import MODEL_LANCZOS
from photosynthesis.models import safe_filename_id
from photosynthesis.models import short_sha
from photosynthesis.models import unique_filename_id
from photosynthesis.vertex_runner import build_and_submit_vertex_batch
from photosynthesis.vertex_runner import build_generation_task_specs
from photosynthesis.vertex_runner import build_upscale_task_specs
from photosynthesis.vertex_runner import run_generation_pilot
from photosynthesis.vertex_runner import run_lanczos_batch
from photosynthesis.vertex_runner import run_upscale_pilot
from PIL import Image
import pytest
from tests.test_vertex_runner import FakeBucket

_SKU_COLORS = types.MappingProxyType({
    "SKU_100": (220, 20, 20),
    "SKU/100": (20, 220, 20),
    "商品甲": (20, 20, 220),
    "商品乙": (220, 220, 20),
})

_SKU_LABELS = ("Alpha", "Beta", "Gamma", "Delta")


def _make_solid_image(
    color: tuple[int, int, int], width: int = 300, height: int = 300
) -> Image.Image:
  return Image.new("RGB", (width, height), color)


def _make_png_bytes(
    color: tuple[int, int, int], width: int = 400, height: int = 400
) -> bytes:
  buf = io.BytesIO()
  _make_solid_image(color, width=width, height=height).save(buf, format="PNG")
  return buf.getvalue()


def _center_rgb(jpeg_bytes: bytes) -> tuple[int, int, int]:
  with Image.open(io.BytesIO(jpeg_bytes)) as im:
    rgb_im = im.convert("RGB")
    pixel = rgb_im.getpixel((rgb_im.width // 2, rgb_im.height // 2))
    assert isinstance(pixel, tuple)
    return int(pixel[0]), int(pixel[1]), int(pixel[2])


def _assert_matches_color(
    actual: tuple[int, int, int], expected: tuple[int, int, int]
) -> None:
  for actual_channel, expected_channel in zip(actual, expected, strict=True):
    assert (
        abs(actual_channel - expected_channel) <= 25
    ), f"Expected RGB near {expected}, got {actual}"


def _assert_path_safe_id(filename_id: str) -> None:
  assert 1 <= len(filename_id) <= 110
  assert ".." not in filename_id
  assert "/" not in filename_id
  assert "\\" not in filename_id
  assert "\x00" not in filename_id
  assert re.fullmatch(
      r"^[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?$", filename_id
  )
  validate_archive_subpath(f"main_upscaled/{filename_id}_1500x1500.jpg")


def test_safe_filename_id_behavior_remains_unchanged():
  """Verifies safe_filename_id preserves its legacy sanitization contract."""
  assert safe_filename_id("../../etc/passwd") == "etc_passwd"
  assert safe_filename_id("  SKU/123..45 ") == "SKU_123_45"
  assert safe_filename_id("SKU/100") == "SKU_100"
  assert safe_filename_id("商品甲") == "item"


@pytest.mark.parametrize(
    "clean_sku",
    [
        "SKU-L1",
        "abc_123",
        "SKU_100",
        "item",
        "SKU.v2",
        "A" * 110,
        "12345",
    ],
)
def test_unique_filename_id_preserves_clean_ascii_skus_unchanged(
    clean_sku: str,
):
  """Verifies clean ASCII SKUs remain byte-for-byte unchanged."""
  result = unique_filename_id(clean_sku)
  assert result == clean_sku
  _assert_path_safe_id(result)


def test_unique_filename_id_disambiguates_punctuation_unicode_and_traversal():
  """Verifies lossy SKU variants stay distinct, deterministic, and path-safe."""
  groups = [
      [
          "SKU_100",
          "SKU/100",
          "SKU:100",
          "SKU 100",
          "SKU..100",
          " SKU_100 ",
          ".SKU_100",
          "SKU_100-",
      ],
      [
          "item",
          "商品甲",
          "商品乙",
          "商品A",
          "商品B",
          "新款A",
          "A",
          "",
          "---",
      ],
      [
          "../../etc/passwd",
          "etc_passwd",
          "..",
          ".",
          "a\\b",
          "a_b",
      ],
      [
          "A" * 110,
          "A" * 110 + "_1",
          "A" * 110 + "_2",
          "A" * 98 + "._" + "B" * 20,
      ],
  ]

  for group in groups:
    mapped = [unique_filename_id(sku) for sku in group]
    assert len(set(mapped)) == len(
        group
    ), f"Collision within group {group}: {mapped}"
    for sku, uid in zip(group, mapped, strict=True):
      assert unique_filename_id(sku) == uid
      _assert_path_safe_id(uid)

  # Clean IDs stay exact while colliding lossy variants carry deterministic
  # 20-hex SHA-256 suffixes.
  assert unique_filename_id("SKU_100") == "SKU_100"
  assert unique_filename_id("SKU/100") == f"SKU_100_{short_sha('SKU/100', 20)}"
  assert unique_filename_id("SKU:100") == f"SKU_100_{short_sha('SKU:100', 20)}"
  assert unique_filename_id("商品甲") == f"item_{short_sha('商品甲', 20)}"
  assert unique_filename_id("商品乙") == f"item_{short_sha('商品乙', 20)}"
  assert (
      unique_filename_id("../../etc/passwd")
      == f"etc_passwd_{short_sha('../../etc/passwd', 20)}"
  )

  # Clean IDs mimicking a hashed lossy output are hashed again so clean and
  # lossy namespaces remain strictly disjoint.
  lossy_uid = unique_filename_id("SKU/100")
  spoofed_clean_uid = unique_filename_id(lossy_uid)
  spoofed_upper_uid = unique_filename_id(lossy_uid.upper())
  assert spoofed_clean_uid != lossy_uid
  assert spoofed_upper_uid.lower() != lossy_uid.lower()
  _assert_path_safe_id(spoofed_clean_uid)
  _assert_path_safe_id(spoofed_upper_uid)

  # Truncation at a trailing delimiter strips the dangling delimiter cleanly.
  boundary_sku = "A" * 88 + "._" + "B" * 30
  assert (
      unique_filename_id(boundary_sku)
      == f"{'A' * 88}_{short_sha(boundary_sku, 20)}"
  )


def test_lanczos_export_and_manifest_preserve_colliding_skus(
    monkeypatch: pytest.MonkeyPatch,
):
  """Verifies Lanczos outputs, ZIPs, and CSV manifest keep colliding SKUs."""
  bucket = FakeBucket("stage-bkt")
  store = GcsRunStore(bucket=bucket, prefix="runs/r-collision-lanczos")

  url_to_color: dict[str, tuple[int, int, int]] = {}
  items: list[CatalogItem] = []
  for idx, (sku_id, color) in enumerate(_SKU_COLORS.items(), start=1):
    url = f"https://cdn.example.com/item-{idx}.jpg"
    url_to_color[url] = color
    items.append(
        CatalogItem(
            id=sku_id,
            title=f"Product {idx}",
            image_link=url,
            src_dims=[300, 300],
            needs_upscale=True,
        )
    )

  monkeypatch.setattr(
      "photosynthesis.vertex_runner.download_pil_rgb",
      lambda url, sess, check_dns=True: _make_solid_image(url_to_color[url]),
  )

  specs = build_upscale_task_specs(items, target_w=400, target_h=400)
  rel_paths = [spec["rel_subpath"] for spec in specs]
  assert len(set(rel_paths)) == len(items)
  assert specs[0]["rel_subpath"] == "main_upscaled/SKU_100_400x400.jpg"

  lanczos_res = run_lanczos_batch(
      specs,
      store,
      target_w=400,
      target_h=400,
      fit_mode="pad",
      check_dns=False,
  )
  assert lanczos_res["ok_count"] == 4
  assert lanczos_res["error_count"] == 0

  ok_records = store.read_jsonl("results/step4_upscale_results.jsonl")
  assert len(ok_records) == 4

  zip_summary = export_chunked_zips_to_gcs(ok_records, store, chunk_size=10)
  assert zip_summary["zipped_images"] == 4
  assert zip_summary["zip_parts"] == 1

  catalog_by_id = {item.id: item for item in items}
  manifest_info = write_manifest_csv(
      ok_records, catalog_by_id, zip_summary["rel_to_zip"], store
  )
  assert manifest_info["ok_count"] == 4

  zip_bytes = store.read_bytes(zip_summary["zip_files"][0]["rel_path"])
  with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
    assert len(zf.namelist()) == 4
    csv_text = store.read_bytes(manifest_info["rel_path"]).decode("utf-8")
    rows = list(csv.DictReader(io.StringIO(csv_text)))
    assert len(rows) == 4

    seen_archive_paths: set[str] = set()
    for row in rows:
      sku_id = row["id"]
      archive_path = row["archive_image_path"]
      seen_archive_paths.add(archive_path)
      assert row["zip_archive_file"] == zip_summary["zip_files"][0]["filename"]

      gcs_bytes = store.read_bytes(f"final_images/{archive_path}")
      zip_member_bytes = zf.read(archive_path)
      assert zip_member_bytes == gcs_bytes
      _assert_matches_color(_center_rgb(zip_member_bytes), _SKU_COLORS[sku_id])

    assert len(seen_archive_paths) == 4


def test_upscale_and_generation_pilots_keep_colliding_skus_distinct(
    monkeypatch: pytest.MonkeyPatch,
):
  """Verifies upscale and generation pilots never overwrite colliding SKUs."""
  bucket = FakeBucket("stage-bkt")
  store = GcsRunStore(bucket=bucket, prefix="runs/r-collision-pilots")

  url_to_color: dict[str, tuple[int, int, int]] = {}
  items: list[CatalogItem] = []
  for idx, ((sku_id, color), label) in enumerate(
      zip(_SKU_COLORS.items(), _SKU_LABELS, strict=True), start=1
  ):
    url = f"https://cdn.example.com/pilot-{idx}.jpg"
    url_to_color[url] = color
    items.append(
        CatalogItem(
            id=sku_id,
            title=f"Synthetic SKU {label}",
            image_link=url,
            src_dims=[300, 300],
            needs_upscale=True,
            needs_lifestyle=True,
            missing_add_count=1,
        )
    )

  monkeypatch.setattr(
      "photosynthesis.vertex_runner.download_pil_rgb",
      lambda url, sess, check_dns=True: _make_solid_image(url_to_color[url]),
  )
  monkeypatch.setattr(
      "photosynthesis.vertex_runner.time.sleep", lambda _sec: None
  )

  def _generate_content(model: str, contents, config=None):
    del model, config
    src_color = _center_rgb(contents[0].inline_data.data)
    png_bytes = _make_png_bytes(src_color)
    part = types.SimpleNamespace(
        inline_data=types.SimpleNamespace(data=png_bytes, mime_type="image/png")
    )
    return types.SimpleNamespace(
        candidates=[
            types.SimpleNamespace(
                content=types.SimpleNamespace(parts=[part]),
                finish_reason="STOP",
            )
        ],
        usage_metadata={
            "prompt_token_count": 1000,
            "candidates_tokens_details": [
                {"modality": "IMAGE", "token_count": 1120}
            ],
        },
    )

  fake_vertex = types.SimpleNamespace(
      models=types.SimpleNamespace(generate_content=_generate_content)
  )

  up_res = run_upscale_pilot(
      items,
      store,
      None,
      model_name=MODEL_LANCZOS,
      target_w=400,
      target_h=400,
      pilot_count=4,
      check_dns=False,
      pilot_write_throttle_sec=0.0,
  )
  assert up_res["ok_count"] == 4
  assert len({entry["src_artifact_path"] for entry in up_res["results"]}) == 4
  assert len({entry["out_artifact_path"] for entry in up_res["results"]}) == 4
  assert len({entry["gcs_path"] for entry in up_res["results"]}) == 4

  for entry in up_res["results"]:
    out_bytes = store.read_bytes(entry["out_artifact_path"])
    _assert_matches_color(_center_rgb(out_bytes), _SKU_COLORS[entry["id"]])

  gen_res = run_generation_pilot(
      items,
      store,
      fake_vertex,
      model_name=MODEL_FLASH_IMAGE,
      target_w=400,
      target_h=400,
      pilot_count=4,
      check_dns=False,
      pilot_write_throttle_sec=0.0,
  )
  assert gen_res["ok_assets"] == 8

  # Verify clean SKU kept its exact legacy filenames while every pilot and
  # finalized asset path is unique and holds its own SKU's image bytes.
  assert store.exists("final_images/main_upscaled/SKU_100_400x400.jpg")
  assert store.exists("final_images/lifestyle/SKU_100_lifestyle_400x400.jpg")
  assert store.exists(
      "final_images/additional/SKU_100_additional_1_400x400.jpg"
  )

  gen_records = store.read_jsonl("results/step5_generate_results.jsonl")
  assert len(gen_records) == 8
  assert len({rec["rel_subpath"] for rec in gen_records}) == 8
  for rec in gen_records:
    final_bytes = store.read_bytes(f"final_images/{rec['rel_subpath']}")
    _assert_matches_color(_center_rgb(final_bytes), _SKU_COLORS[rec["id"]])


def test_vertex_batch_submit_unpack_and_export_preserve_colliding_skus(
    monkeypatch: pytest.MonkeyPatch,
):
  """Verifies Gemini Batch submit, unpack, ZIP, and manifest avoid collisions."""
  bucket = FakeBucket("stage-bkt")
  store = GcsRunStore(bucket=bucket, prefix="runs/r-collision-batch")

  url_to_color: dict[str, tuple[int, int, int]] = {}
  items: list[CatalogItem] = []
  for idx, ((sku_id, color), label) in enumerate(
      zip(_SKU_COLORS.items(), _SKU_LABELS, strict=True), start=1
  ):
    url = f"https://cdn.example.com/batch-{idx}.jpg"
    url_to_color[url] = color
    items.append(
        CatalogItem(
            id=sku_id,
            title=f"Batch Product {label}",
            image_link=url,
            src_dims=[400, 400],
            needs_lifestyle=True,
            missing_add_count=2,
        )
    )

  monkeypatch.setattr(
      "photosynthesis.gcs_store.download_pil_rgb",
      lambda url, sess, check_dns=True: _make_solid_image(url_to_color[url]),
  )

  created_jobs: list[dict[str, object]] = []

  def _create_batch(model: str, src, config):
    del model
    job_name = "projects/test-proj/locations/global/batchPredictionJobs/42"
    created_jobs.append({"src": src, "config": config, "job_name": job_name})
    return types.SimpleNamespace(name=job_name, state="JOB_STATE_PENDING")

  def _get_batch(name: str):
    dest_uri = created_jobs[0]["config"]["dest"]["gcs_uri"]
    return types.SimpleNamespace(
        name=name,
        state="JOB_STATE_SUCCEEDED",
        completion_stats=types.SimpleNamespace(
            successful_count=12, failed_count=0, incomplete_count=0
        ),
        output_info=types.SimpleNamespace(gcs_output_directory=dest_uri),
        error=None,
    )

  fake_vertex = types.SimpleNamespace(
      batches=types.SimpleNamespace(create=_create_batch, get=_get_batch)
  )

  specs = build_generation_task_specs(
      items,
      target_w=400,
      target_h=400,
      generate_lifestyle=True,
      generate_additional=True,
  )
  assert len(specs) == 12
  assert len({spec["rel_subpath"] for spec in specs}) == 12

  submit_res = build_and_submit_vertex_batch(
      step_tag="step5_generate",
      model_name=MODEL_FLASH_IMAGE,
      task_specs=specs,
      vertex_client=fake_vertex,
      store=store,
      target_w=400,
      target_h=400,
      fit_mode="pad",
      check_dns=False,
  )
  assert submit_res["submitted_count"] == 12

  # Build predictions.jsonl from the staged input shard so each SKU receives
  # its own distinct solid color image.
  input_gcs_uri = submit_res["state"]["jobs"][0]["input_gcs_uri"]
  input_rel = input_gcs_uri.split(f"{store.prefix}/", 1)[1]
  input_lines = store.read_bytes(input_rel).decode("utf-8").splitlines()
  assert len(input_lines) == 12

  pred_lines: list[str] = []
  for raw_line in input_lines:
    req_obj = json.loads(raw_line)["request"]
    staged_uri = req_obj["contents"][0]["parts"][0]["fileData"]["fileUri"]
    staged_rel = staged_uri.split(f"{store.prefix}/", 1)[1]
    matched_color = _center_rgb(store.read_bytes(staged_rel))
    b64_img = base64.b64encode(_make_png_bytes(matched_color)).decode("ascii")
    pred_lines.append(
        json.dumps({
            "request": req_obj,
            "response": {
                "candidates": [{
                    "content": {
                        "parts": [{
                            "inlineData": {
                                "mimeType": "image/png",
                                "data": b64_img,
                            }
                        }]
                    }
                }],
                "usageMetadata": {
                    "promptTokenCount": 1000,
                    "candidatesTokensDetails": [
                        {"modality": "IMAGE", "token_count": 1120}
                    ],
                },
            },
        })
    )

  dest_gcs_uri = submit_res["state"]["jobs"][0]["dest_gcs_uri"]
  dest_rel = dest_gcs_uri.split(f"{store.prefix}/", 1)[1]
  store.save_bytes(
      f"{dest_rel}/predictions.jsonl",
      "\n".join(pred_lines).encode("utf-8"),
  )

  poll_res = poll_and_unpack_batch_step("step5_generate", store, fake_vertex)
  assert poll_res["code"] == "ready"
  assert poll_res["newly_unpacked"] == 12

  summary = collect_status_and_export(
      store, fake_vertex, items, build_zips=True, chunk_size=20
  )
  assert summary["counts"]["total_ok"] == 12
  assert summary["zips"]["zipped_images"] == 12

  zip_bytes = store.read_bytes(summary["zips"]["zip_files"][0]["rel_path"])
  csv_text = store.read_bytes(summary["manifest"]["rel_path"]).decode("utf-8")
  rows = list(csv.DictReader(io.StringIO(csv_text)))
  assert len(rows) == 12

  with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
    assert len(zf.namelist()) == 12
    archive_paths = {row["archive_image_path"] for row in rows}
    assert len(archive_paths) == 12
    for row in rows:
      member_bytes = zf.read(row["archive_image_path"])
      _assert_matches_color(_center_rgb(member_bytes), _SKU_COLORS[row["id"]])
