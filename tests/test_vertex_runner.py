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
"""Unit tests for GCS store, gap sizing, pilot QA, and Vertex AI Batch logic."""

import io
import json
from types import SimpleNamespace

from photosynthesis.gcs_store import GcsRunStore
from photosynthesis.gcs_store import parse_gcs_uri
from photosynthesis.gcs_store import validate_rel_path
from photosynthesis.models import CatalogItem
from photosynthesis.models import MODEL_FLASH_IMAGE
from photosynthesis.models import MODEL_LANCZOS
from photosynthesis.vertex_runner import build_and_submit_vertex_batch
from photosynthesis.vertex_runner import build_generation_task_specs
from photosynthesis.vertex_runner import build_upscale_task_specs
from photosynthesis.vertex_runner import compute_catalog_gaps
from photosynthesis.vertex_runner import preflight_check_models
from photosynthesis.vertex_runner import run_upscale_pilot
from PIL import Image
import pytest


class FakeBlob:
  """In-memory stand-in for google.cloud.storage.Blob."""

  def __init__(self, store_dict: dict[str, bytes], name: str):
    self._store = store_dict
    self.name = name

  def exists(self) -> bool:
    return self.name in self._store

  def upload_from_string(self, data, content_type: str = "") -> None:
    del content_type
    self._store[self.name] = (
        data.encode("utf-8") if isinstance(data, str) else bytes(data)
    )

  def download_as_bytes(self) -> bytes:
    return self._store[self.name]

  def download_as_text(self, encoding: str = "utf-8") -> str:
    return self._store[self.name].decode(encoding)


class FakeBucket:
  """In-memory stand-in for google.cloud.storage.Bucket."""

  def __init__(self, name: str = "test-bucket"):
    self.name = name
    self.objects: dict[str, bytes] = {}
    self.iam_bindings: list[dict[str, object]] = []

  def blob(self, key: str) -> FakeBlob:
    return FakeBlob(self.objects, key)

  def list_blobs(self, prefix: str = "") -> list[FakeBlob]:
    return [
        FakeBlob(self.objects, k)
        for k in sorted(self.objects)
        if k.startswith(prefix)
    ]

  def get_iam_policy(self, requested_policy_version: int = 3):
    del requested_policy_version
    return SimpleNamespace(bindings=self.iam_bindings)


class FakeVertexClient:
  """Mock Vertex AI google-genai client recording online and batch calls."""

  def __init__(self):
    self.online_models_called: list[str] = []
    self.created_batches: list[dict[str, object]] = []
    self.models = SimpleNamespace(generate_content=self._generate_content)
    self.batches = SimpleNamespace(create=self._create_batch)

  def _generate_content(self, model: str, contents, config=None):
    del contents, config
    self.online_models_called.append(model)
    buf = io.BytesIO()
    Image.new("RGB", (512, 512), (240, 240, 240)).save(buf, format="PNG")
    part = SimpleNamespace(
        inline_data=SimpleNamespace(data=buf.getvalue(), mime_type="image/png")
    )
    return SimpleNamespace(
        candidates=[
            SimpleNamespace(
                content=SimpleNamespace(parts=[part]), finish_reason="STOP"
            )
        ],
        usage_metadata={
            "prompt_token_count": 1200,
            "candidates_tokens_details": [
                {"modality": "IMAGE", "token_count": 1680}
            ],
        },
    )

  def _create_batch(self, model: str, src, config):
    job_id = len(self.created_batches) + 1
    self.created_batches.append({"model": model, "src": src, "config": config})
    return SimpleNamespace(
        name=f"projects/test/locations/global/batchPredictionJobs/{job_id}",
        state="JOB_STATE_PENDING",
    )


def test_parse_gcs_uri_and_path_traversal_guard():
  assert parse_gcs_uri("gs://my-bucket/work/sub/") == ("my-bucket", "work/sub")
  assert parse_gcs_uri("my-bucket") == ("my-bucket", "photosynthesis")
  assert validate_rel_path("state/run_meta.json") == "state/run_meta.json"
  with pytest.raises(ValueError):
    validate_rel_path("../etc/passwd")
  with pytest.raises(ValueError):
    validate_rel_path("/abs/path.json")


def test_vertex_service_agent_iam_check():
  bucket = FakeBucket("stage-bkt")
  store = GcsRunStore(bucket=bucket, prefix="runs/r1")
  miss = store.check_vertex_service_agent_iam(project_number="12345")
  assert miss["checked"] is True
  assert miss["ok"] is False
  assert "12345@gcp-sa-aiplatform" in miss["remediation"]

  bucket.iam_bindings = [{
      "role": "roles/storage.objectUser",
      "members": [
          "serviceAccount:service-12345@gcp-sa-aiplatform.iam.gserviceaccount.com"
      ],
  }]
  ok = store.check_vertex_service_agent_iam(project_number="12345")
  assert ok["ok"] is True


def test_compute_catalog_gaps_respects_exclusions_and_500px_risk():
  items = [
      CatalogItem(
          id="SKU1",
          title="Small Hero",
          image_link="https://cdn.example.com/1.jpg",
          additional_image_urls=[],
          lifestyle_image_link="",
      ),
      CatalogItem(
          id="SKU2",
          title="Excluded Main But Needs Lifestyle",
          image_link="https://cdn.example.com/2.jpg",
          exclude_main=True,
          additional_image_urls=["https://cdn.example.com/2a.jpg"],
      ),
      CatalogItem(
          id="SKU3",
          title="Already Compliant",
          image_link="https://cdn.example.com/3.jpg",
          additional_image_urls=[
              "https://cdn.example.com/3a.jpg",
              "https://cdn.example.com/3b.jpg",
              "https://cdn.example.com/3c.jpg",
          ],
          lifestyle_image_link="https://cdn.example.com/3l.jpg",
      ),
  ]
  dims = {
      "https://cdn.example.com/1.jpg": [400, 400],
      "https://cdn.example.com/2.jpg": [800, 800],
      "https://cdn.example.com/3.jpg": [2000, 2000],
  }
  gaps = compute_catalog_gaps(items, dims, target_w=1500, target_h=1500)
  assert gaps["at_risk_500_skus"] == 1
  assert gaps["upscale_candidates"] == 1
  assert gaps["lifestyle_candidates"] == 2
  # SKU1 needs 3 - 1(lifestyle reuse) = 2; SKU2 needs 2 - 1(lifestyle reuse) = 1.
  assert gaps["total_net_additional_images"] == 3
  assert items[0].at_risk_500 is True
  assert items[1].needs_upscale is False


def test_preflight_checks_actually_selected_models():
  client = FakeVertexClient()
  res = preflight_check_models(client, [MODEL_LANCZOS, MODEL_FLASH_IMAGE])
  assert res[MODEL_LANCZOS]["ok"] is True
  assert res[MODEL_FLASH_IMAGE]["ok"] is True
  assert client.online_models_called == [MODEL_FLASH_IMAGE]


def test_pilot_reuse_and_retry_failed_only_preserves_ok_tasks(monkeypatch):
  bucket = FakeBucket("stage-bkt")
  store = GcsRunStore(bucket=bucket, prefix="runs/r1")
  client = FakeVertexClient()

  dummy_img = Image.new("RGB", (600, 400), (255, 255, 255))
  monkeypatch.setattr(
      "photosynthesis.vertex_runner.download_pil_rgb",
      lambda url, sess, check_dns=True: dummy_img,
  )
  monkeypatch.setattr(
      "photosynthesis.gcs_store.download_pil_rgb",
      lambda url, sess, check_dns=True: dummy_img,
  )

  items = [
      CatalogItem(
          id="SKU1",
          title="Item 1",
          image_link="https://cdn.example.com/1.jpg",
          src_dims=[600, 400],
          needs_upscale=True,
      ),
      CatalogItem(
          id="SKU2",
          title="Item 2",
          image_link="https://cdn.example.com/2.jpg",
          src_dims=[600, 400],
          needs_upscale=True,
      ),
      CatalogItem(
          id="SKU3",
          title="Item 3",
          image_link="https://cdn.example.com/3.jpg",
          src_dims=[600, 400],
          needs_upscale=True,
      ),
  ]

  # Pilot runs on SKU1 and saves reusable record to GCS.
  pilot_res = run_upscale_pilot(
      items,
      store,
      client,
      model_name=MODEL_FLASH_IMAGE,
      target_w=1500,
      target_h=1500,
      fit_mode="pad",
      pilot_count=1,
      check_dns=False,
  )
  assert pilot_res["ok_count"] == 1

  # Batch submission reuses SKU1 and only submits SKU2 + SKU3.
  specs = build_upscale_task_specs(items, 1500, 1500)
  sub1 = build_and_submit_vertex_batch(
      step_tag="step4_upscale",
      model_name=MODEL_FLASH_IMAGE,
      task_specs=specs,
      vertex_client=client,
      store=store,
      target_w=1500,
      target_h=1500,
      fit_mode="pad",
      check_dns=False,
  )
  assert sub1["reused_count"] == 1
  assert sub1["submitted_count"] == 2

  # Simulate SKU2 succeeded in batch while SKU3 failed.
  store.upsert_results_jsonl(
      "step4_upscale",
      [
          {
              "task_key": "SKU2::main_upscale",
              "id": "SKU2",
              "status": "ok",
              "model": MODEL_FLASH_IMAGE,
              "target_w": 1500,
              "target_h": 1500,
              "fit_mode": "pad",
              "gcs_path": (
                  "gs://stage-bkt/runs/r1/final_images/main_upscaled/SKU2.jpg"
              ),
              "rel_subpath": "main_upscaled/SKU2_1500x1500.jpg",
          },
          {
              "task_key": "SKU3::main_upscale",
              "id": "SKU3",
              "status": "error: no_inline_image_in_response",
              "model": MODEL_FLASH_IMAGE,
              "target_w": 1500,
              "target_h": 1500,
              "fit_mode": "pad",
              "gcs_path": "",
              "rel_subpath": "main_upscaled/SKU3_1500x1500.jpg",
          },
      ],
  )

  # retry_failed_only=True MUST skip SKU1 and SKU2 and ONLY submit SKU3.
  sub2 = build_and_submit_vertex_batch(
      step_tag="step4_upscale",
      model_name=MODEL_FLASH_IMAGE,
      task_specs=specs,
      vertex_client=client,
      store=store,
      target_w=1500,
      target_h=1500,
      fit_mode="pad",
      retry_failed_only=True,
      check_dns=False,
  )
  assert sub2["reused_count"] == 2
  assert sub2["submitted_count"] == 1
  assert len(sub2["state"]["jobs"]) == 2
  assert sub2["state"]["jobs"][1]["is_retry"] is True


def test_build_generation_task_specs_reuses_lifestyle_slot():
  items = [
      CatalogItem(
          id="SKU1",
          title="Desk Lamp",
          image_link="https://cdn.example.com/1.jpg",
          src_dims=[1000, 1000],
          additional_image_urls=[],
          lifestyle_image_link="",
          needs_lifestyle=True,
          missing_add_count=2,
      )
  ]
  specs = build_generation_task_specs(items, 1500, 1500)
  keys = [s["task_key"] for s in specs]
  assert keys == ["SKU1::lifestyle", "SKU1::additional_1", "SKU1::additional_2"]
  # Verify JSONL serialization shape is clean.
  assert json.dumps(specs)
