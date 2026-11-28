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
"""Integration tests for FastAPI backend security, validation, and E2E API."""

import datetime
import inspect
import io

from backend.main import AppConfig
from backend.main import AppContext
from backend.main import create_app
from backend.security import SlidingWindowRateLimiter
from backend.sheets_client import extract_spreadsheet_id
from backend.sheets_client import SheetsAccessError
from fastapi.testclient import TestClient
from photosynthesis.gcs_store import GcsRunStore
from photosynthesis.models import MODEL_LANCZOS
from photosynthesis.schema import build_sample_csv
from photosynthesis.taxonomy import FALLBACK_L1_GPC_MAP
from PIL import Image
from tests.test_vertex_runner import FakeBucket
from tests.test_vertex_runner import FakeVertexClient


def _build_test_client(
    rate_limit: int = 180,
    sheets_reader=None,
) -> tuple[TestClient, FakeBucket, FakeVertexClient]:
  bucket = FakeBucket("test-stage-bucket")
  vertex = FakeVertexClient()

  def _store_factory(run_id: str) -> GcsRunStore:
    prefix = f"photosynthesis/runs/{run_id}" if run_id else "photosynthesis"
    return GcsRunStore(bucket=bucket, prefix=prefix)

  cfg = AppConfig(
      project_id="test-proj",
      project_number="123456",
      region="us-central1",
      staging_bucket="gs://test-stage-bucket/photosynthesis",
      service_account_email="runner@test-proj.iam.gserviceaccount.com",
      storage_ttl_days=14,
      check_dns=False,
  )
  ctx = AppContext(
      config=cfg,
      store_factory=_store_factory,
      vertex_client_factory=lambda: vertex,
      sheets_reader=sheets_reader,
      taxonomy_loader=lambda _store: dict(FALLBACK_L1_GPC_MAP),
      rate_limiter=SlidingWindowRateLimiter(
          max_requests=rate_limit, window_seconds=60
      ),
  )
  app = create_app(ctx=ctx)
  return TestClient(app), bucket, vertex


def test_security_headers_and_schema_endpoints():
  client, _, _ = _build_test_client()
  resp = client.get("/api/health")
  assert resp.status_code == 200
  assert resp.headers["X-Frame-Options"] == "DENY"
  assert resp.headers["X-Content-Type-Options"] == "nosniff"
  assert "default-src 'self'" in resp.headers["Content-Security-Policy"]
  assert resp.headers["Cache-Control"] == "no-store"

  schema_resp = client.get("/api/schema")
  assert schema_resp.status_code == 200
  names = [c["name"] for c in schema_resp.json()["columns"]]
  assert "id" in names and "image_link" in names

  sample_resp = client.get("/api/sample-csv")
  assert sample_resp.status_code == 200
  assert "attachment" in sample_resp.headers["Content-Disposition"]
  assert "id,title,google_product_category" in sample_resp.text


def test_rate_limiter_enforces_429():
  client, _, _ = _build_test_client(rate_limit=2)
  assert client.get("/api/schema").status_code == 200
  assert client.get("/api/schema").status_code == 200
  assert client.get("/api/schema").status_code == 429


def test_upload_validation_rejects_bad_extensions_and_ssrf():
  client, _, _ = _build_test_client()
  bad_ext = client.post(
      "/api/runs",
      files={"file": ("malware.exe", b"MZ...", "application/octet-stream")},
  )
  assert bad_ext.status_code == 400

  ssrf_csv = (
      "id,title,image_link\nSKU1,Bad,http://169.254.169.254/latest/meta-data/\n"
  ).encode("utf-8")
  bad_ssrf = client.post(
      "/api/runs",
      files={"file": ("feed.csv", ssrf_csv, "text/csv")},
  )
  assert bad_ssrf.status_code == 422
  codes = [e["code"] for e in bad_ssrf.json()["validation"]["errors"]]
  assert "INVALID_IMAGE_URL" in codes


def test_sheets_url_extraction_and_friendly_error_diagnostics():
  assert (
      extract_spreadsheet_id(
          "https://docs.google.com/spreadsheets/d/1mjROhOm9taZv1s5N7G8ZMC_uEhUs1PkmCcy_syZ7NsY/edit#gid=0"
      )
      == "1mjROhOm9taZv1s5N7G8ZMC_uEhUs1PkmCcy_syZ7NsY"
  )

  def _fake_denied(url, tab_name="", service_account_email=""):
    del url, tab_name
    raise SheetsAccessError(
        code="PERMISSION_DENIED",
        message="Access denied.",
        suggestion=f"Share with {service_account_email}",
        service_account_email=service_account_email,
    )

  client, _, _ = _build_test_client(sheets_reader=_fake_denied)
  resp = client.post(
      "/api/runs",
      data={"sheet_url": "1mjROhOm9taZv1s5N7G8ZMC_uEhUs1PkmCcy_syZ7NsY"},
  )
  assert resp.status_code == 400
  assert resp.json()["detail"]["code"] == "PERMISSION_DENIED"
  assert (
      resp.json()["detail"]["service_account_email"]
      == "runner@test-proj.iam.gserviceaccount.com"
  )


def test_full_end_to_end_api_workflow(monkeypatch):
  dummy_img = Image.new("RGB", (600, 400), (245, 245, 245))
  monkeypatch.setattr(
      "backend.job_runner.probe_urls_concurrent",
      lambda urls, existing_cache=None, check_dns=True, progress_cb=None: {
          u: [600, 400] for u in urls
      },
  )
  monkeypatch.setattr(
      "photosynthesis.vertex_runner.download_pil_rgb",
      lambda url, sess, check_dns=True: dummy_img,
  )
  monkeypatch.setattr(
      "photosynthesis.gcs_store.download_pil_rgb",
      lambda url, sess, check_dns=True: dummy_img,
  )

  client, _, _ = _build_test_client()
  sample_bytes = build_sample_csv().encode("utf-8")
  create_resp = client.post(
      "/api/runs",
      files={"file": ("sample.csv", sample_bytes, "text/csv")},
      data={
          "target_size": "1500x1500",
          "fit_mode": "pad",
          "upscale_model": MODEL_LANCZOS,
          "auto_probe": "true",
      },
  )
  assert create_resp.status_code == 201
  run_id = create_resp.json()["run"]["run_id"]
  assert create_resp.json()["run"]["probed"] is True
  assert create_resp.json()["run"]["gaps"]["upscale_candidates"] >= 1

  # Preflight check works.
  pf = client.post(f"/api/runs/{run_id}/preflight")
  assert pf.status_code == 200
  assert pf.json()["models"][MODEL_LANCZOS]["ok"] is True

  # Run Lanczos upscale pilot.
  pilot_resp = client.post(
      f"/api/runs/{run_id}/pilot",
      json={"step": "upscale", "model": MODEL_LANCZOS, "count": 2},
  )
  assert pilot_resp.status_code == 200
  assert pilot_resp.json()["result"]["ok_count"] >= 1

  # Batch without confirm=true is rejected.
  unconfirmed = client.post(
      f"/api/runs/{run_id}/batch",
      json={"step": "upscale", "confirm": False, "async_job": False},
  )
  assert unconfirmed.status_code == 400

  # Confirmed batch succeeds.
  confirmed = client.post(
      f"/api/runs/{run_id}/batch",
      json={"step": "upscale", "confirm": True, "async_job": False},
  )
  assert confirmed.status_code == 200

  # Export ZIP + CSV manifest.
  exp = client.post(
      f"/api/runs/{run_id}/export",
      json={"build_zips": True, "async_job": False},
  )
  assert exp.status_code == 200
  summary = exp.json()["result"]
  assert summary["zips"]["zip_parts"] >= 1
  zip_rel = summary["zips"]["zip_files"][0]["rel_path"]
  manifest_rel = summary["manifest"]["rel_path"]

  # Download allowed artifacts.
  z_dl = client.get(f"/api/runs/{run_id}/artifact/{zip_rel}")
  assert z_dl.status_code == 200
  assert "attachment" in z_dl.headers["Content-Disposition"]

  m_dl = client.get(f"/api/runs/{run_id}/artifact/{manifest_rel}")
  assert m_dl.status_code == 200
  assert "archive_image_path" in m_dl.text

  # Block disallowed / traversal artifact downloads.
  blocked = client.get(f"/api/runs/{run_id}/artifact/state/run_meta.json")
  assert blocked.status_code == 403
  bad_id = client.get("/api/runs/bad!id/status")
  assert bad_id.status_code == 400


def test_progress_endpoint_cache_control_and_sync_threadpool_routes(
    monkeypatch,
):
  """Verifies /progress headers, pilot inclusion, and sync POST routes."""
  dummy_img = Image.new("RGB", (600, 400), (245, 245, 245))
  monkeypatch.setattr(
      "backend.job_runner.probe_urls_concurrent",
      lambda urls, existing_cache=None, check_dns=True, progress_cb=None: {
          u: [600, 400] for u in urls
      },
  )
  monkeypatch.setattr(
      "photosynthesis.vertex_runner.download_pil_rgb",
      lambda url, sess, check_dns=True: dummy_img,
  )

  client, _, _ = _build_test_client()

  # Verify long-running POST endpoints are synchronous defs (threadpool).
  post_routes = {
      r.path: r.endpoint
      for r in client.app.routes
      if hasattr(r, "methods") and "POST" in (r.methods or set())
  }
  for path in (
      "/api/runs",
      "/api/runs/{run_id}/pilot",
      "/api/runs/{run_id}/export",
  ):
    endpoint = post_routes[path]
    assert not inspect.iscoroutinefunction(endpoint), (
        f"POST {path} must be a synchronous def so GET /progress is never"
        " blocked"
    )

  create_resp = client.post(
      "/api/runs",
      files={
          "file": (
              "sample.csv",
              build_sample_csv().encode("utf-8"),
              "text/csv",
          )
      },
      data={"upscale_model": MODEL_LANCZOS, "auto_probe": "true"},
  )
  assert create_resp.status_code == 201
  run_id = create_resp.json()["run"]["run_id"]

  # Run pilot so pilot_upscale.json exists.
  pilot_resp = client.post(
      f"/api/runs/{run_id}/pilot",
      json={"step": "upscale", "model": MODEL_LANCZOS, "count": 1},
  )
  assert pilot_resp.status_code == 200

  # Default /progress excludes pilot payloads and sets Cache-Control: no-store.
  prog = client.get(f"/api/runs/{run_id}/progress")
  assert prog.status_code == 200
  assert prog.headers["Cache-Control"] == "no-store"
  prog_body = prog.json()
  assert prog_body["run_id"] == run_id
  assert prog_body["probed"]
  assert prog_body["worker_status"]["step"] == "pilot_upscale"
  assert prog_body["worker_status"]["status"] == "completed"
  assert "pilot_upscale" not in prog_body

  # include_pilot=1 includes pilot payloads.
  prog_pilot = client.get(f"/api/runs/{run_id}/progress?include_pilot=1")
  assert prog_pilot.status_code == 200
  assert prog_pilot.headers["Cache-Control"] == "no-store"
  assert prog_pilot.json()["pilot_upscale"]["ok_count"] >= 1

  # /status also sets Cache-Control: no-store and returns enriched stages.
  st = client.get(f"/api/runs/{run_id}/status")
  assert st.status_code == 200
  assert st.headers["Cache-Control"] == "no-store"
  assert st.json()["summary"]["upscale_batch"]["stage"] == "not_submitted"


def test_batch_submission_persists_vertex_console_urls_in_worker_status(
    monkeypatch,
):
  """Verifies batch dispatch records Vertex AI Cloud Console links."""
  dummy_img = Image.new("RGB", (600, 400), (245, 245, 245))
  monkeypatch.setattr(
      "backend.job_runner.probe_urls_concurrent",
      lambda urls, existing_cache=None, check_dns=True, progress_cb=None: {
          u: [600, 400] for u in urls
      },
  )
  monkeypatch.setattr(
      "photosynthesis.vertex_runner.download_pil_rgb",
      lambda url, sess, check_dns=True: dummy_img,
  )
  monkeypatch.setattr(
      "photosynthesis.gcs_store.download_pil_rgb",
      lambda url, sess, check_dns=True: dummy_img,
  )

  client, _, _ = _build_test_client()
  create_resp = client.post(
      "/api/runs",
      files={
          "file": (
              "sample.csv",
              build_sample_csv().encode("utf-8"),
              "text/csv",
          )
      },
      data={"auto_probe": "true"},
  )
  assert create_resp.status_code == 201
  run_id = create_resp.json()["run"]["run_id"]

  batch_resp = client.post(
      f"/api/runs/{run_id}/batch",
      json={"step": "upscale", "confirm": True, "async_job": False},
  )
  assert batch_resp.status_code == 200
  assert "console_url" in batch_resp.json()

  prog = client.get(f"/api/runs/{run_id}/progress")
  assert prog.status_code == 200
  ws = prog.json()["worker_status"]
  assert ws["status"] == "completed"
  assert len(ws["batch_console_urls"]) == 1
  assert ws["batch_console_urls"][0]["console_url"] == (
      "https://console.cloud.google.com/vertex-ai/locations/global/"
      "batch-predictions/1?project=test-proj"
  )


def test_per_step_batch_persistence_hydration_and_status_preserves_manifest(
    monkeypatch,
):
  """Verifies per-step batch state hydration, manifest preservation, and staleness."""
  dummy_img = Image.new("RGB", (600, 400), (245, 245, 245))
  monkeypatch.setattr(
      "backend.job_runner.probe_urls_concurrent",
      lambda urls, existing_cache=None, check_dns=True, progress_cb=None: {
          u: [600, 400] for u in urls
      },
  )
  monkeypatch.setattr(
      "photosynthesis.vertex_runner.download_pil_rgb",
      lambda url, sess, check_dns=True: dummy_img,
  )
  monkeypatch.setattr(
      "photosynthesis.gcs_store.download_pil_rgb",
      lambda url, sess, check_dns=True: dummy_img,
  )

  client, bucket, vertex = _build_test_client()
  vertex.batches.get = lambda name: type(
      "_BatchJob",
      (),
      {
          "name": name,
          "state": "JOB_STATE_RUNNING",
          "completion_stats": None,
          "output_info": None,
          "error": None,
      },
  )()

  create_resp = client.post(
      "/api/runs",
      files={
          "file": (
              "sample.csv",
              build_sample_csv().encode("utf-8"),
              "text/csv",
          )
      },
      data={"auto_probe": "true"},
  )
  assert create_resp.status_code == 201
  run_id = create_resp.json()["run"]["run_id"]

  # Submit Step 2B upscale batch and Step 3B generate batch back-to-back.
  up_resp = client.post(
      f"/api/runs/{run_id}/batch",
      json={"step": "upscale", "confirm": True, "async_job": False},
  )
  assert up_resp.status_code == 200
  gen_resp = client.post(
      f"/api/runs/{run_id}/batch",
      json={"step": "generate", "confirm": True, "async_job": False},
  )
  assert gen_resp.status_code == 200

  # Verify per-step GCS files are distinct and hydrated by GET /api/runs/{id}.
  run_detail = client.get(f"/api/runs/{run_id}")
  assert run_detail.status_code == 200
  detail_json = run_detail.json()
  assert detail_json["batch_workers"]["upscale"]["step"] == "submit_upscale"
  assert detail_json["batch_workers"]["generate"]["step"] == "submit_generate"
  assert (
      detail_json["upscale_batch_jobs"]["jobs"][0]["console_url"]
      == "https://console.cloud.google.com/vertex-ai/locations/global/"
      "batch-predictions/1?project=test-proj"
  )
  assert (
      detail_json["generate_batch_jobs"]["jobs"][0]["console_url"]
      == "https://console.cloud.google.com/vertex-ai/locations/global/"
      "batch-predictions/2?project=test-proj"
  )

  # Seed an already-exported manifest + zip summary in export_summary.json,
  # then hit GET /status and verify manifest/zips/counts are preserved.
  store = GcsRunStore(bucket=bucket, prefix=f"photosynthesis/runs/{run_id}")
  store.write_json(
      "state/export_summary.json",
      {
          "any_running": True,
          "counts": {
              "main_upscaled_ok": 2,
              "additional_ok": 1,
              "lifestyle_ok": 1,
              "total_ok": 4,
              "total_failed": 0,
          },
          "zips": {
              "zipped_images": 4,
              "zip_parts": 1,
              "zip_files": [{
                  "filename": "images_part_001_of_001.zip",
                  "rel_path": "zips/images_part_001_of_001.zip",
                  "image_count": 4,
                  "size_bytes": 1024,
              }],
          },
          "manifest": {
              "rel_path": "deliverables/image_manifest_and_cost_report.csv",
              "row_count": 4,
              "total_cost_usd": 0.42,
          },
          "total_cost_usd": 0.42,
      },
  )

  st_resp = client.get(f"/api/runs/{run_id}/status")
  assert st_resp.status_code == 200
  st_summary = st_resp.json()["summary"]
  assert st_summary["upscale_batch"]["stage"] == "running"
  assert st_summary["generate_batch"]["stage"] == "running"
  assert st_summary["manifest"]["row_count"] == 4
  assert st_summary["zips"]["zip_parts"] == 1
  assert st_summary["counts"]["main_upscaled_ok"] == 2
  # Updated summary is persisted in GCS for refresh recovery.
  persisted = store.read_json("state/export_summary.json")
  assert persisted["upscale_batch"]["stage"] == "running"
  assert persisted["manifest"]["row_count"] == 4

  # Stale active worker (>15 min old) is annotated with is_stale=True.
  old_iso = (
      datetime.datetime.now(datetime.timezone.utc)
      - datetime.timedelta(minutes=22)
  ).isoformat()
  store.write_json(
      "state/batch_status_upscale.json",
      {
          "step": "submit_upscale",
          "status": "running",
          "phase": "staging_sources",
          "started_at": old_iso,
          "updated_at": old_iso,
      },
  )
  prog_stale = client.get(f"/api/runs/{run_id}/progress").json()
  assert prog_stale["batch_workers"]["upscale"]["is_stale"]
  assert prog_stale["batch_workers"]["upscale"]["stale_minutes"] >= 22
