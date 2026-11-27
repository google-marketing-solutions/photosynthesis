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
"""Unit tests for Batch output unpacking, chunked ZIPs, and CSV manifest."""

import base64
import csv
import io
import json
from types import SimpleNamespace
import zipfile

from photosynthesis.exporter import collect_status_and_export
from photosynthesis.exporter import export_chunked_zips_to_gcs
from photosynthesis.exporter import extract_req_sig_and_image
from photosynthesis.exporter import poll_and_unpack_batch_step
from photosynthesis.exporter import validate_archive_subpath
from photosynthesis.exporter import write_manifest_csv
from photosynthesis.gcs_store import GcsRunStore
from photosynthesis.models import CatalogItem
from photosynthesis.models import MODEL_FLASH_IMAGE
from photosynthesis.models import short_sha
from PIL import Image
import pytest
from tests.test_vertex_runner import FakeBucket


def _make_b64_png(width: int = 800, height: int = 600) -> str:
  buf = io.BytesIO()
  Image.new("RGB", (width, height), (220, 120, 40)).save(buf, format="PNG")
  return base64.b64encode(buf.getvalue()).decode("ascii")


def test_validate_archive_subpath_blocks_zip_slip():
  assert (
      validate_archive_subpath("main_upscaled/SKU1_1500x1500.jpg")
      == "main_upscaled/SKU1_1500x1500.jpg"
  )
  for bad in (
      "../evil.jpg",
      "/etc/passwd",
      "main_upscaled/../../evil.jpg",
      "other_dir/SKU1.jpg",
      "main_upscaled/SKU1.exe",
  ):
    with pytest.raises(ValueError):
      validate_archive_subpath(bad)


def test_extract_req_sig_and_image_variants():
  uri = "gs://bkt/src/a.jpg"
  prompt = "Upscale faithfully"
  b64_img = _make_b64_png()
  line = {
      "request": {
          "contents": [{
              "parts": [
                  {"fileData": {"fileUri": uri, "mimeType": "image/jpeg"}},
                  {"text": prompt},
              ]
          }]
      },
      "response": {
          "candidates": [{
              "content": {
                  "parts": [
                      {"inlineData": {"mimeType": "image/png", "data": b64_img}}
                  ]
              }
          }],
          "usageMetadata": {"promptTokenCount": 1000},
      },
  }
  sig, data, usage, err = extract_req_sig_and_image(line)
  assert sig == short_sha(f"{uri}||{prompt}", 24)
  assert data == b64_img
  assert usage == {"promptTokenCount": 1000}
  assert err == ""

  err_line = {"request": line["request"], "status": "INTERNAL_ERROR"}
  _, data2, _, err2 = extract_req_sig_and_image(err_line)
  assert data2 is None
  assert "INTERNAL_ERROR" in err2


def test_poll_unpack_zip_chunking_and_csv_sanitization():
  bucket = FakeBucket("stage-bkt")
  store = GcsRunStore(bucket=bucket, prefix="runs/r1")

  uri1 = "gs://stage-bkt/runs/r1/src_images/a.jpg"
  prompt1 = "Prompt 1"
  sig1 = short_sha(f"{uri1}||{prompt1}", 24)
  uri2 = "gs://stage-bkt/runs/r1/src_images/b.jpg"
  prompt2 = "Prompt 2"
  sig2 = short_sha(f"{uri2}||{prompt2}", 24)

  store.write_json(
      "jobs/step5_generate_t1/request_manifest.json",
      {
          sig1: [{
              "task_key": "SKU1::lifestyle",
              "id": "=CMD('calc')",
              "title": "+Malicious Title",
              "step": "step5_lifestyle",
              "slot_index": 1,
              "rel_subpath": "lifestyle/SKU1_lifestyle_1500x1500.jpg",
          }],
          sig2: [{
              "task_key": "SKU1::additional_1",
              "id": "=CMD('calc')",
              "title": "+Malicious Title",
              "step": "step5_additional",
              "slot_index": 1,
              "rel_subpath": "additional/SKU1_additional_1_1500x1500.jpg",
          }],
      },
  )

  b64_img = _make_b64_png(900, 600)
  out_rel = "jobs/step5_generate_t1/output_shard_001/predictions.jsonl"
  pred_lines = [
      json.dumps({
          "request": {
              "contents": [{
                  "parts": [
                      {"fileData": {"fileUri": uri1}},
                      {"text": prompt1},
                  ]
              }]
          },
          "response": {
              "candidates": [
                  {"content": {"parts": [{"inlineData": {"data": b64_img}}]}}
              ],
              "usageMetadata": {
                  "promptTokenCount": 1100,
                  "candidatesTokensDetails": [
                      {"modality": "IMAGE", "tokenCount": 1680}
                  ],
              },
          },
      }),
      json.dumps({
          "request": {
              "contents": [{
                  "parts": [
                      {"fileData": {"fileUri": uri2}},
                      {"text": prompt2},
                  ]
              }]
          },
          "response": {
              "candidates": [
                  {"content": {"parts": [{"inlineData": {"data": b64_img}}]}}
              ],
              "usageMetadata": {
                  "promptTokenCount": 1100,
                  "candidatesTokensDetails": [
                      {"modality": "IMAGE", "tokenCount": 1680}
                  ],
              },
          },
      }),
  ]
  store.save_bytes(out_rel, "\n".join(pred_lines).encode("utf-8"))

  store.write_json(
      "state/step5_generate_batch_state.json",
      {
          "step_tag": "step5_generate",
          "model": MODEL_FLASH_IMAGE,
          "target_w": 1500,
          "target_h": 1500,
          "fit_mode": "pad",
          "manifest_rel": "jobs/step5_generate_t1/request_manifest.json",
          "jobs": [{
              "shard": 1,
              "job_name": "projects/p/locations/global/batchPredictionJobs/9",
              "dest_gcs_uri": store.gcs_uri(
                  "jobs/step5_generate_t1/output_shard_001"
              ),
              "manifest_rel": "jobs/step5_generate_t1/request_manifest.json",
              "request_count": 2,
              "processed": False,
          }],
      },
  )

  fake_vertex = SimpleNamespace(
      batches=SimpleNamespace(
          get=lambda name: SimpleNamespace(
              name=name,
              state="JOB_STATE_SUCCEEDED",
              completion_stats=SimpleNamespace(
                  successful_count=2, failed_count=0, incomplete_count=0
              ),
              output_info=SimpleNamespace(
                  gcs_output_directory=store.gcs_uri(
                      "jobs/step5_generate_t1/output_shard_001"
                  )
              ),
              error=None,
          )
      )
  )

  poll_res = poll_and_unpack_batch_step("step5_generate", store, fake_vertex)
  assert poll_res["code"] == "ready"
  assert poll_res["newly_unpacked"] == 2

  # Verify unpacked JPEG is exact 1500x1500 padded output.
  unpacked_img = Image.open(
      io.BytesIO(
          store.read_bytes(
              "final_images/lifestyle/SKU1_lifestyle_1500x1500.jpg"
          )
      )
  )
  assert unpacked_img.size == (1500, 1500)

  # Chunk size 1 forces 2 ZIP shards to test multi-part packaging.
  items = [
      CatalogItem(
          id="=CMD('calc')",
          title="+Malicious Title",
          image_link="https://cdn.example.com/1.jpg",
          additional_image_urls=[],
      )
  ]
  summary = collect_status_and_export(
      store, fake_vertex, items, build_zips=True, chunk_size=1
  )
  assert summary["zips"]["zip_parts"] == 2
  assert summary["zips"]["zipped_images"] == 2

  # Inspect first ZIP shard contents.
  zip_bytes = store.read_bytes(summary["zips"]["zip_files"][0]["rel_path"])
  with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
    assert len(zf.namelist()) == 1

  # Inspect CSV manifest headers, formula injection sanitization, and reuse flag.
  csv_text = store.read_bytes(summary["manifest"]["rel_path"]).decode("utf-8")
  rows = list(csv.DictReader(io.StringIO(csv_text)))
  assert len(rows) == 2
  assert rows[0]["id"].startswith("'=CMD")
  assert rows[0]["title"].startswith("'+Malicious")
  life_row = [r for r in rows if r["step"] == "step5_lifestyle"][0]
  assert life_row["also_counts_for_3plus_additional"] == "yes"
  assert life_row["zip_archive_file"].startswith("images_part_")


def test_export_chunked_zips_skips_unchanged_signature():
  bucket = FakeBucket("stage-bkt")
  store = GcsRunStore(bucket=bucket, prefix="runs/r2")
  buf = io.BytesIO()
  Image.new("RGB", (100, 100), (10, 20, 30)).save(buf, format="JPEG")
  uri = store.save_final_jpeg(
      buf.getvalue(), "main_upscaled/SKU9_1500x1500.jpg"
  )
  recs = [{
      "id": "SKU9",
      "title": "Item",
      "step": "step4_main_upscale",
      "model": MODEL_FLASH_IMAGE,
      "source": "batch",
      "status": "ok",
      "gcs_path": uri,
      "rel_subpath": "main_upscaled/SKU9_1500x1500.jpg",
      "in_tokens": 1000,
      "out_tokens": 1680,
      "cost_usd": 0.05,
  }]
  first = export_chunked_zips_to_gcs(recs, store, chunk_size=10)
  second = export_chunked_zips_to_gcs(recs, store, chunk_size=10)
  assert first["zip_files"] == second["zip_files"]
  manifest = write_manifest_csv(recs, {}, first["rel_to_zip"], store)
  assert manifest["ok_count"] == 1


def test_retry_shard_unpacks_even_after_prior_failed_job():
  bucket = FakeBucket("stage-bkt")
  store = GcsRunStore(bucket=bucket, prefix="runs/r3")
  uri = "gs://stage-bkt/runs/r3/src_images/ok.jpg"
  prompt = "Retry prompt"
  sig = short_sha(f"{uri}||{prompt}", 24)
  store.write_json(
      "jobs/retry_manifest.json",
      {
          sig: [{
              "task_key": "SKU2::main_upscale",
              "id": "SKU2",
              "title": "Retry Item",
              "step": "step4_main_upscale",
              "slot_index": 1,
              "rel_subpath": "main_upscaled/SKU2_1500x1500.jpg",
          }]
      },
  )
  b64_img = _make_b64_png(400, 400)
  store.save_bytes(
      "jobs/retry_out/predictions.jsonl",
      (
          "not-valid-json\n" + json.dumps({
              "request": {
                  "contents": [{
                      "parts": [
                          {"fileData": {"fileUri": uri}},
                          {"text": prompt},
                      ]
                  }]
              },
              "response": {
                  "candidates": [{
                      "content": {"parts": [{"inlineData": {"data": b64_img}}]}
                  }]
              },
          })
      ).encode("utf-8"),
  )
  store.write_json(
      "state/step4_upscale_batch_state.json",
      {
          "step_tag": "step4_upscale",
          "model": MODEL_FLASH_IMAGE,
          "target_w": 1500,
          "target_h": 1500,
          "fit_mode": "pad",
          "jobs": [
              {
                  "shard": 1,
                  "job_name": (
                      "projects/p/locations/global/batchPredictionJobs/1"
                  ),
                  "dest_gcs_uri": store.gcs_uri("jobs/failed_out"),
                  "last_state": "JOB_STATE_FAILED",
                  "processed": False,
              },
              {
                  "shard": 2,
                  "job_name": (
                      "projects/p/locations/global/batchPredictionJobs/2"
                  ),
                  "dest_gcs_uri": store.gcs_uri("jobs/retry_out"),
                  "manifest_rel": "jobs/retry_manifest.json",
                  "processed": False,
              },
          ],
      },
  )

  polled_names: list[str] = []

  def _fake_get(name: str):
    polled_names.append(name)
    return SimpleNamespace(
        name=name,
        state="JOB_STATE_SUCCEEDED",
        completion_stats=None,
        output_info=SimpleNamespace(
            gcs_output_directory=store.gcs_uri("jobs/retry_out")
        ),
        error=None,
    )

  fake_vertex = SimpleNamespace(batches=SimpleNamespace(get=_fake_get))
  res = poll_and_unpack_batch_step("step4_upscale", store, fake_vertex)
  # Prior terminal failed job must NOT be re-polled and must NOT deadlock retry.
  assert polled_names == ["projects/p/locations/global/batchPredictionJobs/2"]
  assert res["code"] == "ready"
  assert res["newly_unpacked"] == 1


def test_cli_validate_command(tmp_path):
  from photosynthesis.cli import main as cli_main
  from photosynthesis.schema import build_sample_csv

  csv_path = tmp_path / "sample.csv"
  csv_path.write_text(build_sample_csv(), encoding="utf-8")
  assert cli_main(["validate", "--input", str(csv_path)]) == 0
