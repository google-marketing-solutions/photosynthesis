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
"""Unit tests for superseding stale upscale batch state during Lanczos runs."""

import base64
import csv
import io
import json
import types
import zipfile

from photosynthesis import cli as cli_module
from photosynthesis.exporter import collect_status_and_export
from photosynthesis.exporter import summarize_persisted_batch_state
from photosynthesis.gcs_store import GcsRunStore
from photosynthesis.models import CatalogItem
from photosynthesis.models import MODEL_FLASH_IMAGE
from photosynthesis.models import MODEL_LANCZOS
from photosynthesis.models import parse_iso_utc
from photosynthesis.models import short_sha
from photosynthesis.vertex_runner import build_and_submit_vertex_batch
from photosynthesis.vertex_runner import build_upscale_task_specs
from photosynthesis.vertex_runner import run_lanczos_batch
from PIL import Image
import pytest
from tests.test_vertex_runner import FakeBucket


def _make_jpeg_bytes(
    width: int, height: int, color: tuple[int, int, int]
) -> bytes:
  buf = io.BytesIO()
  Image.new("RGB", (width, height), color).save(buf, format="JPEG", quality=92)
  return buf.getvalue()


def _make_b64_png(width: int, height: int, color: tuple[int, int, int]) -> str:
  buf = io.BytesIO()
  Image.new("RGB", (width, height), color).save(buf, format="PNG")
  return base64.b64encode(buf.getvalue()).decode("ascii")


def _center_rgb(jpeg_bytes: bytes) -> tuple[int, int, int]:
  with Image.open(io.BytesIO(jpeg_bytes)) as img:
    rgb_img = img.convert("RGB")
    r, g, b = rgb_img.getpixel((rgb_img.width // 2, rgb_img.height // 2))
    return int(r), int(g), int(b)


def test_running_gemini_batch_superseded_unblocks_zips_and_prevents_overwrite(
    monkeypatch,
):
  """Stale running Gemini job is superseded so ZIPs build without overwrite."""
  bucket = FakeBucket("stage-bkt")
  store = GcsRunStore(bucket=bucket, prefix="runs/r-stale-running")
  red_lanczos_src = Image.new("RGB", (300, 300), (220, 30, 30))
  monkeypatch.setattr(
      "photosynthesis.vertex_runner.download_pil_rgb",
      lambda url, sess, check_dns=True: red_lanczos_src,
  )

  items = [
      CatalogItem(
          id="SKU-RUN",
          title="Sample Lamp",
          image_link="https://cdn.example.com/sku-run.jpg",
          src_dims=[300, 300],
          needs_upscale=True,
      )
  ]
  specs = build_upscale_task_specs(items, 400, 400)
  spec = specs[0]

  # Stage a late-finishing Gemini prediction shard that would overwrite the
  # final JPEG with solid blue pixels if the old job were ever polled/unpacked.
  staged_src_uri = store.gcs_uri("src_images/staged_sku_run.jpg")
  req_sig = short_sha(f"{staged_src_uri}||{spec['prompt']}", 24)
  store.write_json(
      "jobs/old_manifest.json",
      {
          req_sig: [{
              "task_key": spec["task_key"],
              "id": spec["id"],
              "title": spec["title"],
              "step": spec["step"],
              "slot_index": spec["slot_index"],
              "prompt_hash": spec["prompt_hash"],
              "rel_subpath": spec["rel_subpath"],
          }]
      },
  )
  blue_b64 = _make_b64_png(400, 400, (30, 60, 220))
  store.save_bytes(
      "jobs/old_out/predictions.jsonl",
      (
          json.dumps({
              "request": {
                  "contents": [{
                      "parts": [
                          {"fileData": {"fileUri": staged_src_uri}},
                          {"text": spec["prompt"]},
                      ]
                  }]
              },
              "response": {
                  "candidates": [{
                      "content": {"parts": [{"inlineData": {"data": blue_b64}}]}
                  }]
              },
          })
          + "\n"
      ).encode("utf-8"),
  )
  stale_job_name = "projects/demo-proj/locations/global/batchPredictionJobs/101"
  store.write_json(
      "state/step4_upscale_batch_state.json",
      {
          "step_tag": "step4_upscale",
          "model": MODEL_FLASH_IMAGE,
          "target_w": 400,
          "target_h": 400,
          "fit_mode": "pad",
          "manifest_rel": "jobs/old_manifest.json",
          "jobs": [{
              "shard": 1,
              "job_name": stale_job_name,
              "dest_gcs_uri": store.gcs_uri("jobs/old_out"),
              "manifest_rel": "jobs/old_manifest.json",
              "request_count": 1,
              "last_state": "JOB_STATE_RUNNING",
              "processed": False,
          }],
      },
  )

  lanczos_res = run_lanczos_batch(
      specs, store, target_w=400, target_h=400, fit_mode="pad", check_dns=False
  )
  assert lanczos_res["status"] == "complete"
  assert lanczos_res["ok_count"] == 1
  assert lanczos_res["superseded_batch_jobs"] == 1

  updated_state = store.read_json("state/step4_upscale_batch_state.json")
  assert isinstance(updated_state["jobs"], list)
  assert not updated_state["jobs"]
  assert updated_state["superseded_by"] == MODEL_LANCZOS
  assert parse_iso_utc(updated_state["superseded_at"]) is not None
  assert len(updated_state["superseded_jobs"]) == 1
  archived = updated_state["superseded_jobs"][0]
  assert archived["job_name"] == stale_job_name
  assert archived["last_state"] == "JOB_STATE_RUNNING"
  assert archived["superseded_by"] == MODEL_LANCZOS
  assert parse_iso_utc(archived["superseded_at"]) is not None
  assert summarize_persisted_batch_state(updated_state) is None

  # Export must NOT poll or unpack the superseded Gemini shard.
  polled_names: list[str] = []

  def _late_gemini_get(name: str):
    polled_names.append(name)
    return types.SimpleNamespace(
        name=name,
        state="JOB_STATE_SUCCEEDED",
        completion_stats=None,
        output_info=types.SimpleNamespace(
            gcs_output_directory=store.gcs_uri("jobs/old_out")
        ),
        error=None,
    )

  fake_vertex = types.SimpleNamespace(
      batches=types.SimpleNamespace(get=_late_gemini_get)
  )
  summary = collect_status_and_export(
      store, fake_vertex, items, build_zips=True
  )
  assert not polled_names
  assert not summary["any_running"]
  assert summary["upscale_batch"]["code"] == "not_submitted"
  assert summary["zips"]["zip_parts"] == 1
  assert summary["zips"]["zipped_images"] == 1

  # Both the stored final JPEG and the ZIP member remain the red Lanczos output.
  stored_r, stored_g, stored_b = _center_rgb(
      store.read_bytes(f"final_images/{spec['rel_subpath']}")
  )
  assert stored_r > 180 and stored_g < 80 and stored_b < 80

  zip_rel = summary["zips"]["zip_files"][0]["rel_path"]
  with zipfile.ZipFile(io.BytesIO(store.read_bytes(zip_rel)), "r") as zf:
    zipped_bytes = zf.read(spec["rel_subpath"])
  zip_r, zip_g, zip_b = _center_rgb(zipped_bytes)
  assert zip_r > 180 and zip_g < 80 and zip_b < 80


def test_failed_gemini_batch_superseded_unblocks_cli_export_and_keeps_costs(
    monkeypatch, tmp_path
):
  """Stale failed Gemini job is cleared for CLI export while preserving spend."""
  bucket = FakeBucket("stage-bkt")
  store = GcsRunStore(bucket=bucket, prefix="runs/r-stale-failed")
  green_src = Image.new("RGB", (300, 300), (30, 200, 50))
  monkeypatch.setattr(
      "photosynthesis.vertex_runner.download_pil_rgb",
      lambda url, sess, check_dns=True: green_src,
  )

  hist_item = CatalogItem(
      id="SKU-HIST",
      title="Historical Gemini SKU",
      image_link="https://cdn.example.com/hist.jpg",
      src_dims=[300, 300],
      needs_upscale=False,
  )
  fix_item = CatalogItem(
      id="SKU-FIX",
      title="Fallback Lanczos SKU",
      image_link="https://cdn.example.com/fix.jpg",
      src_dims=[300, 300],
      needs_upscale=True,
  )
  store.write_json(
      "state/catalog.json", [hist_item.to_dict(), fix_item.to_dict()]
  )

  hist_rel = "main_upscaled/SKU-HIST_400x400.jpg"
  hist_uri = store.save_final_jpeg(
      _make_jpeg_bytes(400, 400, (180, 180, 180)), hist_rel
  )
  store.write_jsonl(
      "results/step4_upscale_results.jsonl",
      [
          {
              "task_key": "SKU-HIST::main_upscale",
              "id": "SKU-HIST",
              "title": "Historical Gemini SKU",
              "step": "step4_main_upscale",
              "slot_index": 1,
              "model": MODEL_FLASH_IMAGE,
              "status": "ok",
              "source": "pilot",
              "target_w": 400,
              "target_h": 400,
              "fit_mode": "pad",
              "in_tokens": 1200,
              "out_tokens": 1680,
              "cost_usd": 0.051,
              "gcs_path": hist_uri,
              "rel_subpath": hist_rel,
          },
          {
              "task_key": "SKU-FIX::main_upscale",
              "id": "SKU-FIX",
              "title": "Fallback Lanczos SKU",
              "step": "step4_main_upscale",
              "slot_index": 1,
              "model": MODEL_FLASH_IMAGE,
              "status": "error: batch_failed",
              "source": "batch",
              "target_w": 400,
              "target_h": 400,
              "fit_mode": "pad",
              "in_tokens": 0,
              "out_tokens": 0,
              "cost_usd": 0.0,
              "gcs_path": "",
              "rel_subpath": "main_upscaled/SKU-FIX_400x400.jpg",
          },
      ],
  )
  failed_job_name = (
      "projects/demo-proj/locations/global/batchPredictionJobs/202"
  )
  store.write_json(
      "state/step4_upscale_batch_state.json",
      {
          "step_tag": "step4_upscale",
          "model": MODEL_FLASH_IMAGE,
          "target_w": 400,
          "target_h": 400,
          "fit_mode": "pad",
          "jobs": [{
              "shard": 1,
              "job_name": failed_job_name,
              "dest_gcs_uri": store.gcs_uri("jobs/failed_out"),
              "request_count": 1,
              "last_state": "JOB_STATE_FAILED",
              "processed": False,
          }],
      },
  )

  # Run Lanczos with retry_failed_only=True on the SKU needing upscale.
  specs = build_upscale_task_specs([hist_item, fix_item], 400, 400)
  assert len(specs) == 1
  lanczos_res = run_lanczos_batch(
      specs,
      store,
      target_w=400,
      target_h=400,
      fit_mode="pad",
      retry_failed_only=True,
      check_dns=False,
  )
  assert lanczos_res["ok_count"] == 1
  assert lanczos_res["superseded_batch_jobs"] == 1

  # Historical Gemini spend record remains intact alongside the Lanczos record.
  persisted_records = {
      r["task_key"]: r
      for r in store.read_jsonl("results/step4_upscale_results.jsonl")
  }
  assert persisted_records["SKU-HIST::main_upscale"][
      "cost_usd"
  ] == pytest.approx(0.051)
  assert persisted_records["SKU-HIST::main_upscale"]["in_tokens"] == 1200
  assert persisted_records["SKU-HIST::main_upscale"]["out_tokens"] == 1680
  assert persisted_records["SKU-FIX::main_upscale"]["status"] == "ok"
  assert persisted_records["SKU-FIX::main_upscale"]["model"] == MODEL_LANCZOS

  # CLI `export --download-dir` must succeed (exit 0) and write deliverables.
  monkeypatch.setattr(
      cli_module.GcsRunStore,
      "from_bucket_spec",
      classmethod(lambda cls, bucket_spec, run_id="", project=None: store),
  )

  def _forbid_batch_poll(name: str):
    raise AssertionError(f"Unexpected poll of superseded job: {name}")

  monkeypatch.setattr(
      cli_module,
      "create_vertex_client",
      lambda project: types.SimpleNamespace(
          batches=types.SimpleNamespace(get=_forbid_batch_poll)
      ),
  )

  download_dir = tmp_path / "deliverables"
  exit_code = cli_module.main([
      "export",
      "--project",
      "demo-proj",
      "--bucket",
      "gs://stage-bkt/photosynthesis",
      "--run-id",
      "r-stale-failed",
      "--download-dir",
      str(download_dir),
  ])
  assert exit_code == 0

  export_summary = store.read_json("state/export_summary.json")
  assert export_summary["upscale_batch"]["code"] == "not_submitted"
  assert export_summary["total_cost_usd"] == pytest.approx(0.051, abs=1e-6)
  assert (download_dir / "images_part_001_of_001.zip").is_file()

  manifest_path = download_dir / "image_manifest_and_cost_report.csv"
  assert manifest_path.is_file()
  with manifest_path.open("r", encoding="utf-8", newline="") as fh:
    rows = {row["id"]: row for row in csv.DictReader(fh)}
  assert float(rows["SKU-HIST"]["cost_usd"]) == pytest.approx(0.051, abs=1e-6)
  assert rows["SKU-FIX"]["model"] == MODEL_LANCZOS
  assert rows["SKU-FIX"]["status"] == "ok"


def test_not_todo_fast_path_supersedes_stale_state_and_is_idempotent(
    monkeypatch: pytest.MonkeyPatch,
):
  """All-reused fast-path supersedes stale jobs and preserves prior history."""
  bucket = FakeBucket("stage-bkt")
  store = GcsRunStore(bucket=bucket, prefix="runs/r-fast-path")

  items = [
      CatalogItem(
          id="SKU-REUSE",
          title="Already Upscaled Item",
          image_link="https://cdn.example.com/reuse.jpg",
          src_dims=[300, 300],
          needs_upscale=True,
      )
  ]
  specs = build_upscale_task_specs(items, 400, 400)
  rel_subpath = specs[0]["rel_subpath"]
  gcs_uri = store.save_final_jpeg(
      _make_jpeg_bytes(400, 400, (120, 120, 120)), rel_subpath
  )
  store.write_jsonl(
      "results/step4_upscale_results.jsonl",
      [{
          "task_key": specs[0]["task_key"],
          "id": "SKU-REUSE",
          "title": "Already Upscaled Item",
          "step": "step4_main_upscale",
          "slot_index": 1,
          "model": MODEL_LANCZOS,
          "status": "ok",
          "source": "lanczos",
          "target_w": 400,
          "target_h": 400,
          "fit_mode": "pad",
          "in_tokens": 0,
          "out_tokens": 0,
          "cost_usd": 0.0,
          "gcs_path": gcs_uri,
          "rel_subpath": rel_subpath,
      }],
  )
  earlier_job = {
      "shard": 1,
      "job_name": "projects/demo-proj/locations/global/batchPredictionJobs/1",
      "last_state": "JOB_STATE_FAILED",
      "superseded_at": "2026-12-20T00:00:00+00:00",
      "superseded_by": MODEL_LANCZOS,
  }
  stale_job = {
      "shard": 2,
      "job_name": "projects/demo-proj/locations/global/batchPredictionJobs/2",
      "last_state": "JOB_STATE_RUNNING",
      "processed": False,
  }
  store.write_json(
      "state/step4_upscale_batch_state.json",
      {
          "step_tag": "step4_upscale",
          "model": MODEL_FLASH_IMAGE,
          "target_w": 400,
          "target_h": 400,
          "fit_mode": "pad",
          "superseded_jobs": [earlier_job],
          "jobs": [stale_job],
      },
  )

  # First call takes the `not todo` fast-path and archives the stale job.
  res1 = run_lanczos_batch(
      specs, store, target_w=400, target_h=400, fit_mode="pad", check_dns=False
  )
  assert res1["reused_count"] == 1
  assert res1["processed_count"] == 0
  assert res1["superseded_batch_jobs"] == 1

  state = store.read_json("state/step4_upscale_batch_state.json")
  assert isinstance(state["jobs"], list)
  assert not state["jobs"]
  assert len(state["superseded_jobs"]) == 2
  assert state["superseded_jobs"][0] == earlier_job
  assert state["superseded_jobs"][1]["job_name"] == stale_job["job_name"]
  assert state["superseded_jobs"][1]["superseded_by"] == MODEL_LANCZOS
  assert parse_iso_utc(state["superseded_jobs"][1]["superseded_at"]) is not None

  # Second call is an idempotent no-op and does not rewrite the state file.
  writes: list[str] = []
  orig_write = store.write_json

  def _spy_write(rel_path: str, payload):
    writes.append(rel_path)
    return orig_write(rel_path, payload)

  monkeypatch.setattr(store, "write_json", _spy_write)
  res2 = run_lanczos_batch(
      specs, store, target_w=400, target_h=400, fit_mode="pad", check_dns=False
  )
  assert res2["reused_count"] == 1
  assert res2["superseded_batch_jobs"] == 0
  assert not writes


def test_pure_lanczos_without_batch_state_does_not_create_state_file(
    monkeypatch,
):
  """Pure-Lanczos runs leave state/step4_upscale_batch_state.json absent."""
  bucket = FakeBucket("stage-bkt")
  store = GcsRunStore(bucket=bucket, prefix="runs/r-pure-lanczos")
  src_img = Image.new("RGB", (300, 300), (200, 200, 200))
  monkeypatch.setattr(
      "photosynthesis.vertex_runner.download_pil_rgb",
      lambda url, sess, check_dns=True: src_img,
  )

  items = [
      CatalogItem(
          id="SKU-PURE",
          title="Pure Lanczos Item",
          image_link="https://cdn.example.com/pure.jpg",
          src_dims=[300, 300],
          needs_upscale=True,
      )
  ]
  specs = build_upscale_task_specs(items, 400, 400)

  res_first = run_lanczos_batch(
      specs, store, target_w=400, target_h=400, fit_mode="pad", check_dns=False
  )
  assert res_first["ok_count"] == 1
  assert res_first["superseded_batch_jobs"] == 0
  assert not store.exists("state/step4_upscale_batch_state.json")

  # Re-run hits `not todo` fast-path and still does not create a state file.
  res_second = run_lanczos_batch(
      specs, store, target_w=400, target_h=400, fit_mode="pad", check_dns=False
  )
  assert res_second["reused_count"] == 1
  assert res_second["superseded_batch_jobs"] == 0
  assert not store.exists("state/step4_upscale_batch_state.json")


def test_resubmitting_gemini_after_lanczos_works_and_preserves_history(
    monkeypatch,
):
  """Switching Gemini -> Lanczos -> Gemini -> Lanczos keeps audit history."""
  bucket = FakeBucket("stage-bkt")
  store = GcsRunStore(bucket=bucket, prefix="runs/r-roundtrip")
  src_img = Image.new("RGB", (300, 300), (100, 140, 180))
  monkeypatch.setattr(
      "photosynthesis.vertex_runner.download_pil_rgb",
      lambda url, sess, check_dns=True: src_img,
  )
  monkeypatch.setattr(
      "photosynthesis.gcs_store.download_pil_rgb",
      lambda url, sess, check_dns=True: src_img,
  )

  items = [
      CatalogItem(
          id="SKU-RT",
          title="Roundtrip Item",
          image_link="https://cdn.example.com/rt.jpg",
          src_dims=[300, 300],
          needs_upscale=True,
      )
  ]
  specs = build_upscale_task_specs(items, 400, 400)

  job1_name = "projects/demo-proj/locations/global/batchPredictionJobs/301"
  store.write_json(
      "state/step4_upscale_batch_state.json",
      {
          "step_tag": "step4_upscale",
          "model": MODEL_FLASH_IMAGE,
          "target_w": 400,
          "target_h": 400,
          "fit_mode": "pad",
          "jobs": [{
              "shard": 1,
              "job_name": job1_name,
              "dest_gcs_uri": store.gcs_uri("jobs/out_301"),
              "request_count": 1,
              "last_state": "JOB_STATE_FAILED",
              "processed": False,
          }],
      },
  )

  # 1) Switch to Lanczos -> job1 archived, jobs cleared.
  run_lanczos_batch(
      specs, store, target_w=400, target_h=400, fit_mode="pad", check_dns=False
  )

  # 2) Switch back to Gemini Batch -> must NOT return already_submitted=True.
  job2_name = "projects/demo-proj/locations/global/batchPredictionJobs/302"
  fake_vertex = types.SimpleNamespace(
      batches=types.SimpleNamespace(
          create=lambda model, src, config: types.SimpleNamespace(
              name=job2_name,
              state="JOB_STATE_PENDING",
              create_time=None,
          )
      )
  )
  submit_res = build_and_submit_vertex_batch(
      step_tag="step4_upscale",
      model_name=MODEL_FLASH_IMAGE,
      task_specs=specs,
      vertex_client=fake_vertex,
      store=store,
      target_w=400,
      target_h=400,
      fit_mode="pad",
      check_dns=False,
      project_id="demo-proj",
  )
  assert not submit_res["already_submitted"]
  assert submit_res["submitted_count"] == 1
  mid_state = store.read_json("state/step4_upscale_batch_state.json")
  assert [j["job_name"] for j in mid_state["jobs"]] == [job2_name]
  assert [j["job_name"] for j in mid_state["superseded_jobs"]] == [job1_name]

  # 3) Switch back to Lanczos again (not-todo fast-path) -> archives job2 too.
  res_again = run_lanczos_batch(
      specs, store, target_w=400, target_h=400, fit_mode="pad", check_dns=False
  )
  assert res_again["superseded_batch_jobs"] == 1
  final_state = store.read_json("state/step4_upscale_batch_state.json")
  assert isinstance(final_state["jobs"], list)
  assert not final_state["jobs"]
  assert [j["job_name"] for j in final_state["superseded_jobs"]] == [
      job1_name,
      job2_name,
  ]
