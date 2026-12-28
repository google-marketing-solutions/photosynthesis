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
import datetime
import io
import json
from types import SimpleNamespace
import zipfile

from photosynthesis.exporter import collect_status_and_export
from photosynthesis.exporter import export_chunked_zips_to_gcs
from photosynthesis.exporter import extract_req_sig_and_image
from photosynthesis.exporter import poll_and_unpack_batch_step
from photosynthesis.exporter import summarize_persisted_batch_state
from photosynthesis.exporter import validate_archive_subpath
from photosynthesis.exporter import write_manifest_csv
from photosynthesis.gcs_store import GcsRunStore
from photosynthesis.models import build_cloud_run_console_url
from photosynthesis.models import build_vertex_batch_console_url
from photosynthesis.models import build_vertex_batch_list_console_url
from photosynthesis.models import CatalogItem
from photosynthesis.models import MODEL_FLASH_IMAGE
from photosynthesis.models import parse_iso_utc
from photosynthesis.models import short_sha
from photosynthesis.models import to_iso_utc
from PIL import Image
from PIL import IptcImagePlugin
from PIL import PngImagePlugin
import pytest
from tests.test_vertex_runner import FakeBucket


_TEST_GEMINI_XMP = (
    b'<x:xmpmeta xmlns:x="adobe:ns:meta/">'
    b'<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
    b"<rdf:Description "
    b'xmlns:Iptc4xmpExt="http://iptc.org/std/Iptc4xmpExt/2008-02-29/" '
    b'xmlns:photoshop="http://ns.adobe.com/photoshop/1.0/" '
    b"Iptc4xmpExt:DigitalSourceType="
    b'"http://cv.iptc.org/newscodes/digitalsourcetype/trainedAlgorithmicMedia" '
    b'photoshop:Credit="Made with Google AI"/>'
    b"</rdf:RDF></x:xmpmeta>"
)


def _make_b64_png(
    width: int = 800, height: int = 600, *, include_gemini_iptc: bool = False
) -> str:
  """Returns a base64-encoded PNG test fixture with optional Gemini IPTC/XMP."""
  buf = io.BytesIO()
  pnginfo = None
  if include_gemini_iptc:
    pnginfo = PngImagePlugin.PngInfo()
    pnginfo.add_itxt("XML:com.adobe.xmp", _TEST_GEMINI_XMP.decode("utf-8"))
    credit = b"Made with Google AI"
    iptc_iim = b"\x1c\x02\x6e" + len(credit).to_bytes(2, "big") + credit
    bim = (
        b"8BIM\x04\x04\x00\x00"
        + len(iptc_iim).to_bytes(4, "big")
        + iptc_iim
        + b"\x00"
    )
    pnginfo.add_text(
        "Raw profile type iptc",
        f"\nIPTC profile\n{len(bim):8d}\n{bim.hex()}\n",
        zip=True,
    )
  Image.new("RGB", (width, height), (220, 120, 40)).save(
      buf, format="PNG", pnginfo=pnginfo
  )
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

  b64_img = _make_b64_png(900, 600, include_gemini_iptc=True)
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

  # Verify unpacked JPEG is exact 1500x1500 padded output and preserves Gemini
  # IPTC/XMP provenance metadata.
  unpacked_img = Image.open(
      io.BytesIO(
          store.read_bytes(
              "final_images/lifestyle/SKU1_lifestyle_1500x1500.jpg"
          )
      )
  )
  assert unpacked_img.size == (1500, 1500)
  assert unpacked_img.info.get("xmp") == _TEST_GEMINI_XMP
  assert IptcImagePlugin.getiptcinfo(unpacked_img) == {
      (2, 110): b"Made with Google AI"
  }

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


def test_cli_validate_tsv_command(tmp_path, monkeypatch, capsys):
  """Verifies CLI validate succeeds on a tab-delimited .tsv catalog file."""
  from photosynthesis import cli as cli_mod
  from photosynthesis.taxonomy import FALLBACK_L1_GPC_MAP

  monkeypatch.setattr(
      cli_mod, "load_public_gpc_taxonomy", lambda: dict(FALLBACK_L1_GPC_MAP)
  )
  tsv_path = tmp_path / "catalog.tsv"
  tsv_path.write_text(
      "id\ttitle\tgoogle_product_category\timage_link\n"
      "SKU-1\tChair, Oak\t436\thttps://example.com/chair.jpg\n",
      encoding="utf-8",
  )
  assert cli_mod.main(["validate", "--input", str(tsv_path)]) == 0
  summary = json.loads(capsys.readouterr().out)
  assert summary["valid"]
  assert summary["valid_rows"] == 1
  assert summary["matched_columns"]["id"] == "id"
  assert summary["matched_columns"]["image_link"] == "image_link"


def test_batch_step_enrichment_stages_timestamps_and_completion_stats():
  """Verifies batch polling enriches stage, timestamps, and completion stats."""
  bucket = FakeBucket("stage-bkt")
  store = GcsRunStore(bucket=bucket, prefix="runs/r-enrich")

  now = datetime.datetime.now(datetime.timezone.utc)
  created = now - datetime.timedelta(minutes=5)
  started = now - datetime.timedelta(minutes=3)

  store.write_json(
      "state/step4_upscale_batch_state.json",
      {
          "step_tag": "step4_upscale",
          "model": MODEL_FLASH_IMAGE,
          "target_w": 1500,
          "target_h": 1500,
          "fit_mode": "pad",
          "jobs": [{
              "shard": 1,
              "job_name": "projects/p/locations/global/batchPredictionJobs/50",
              "dest_gcs_uri": store.gcs_uri("jobs/out_50"),
              "request_count": 20,
              "processed": False,
          }],
      },
  )

  # 1) Queued state
  queued_vertex = SimpleNamespace(
      batches=SimpleNamespace(
          get=lambda name: SimpleNamespace(
              name=name,
              state="JOB_STATE_PENDING",
              completion_stats=None,
              create_time=created,
              start_time=None,
              update_time=now,
              end_time=None,
              output_info=None,
              error=None,
          )
      )
  )
  queued_res = poll_and_unpack_batch_step("step4_upscale", store, queued_vertex)
  assert queued_res["stage"] == "queued"
  assert queued_res["is_active"]
  assert "50% discounted capacity" in queued_res["stage_description"]
  assert queued_res["total_requests"] == 20
  assert queued_res["completed_requests"] == 0
  assert queued_res["elapsed_sec"] >= 290
  shard0 = queued_res["jobs"][0]
  assert shard0["completion_stats"] == {
      "successful_count": 0,
      "failed_count": 0,
      "incomplete_count": 20,
  }
  assert shard0["create_time"] is not None

  # 2) Running state with partial completion stats
  running_vertex = SimpleNamespace(
      batches=SimpleNamespace(
          get=lambda name: SimpleNamespace(
              name=name,
              state="JOB_STATE_RUNNING",
              completion_stats=SimpleNamespace(
                  successful_count=12, failed_count=1, incomplete_count=7
              ),
              create_time=created,
              start_time=started,
              update_time=now,
              end_time=None,
              output_info=None,
              error=None,
          )
      )
  )
  running_res = poll_and_unpack_batch_step(
      "step4_upscale", store, running_vertex
  )
  assert running_res["stage"] == "running"
  assert running_res["is_active"]
  assert running_res["succeeded_requests"] == 12
  assert running_res["failed_requests"] == 1
  assert running_res["completed_requests"] == 13
  assert running_res["jobs"][0]["start_time"] is not None

  # 3) Failed state
  failed_vertex = SimpleNamespace(
      batches=SimpleNamespace(
          get=lambda name: SimpleNamespace(
              name=name,
              state="JOB_STATE_FAILED",
              completion_stats=SimpleNamespace(
                  successful_count=0, failed_count=20, incomplete_count=0
              ),
              create_time=created,
              start_time=started,
              update_time=now,
              end_time=now,
              output_info=None,
              error=SimpleNamespace(message="Quota exceeded"),
          )
      )
  )
  failed_res = poll_and_unpack_batch_step("step4_upscale", store, failed_vertex)
  assert failed_res["stage"] == "failed"
  assert not failed_res["is_active"]
  assert failed_res["failed_requests"] == 20


def test_collect_status_and_export_emits_progress_phases():
  """Verifies export emits polling and ZIP-building progress phases."""
  bucket = FakeBucket("stage-bkt")
  store = GcsRunStore(bucket=bucket, prefix="runs/r-exp-prog")
  buf = io.BytesIO()
  Image.new("RGB", (200, 200), (100, 120, 140)).save(buf, format="JPEG")
  uri = store.save_final_jpeg(
      buf.getvalue(), "main_upscaled/SKU1_1500x1500.jpg"
  )
  store.upsert_results_jsonl(
      "step4_upscale",
      [{
          "task_key": "SKU1::main_upscale",
          "id": "SKU1",
          "title": "Sample",
          "step": "step4_main_upscale",
          "slot_index": 1,
          "model": MODEL_FLASH_IMAGE,
          "source": "pilot",
          "status": "ok",
          "gcs_path": uri,
          "rel_subpath": "main_upscaled/SKU1_1500x1500.jpg",
          "in_tokens": 100,
          "out_tokens": 200,
          "cost_usd": 0.01,
      }],
  )
  events: list[dict[str, object]] = []
  collect_status_and_export(
      store,
      None,
      [
          CatalogItem(
              id="SKU1", title="Sample", image_link="https://ex.com/1.jpg"
          )
      ],
      build_zips=True,
      progress_cb=events.append,
  )
  phases = [str(e["phase"]) for e in events]
  assert "polling_batch" in phases
  assert "building_zips" in phases


def test_cloud_console_url_builders_and_exporter_shard_links():
  """Verifies Cloud Run and Gemini Platform Cloud Console deep-link builders."""
  # Cloud Run Job execution URL + fallback when exec_id is absent.
  exec_url = build_cloud_run_console_url(
      project_id="my-gcp-proj",
      region="us-central1",
      job_name="photosynthesis-worker",
      execution_name=(
          "projects/12345/locations/us-central1/jobs/"
          "photosynthesis-worker/executions/photosynthesis-worker-abc12"
      ),
  )
  assert exec_url == (
      "https://console.cloud.google.com/run/jobs/executions/details/"
      "us-central1/photosynthesis-worker-abc12/tasks?project=my-gcp-proj"
  )

  fallback_url = build_cloud_run_console_url(
      project_id="my-gcp-proj",
      region="us-central1",
      job_name="photosynthesis-worker",
      execution_name="",
  )
  assert fallback_url == (
      "https://console.cloud.google.com/run/jobs/details/"
      "us-central1/photosynthesis-worker/executions?project=my-gcp-proj"
  )
  assert not build_cloud_run_console_url("", "us-central1", "job")
  assert not build_cloud_run_console_url("bad/proj", "us-central1", "job")

  # Gemini Platform Batch Prediction Job URL prefers human-readable project_id.
  vertex_url = build_vertex_batch_console_url(
      "projects/999888/locations/global/batchPredictionJobs/777666",
      project_id="my-gcp-proj",
  )
  assert vertex_url == (
      "https://console.cloud.google.com/vertex-ai/locations/global/"
      "batch-predictions/777666?project=my-gcp-proj"
  )
  # Falls back to parsed project segment when project_id is empty.
  assert build_vertex_batch_console_url(
      "projects/999888/locations/us-central1/batchPredictionJobs/555"
  ) == (
      "https://console.cloud.google.com/vertex-ai/locations/us-central1/"
      "batch-predictions/555?project=999888"
  )
  assert not build_vertex_batch_console_url("invalid-resource", "my-proj")
  assert build_vertex_batch_list_console_url("my-gcp-proj") == (
      "https://console.cloud.google.com/vertex-ai/batch-predictions"
      "?project=my-gcp-proj"
  )
  assert not build_vertex_batch_list_console_url("")

  # Verify poll_and_unpack_batch_step populates shard and step console_urls.
  bucket = FakeBucket("stage-bkt")
  store = GcsRunStore(bucket=bucket, prefix="runs/r-console")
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
                      "projects/999888/locations/global/"
                      "batchPredictionJobs/1001"
                  ),
                  "dest_gcs_uri": store.gcs_uri("jobs/out_1"),
                  "request_count": 10,
                  "processed": False,
              },
              {
                  "shard": 2,
                  "job_name": (
                      "projects/999888/locations/global/"
                      "batchPredictionJobs/1002"
                  ),
                  "dest_gcs_uri": store.gcs_uri("jobs/out_2"),
                  "request_count": 10,
                  "processed": False,
              },
          ],
      },
  )
  fake_vertex = SimpleNamespace(
      batches=SimpleNamespace(
          get=lambda name: SimpleNamespace(
              name=name,
              state="JOB_STATE_RUNNING",
              completion_stats=None,
              output_info=None,
              error=None,
          )
      )
  )
  res = poll_and_unpack_batch_step(
      "step4_upscale", store, fake_vertex, project_id="my-gcp-proj"
  )
  assert res["jobs"][0]["console_url"] == (
      "https://console.cloud.google.com/vertex-ai/locations/global/"
      "batch-predictions/1001?project=my-gcp-proj"
  )
  assert res["jobs"][1]["console_url"] == (
      "https://console.cloud.google.com/vertex-ai/locations/global/"
      "batch-predictions/1002?project=my-gcp-proj"
  )
  # Multi-shard step summary links to the project batch-predictions list.
  assert res["console_url"] == (
      "https://console.cloud.google.com/vertex-ai/batch-predictions"
      "?project=my-gcp-proj"
  )


@pytest.mark.parametrize(
    "unknown_state", ("JOB_STATE_PAUSED", "JOB_STATE_UNSPECIFIED", "")
)
def test_unknown_vertex_state_stays_active_and_never_false_succeeded(
    unknown_state: str,
):
  """Verifies unknown Gemini Platform states remain active, not succeeded."""
  bucket = FakeBucket("stage-bkt")
  store = GcsRunStore(bucket=bucket, prefix="runs/r-unknown")
  store.write_json(
      "state/step4_upscale_batch_state.json",
      {
          "step_tag": "step4_upscale",
          "model": MODEL_FLASH_IMAGE,
          "target_w": 1500,
          "target_h": 1500,
          "fit_mode": "pad",
          "jobs": [{
              "shard": 1,
              "job_name": "projects/p/locations/global/batchPredictionJobs/88",
              "dest_gcs_uri": store.gcs_uri("jobs/out_88"),
              "request_count": 5,
              "processed": False,
          }],
      },
  )
  fake_vertex = SimpleNamespace(
      batches=SimpleNamespace(
          get=lambda name, st=unknown_state: SimpleNamespace(
              name=name,
              state=st,
              completion_stats=None,
              output_info=None,
              error=None,
          )
      )
  )
  res = poll_and_unpack_batch_step("step4_upscale", store, fake_vertex)
  assert res["code"] == "still_running"
  assert res["stage"] == "running"
  assert res["is_active"]


def test_succeeded_stage_description_distinguishes_unpacked_vs_pending():
  """Verifies succeeded description reflects whether outputs are unpacked."""
  bucket = FakeBucket("stage-bkt")
  store = GcsRunStore(bucket=bucket, prefix="runs/r-succ-desc")
  store.write_json(
      "state/step4_upscale_batch_state.json",
      {
          "step_tag": "step4_upscale",
          "model": MODEL_FLASH_IMAGE,
          "target_w": 1500,
          "target_h": 1500,
          "fit_mode": "pad",
          "jobs": [{
              "shard": 1,
              "job_name": "projects/p/locations/global/batchPredictionJobs/91",
              "dest_gcs_uri": store.gcs_uri("jobs/out_91"),
              "request_count": 4,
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
                  successful_count=4, failed_count=0, incomplete_count=0
              ),
              output_info=None,
              error=None,
          )
      )
  )
  pending_res = poll_and_unpack_batch_step(
      "step4_upscale", store, fake_vertex, unpack_outputs=False
  )
  assert pending_res["stage"] == "succeeded"
  assert "Unpack & Build ZIPs" in pending_res["stage_description"]

  # Once marked processed, description reflects unpacked outputs.
  state = store.read_json("state/step4_upscale_batch_state.json")
  state["jobs"][0]["processed"] = True
  store.write_json("state/step4_upscale_batch_state.json", state)
  unpacked_res = poll_and_unpack_batch_step(
      "step4_upscale", store, fake_vertex, unpack_outputs=False
  )
  assert unpacked_res["stage"] == "succeeded"
  assert "unpacked in Cloud Storage" in unpacked_res["stage_description"]


def test_read_only_poll_skips_rewriting_unchanged_batch_state():
  """Verifies read-only batch status polling skips redundant GCS rewrites."""
  bucket = FakeBucket("stage-bkt")
  store = GcsRunStore(bucket=bucket, prefix="runs/r-readonly")
  store.write_json(
      "state/step4_upscale_batch_state.json",
      {
          "step_tag": "step4_upscale",
          "model": MODEL_FLASH_IMAGE,
          "target_w": 1500,
          "target_h": 1500,
          "fit_mode": "pad",
          "jobs": [{
              "shard": 1,
              "job_name": "projects/p/locations/global/batchPredictionJobs/7",
              "dest_gcs_uri": store.gcs_uri("jobs/out_7"),
              "request_count": 10,
              "processed": False,
          }],
      },
  )
  fake_vertex = SimpleNamespace(
      batches=SimpleNamespace(
          get=lambda name: SimpleNamespace(
              name=name,
              state="JOB_STATE_RUNNING",
              completion_stats=None,
              output_info=None,
              error=None,
          )
      )
  )
  writes: list[str] = []
  orig_write = store.write_json

  def _spy_write(rel_path: str, payload):
    writes.append(rel_path)
    return orig_write(rel_path, payload)

  store.write_json = _spy_write  # type: ignore[method-assign]

  # First poll records initial state transition (writes once).
  poll_and_unpack_batch_step(
      "step4_upscale", store, fake_vertex, unpack_outputs=False
  )
  assert writes == ["state/step4_upscale_batch_state.json"]

  # Second identical poll does NOT rewrite batch_state.json.
  writes.clear()
  poll_and_unpack_batch_step(
      "step4_upscale", store, fake_vertex, unpack_outputs=False
  )
  assert not writes


def test_console_url_builders_reject_dot_segments_and_invalid_captures():
  """Verifies path-traversal dot segments are rejected in console URLs."""
  assert not build_cloud_run_console_url("my-proj", "..", "job")
  assert not build_cloud_run_console_url("my-proj", "us-central1", "..")
  assert not build_cloud_run_console_url("..", "us-central1", "job")
  assert not build_cloud_run_console_url(
      "my-proj",
      execution_name="projects/p/locations/../jobs/j/executions/..",
  )
  assert not build_cloud_run_console_url(
      "my-proj",
      execution_name="projects/../locations/us-central1/jobs/j/executions/e1",
  )
  assert not build_vertex_batch_console_url(
      "projects/p/locations/../batchPredictionJobs/123",
      project_id="my-proj",
  )
  assert not build_vertex_batch_console_url(
      "projects/../locations/global/batchPredictionJobs/123",
      project_id="my-proj",
  )


def test_to_iso_utc_and_parse_iso_utc_normalize_offsets_and_reject_garbage():
  """Verifies to_iso_utc normalizes non-UTC strings and rejects invalid text."""
  assert to_iso_utc("2026-11-27T10:00:00-08:00") == "2026-11-27T18:00:00+00:00"
  assert to_iso_utc("2026-11-27T10:00:00Z") == "2026-11-27T10:00:00+00:00"
  assert to_iso_utc("not-a-timestamp") is None
  assert to_iso_utc("   ") is None
  assert to_iso_utc(None) is None
  parsed = parse_iso_utc("2026-11-27T10:00:00-08:00")
  assert parsed is not None
  assert parsed.hour == 18
  assert parsed.tzinfo == datetime.timezone.utc


def test_summarize_persisted_batch_state_branches():
  """Verifies summarize_persisted_batch_state across empty and job states."""
  assert summarize_persisted_batch_state(None) is None
  assert summarize_persisted_batch_state({"jobs": []}) is None

  running = summarize_persisted_batch_state(
      {
          "jobs": [{
              "shard": 1,
              "job_name": "projects/p/locations/global/batchPredictionJobs/10",
              "request_count": 12,
              "last_state": "JOB_STATE_RUNNING",
              "processed": False,
          }]
      },
      project_id="proj-a",
  )
  assert running is not None
  assert running["code"] == "still_running"
  assert running["stage"] == "running"
  assert running["is_active"]
  assert "batch-predictions/10?project=proj-a" in running["console_url"]

  failed = summarize_persisted_batch_state({
      "jobs": [{
          "shard": 1,
          "job_name": "projects/p/locations/global/batchPredictionJobs/11",
          "request_count": 12,
          "last_state": "JOB_STATE_FAILED",
          "processed": False,
      }]
  })
  assert failed is not None
  assert failed["code"] == "failed"
  assert failed["stage"] == "failed"
  assert not failed["is_active"]

  succeeded = summarize_persisted_batch_state({
      "jobs": [{
          "shard": 1,
          "job_name": "projects/p/locations/global/batchPredictionJobs/12",
          "request_count": 12,
          "last_state": "JOB_STATE_SUCCEEDED",
          "processed": True,
      }]
  })
  assert succeeded is not None
  assert succeeded["code"] == "ready"
  assert succeeded["stage"] == "succeeded"
  assert not succeeded["is_active"]

  # JOB_STATE_SUCCEEDED with all requests failed classifies as failed.
  all_failed_job = summarize_persisted_batch_state({
      "jobs": [{
          "shard": 1,
          "job_name": "projects/p/locations/global/batchPredictionJobs/13",
          "request_count": 5,
          "last_state": "JOB_STATE_SUCCEEDED",
          "stats": {"succeeded": 0, "failed": 5, "incomplete": 0},
          "processed": True,
      }]
  })
  assert all_failed_job is not None
  assert all_failed_job["stage"] == "failed"


def test_collect_status_and_export_read_only_preserves_and_reconciles():
  """Verifies read-only status polls preserve prior deliverables accurately."""
  bucket = FakeBucket("stage-bkt")
  store = GcsRunStore(bucket=bucket, prefix="runs/r-readonly-export")
  prior_manifest = {
      "rel_path": "deliverables/image_manifest_and_cost_report.csv",
      "row_count": 2,
      "total_cost_usd": 0.25,
  }
  store.write_json(
      "state/export_summary.json",
      {
          "any_running": False,
          "counts": {
              "main_upscaled_ok": 2,
              "additional_ok": 0,
              "lifestyle_ok": 0,
              "total_ok": 2,
              "total_failed": 0,
          },
          "zips": {
              "zipped_images": 2,
              "zip_parts": 1,
              "zip_files": [{
                  "filename": "part1.zip",
                  "rel_path": "zips/part1.zip",
                  "image_count": 2,
                  "size_bytes": 512,
              }],
          },
          "manifest": prior_manifest,
          "total_cost_usd": 0.25,
      },
  )
  items = [
      CatalogItem(id="SKU1", title="Item 1", image_link="https://ex.com/1.jpg")
  ]

  # Read-only poll with empty records preserves zips/manifest/counts/cost even
  # when build_zips=True without overwriting deliverables CSV.
  res_preserved = collect_status_and_export(
      store, None, items, build_zips=True, unpack_outputs=False
  )
  assert res_preserved["manifest"] == prior_manifest
  assert res_preserved["counts"]["main_upscaled_ok"] == 2
  assert res_preserved["total_cost_usd"] == pytest.approx(0.25)
  assert not store.exists("deliverables/image_manifest_and_cost_report.csv")

  # After a new pilot result is appended, read-only poll updates manifest and
  # total_cost_usd so counts and cost remain consistent.
  store.upsert_results_jsonl(
      "step4_upscale",
      [{
          "task_key": "SKU1::main_upscale",
          "id": "SKU1",
          "title": "Item 1",
          "step": "step4_main_upscale",
          "slot_index": 1,
          "model": MODEL_FLASH_IMAGE,
          "source": "pilot",
          "status": "ok",
          "gcs_path": "gs://stage-bkt/runs/r/final_images/main_upscaled/1.jpg",
          "rel_subpath": "main_upscaled/1.jpg",
          "in_tokens": 100,
          "out_tokens": 200,
          "cost_usd": 0.77,
      }],
  )
  res_updated = collect_status_and_export(
      store, None, items, build_zips=False, unpack_outputs=False
  )
  assert res_updated["counts"]["main_upscaled_ok"] == 1
  assert res_updated["total_cost_usd"] == pytest.approx(0.77)
  assert res_updated["manifest"]["row_count"] == 1

  # In-place record upsert (same row count, updated cost) regenerates manifest
  # because the source digest changed.
  store.upsert_results_jsonl(
      "step4_upscale",
      [{
          "task_key": "SKU1::main_upscale",
          "id": "SKU1",
          "title": "Item 1",
          "step": "step4_main_upscale",
          "slot_index": 1,
          "model": MODEL_FLASH_IMAGE,
          "source": "pilot",
          "status": "ok",
          "gcs_path": "gs://stage-bkt/runs/r/final_images/main_upscaled/1.jpg",
          "rel_subpath": "main_upscaled/1.jpg",
          "in_tokens": 100,
          "out_tokens": 200,
          "cost_usd": 1.25,
      }],
  )
  res_in_place = collect_status_and_export(
      store, None, items, build_zips=False, unpack_outputs=False
  )
  assert res_in_place["total_cost_usd"] == pytest.approx(1.25)
  assert res_in_place["manifest"]["total_cost_usd"] == pytest.approx(1.25)
