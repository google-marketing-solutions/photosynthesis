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
"""Unit tests for GCS store, gap sizing, pilot QA, and Batch submission."""

import io
import json
from types import SimpleNamespace

from google.api_core import exceptions as api_exceptions
from photosynthesis.gcs_store import GcsRunStore
from photosynthesis.gcs_store import parse_gcs_uri
from photosynthesis.gcs_store import validate_rel_path
from photosynthesis.models import CatalogItem
from photosynthesis.models import MODEL_FLASH_IMAGE
from photosynthesis.models import MODEL_FLASH_LITE
from photosynthesis.models import MODEL_LANCZOS
from photosynthesis.models import short_sha
from photosynthesis.prompts import get_default_prompt_config
from photosynthesis.vertex_runner import build_and_submit_vertex_batch
from photosynthesis.vertex_runner import build_generation_task_specs
from photosynthesis.vertex_runner import build_upscale_task_specs
from photosynthesis.vertex_runner import compute_catalog_gaps
from photosynthesis.vertex_runner import preflight_check_models
from photosynthesis.vertex_runner import run_generation_pilot
from photosynthesis.vertex_runner import run_lanczos_batch
from photosynthesis.vertex_runner import run_upscale_pilot
from PIL import Image
from PIL import IptcImagePlugin
from PIL import PngImagePlugin
import pytest


_FAKE_GEMINI_XMP = (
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


class FakeBlob:
  """In-memory stand-in for google.cloud.storage.Blob."""

  def __init__(
      self,
      store_dict: dict[str, bytes],
      name: str,
      generations: dict[str, int] | None = None,
      next_generation: list[int] | None = None,
  ):
    self._store = store_dict
    self.name = name
    self._generations = generations if generations is not None else {}
    self._next_generation = (
        next_generation if next_generation is not None else [1]
    )
    self.generation: int | None = None

  def exists(self) -> bool:
    return self.name in self._store

  def _current_generation(self) -> int:
    if self.name not in self._store:
      return 0
    return self._generations.get(self.name, 1)

  def reload(self) -> None:
    """Refreshes cached generation metadata from the in-memory store."""
    if self.name not in self._store:
      raise api_exceptions.NotFound(f"No such object: {self.name}")
    self.generation = self._current_generation()

  def upload_from_string(
      self,
      data: str | bytes,
      content_type: str = "",
      if_generation_match: int | None = None,
  ) -> None:
    """Writes bytes to the in-memory store with optional CAS generation check."""
    del content_type
    current_gen = self._current_generation()
    if if_generation_match is not None and current_gen != if_generation_match:
      raise api_exceptions.PreconditionFailed(
          f"Generation mismatch for {self.name}: expected"
          f" {if_generation_match}, actual {current_gen}"
      )
    self._store[self.name] = (
        data.encode("utf-8") if isinstance(data, str) else bytes(data)
    )
    new_gen = max(self._next_generation[0], current_gen + 1)
    self._next_generation[0] = new_gen + 1
    self._generations[self.name] = new_gen
    self.generation = new_gen

  def download_as_bytes(self, if_generation_match: int | None = None) -> bytes:
    """Reads bytes and populates cached generation metadata."""
    if self.name not in self._store:
      raise api_exceptions.NotFound(f"No such object: {self.name}")
    current_gen = self._current_generation()
    if if_generation_match is not None and current_gen != if_generation_match:
      raise api_exceptions.PreconditionFailed(
          f"Generation mismatch for {self.name}: expected"
          f" {if_generation_match}, actual {current_gen}"
      )
    self.generation = current_gen
    return self._store[self.name]

  def download_as_text(
      self,
      encoding: str = "utf-8",
      if_generation_match: int | None = None,
  ) -> str:
    """Reads UTF-8 text and populates cached generation metadata."""
    return self.download_as_bytes(
        if_generation_match=if_generation_match
    ).decode(encoding)


class FakeBucket:
  """In-memory stand-in for google.cloud.storage.Bucket."""

  def __init__(self, name: str = "test-bucket"):
    self.name = name
    self.objects: dict[str, bytes] = {}
    self.generations: dict[str, int] = {}
    self._next_generation: list[int] = [1]
    self.iam_bindings: list[dict[str, object]] = []

  def blob(self, key: str) -> FakeBlob:
    return FakeBlob(
        self.objects,
        key,
        generations=self.generations,
        next_generation=self._next_generation,
    )

  def list_blobs(self, prefix: str = "") -> list[FakeBlob]:
    return [
        FakeBlob(
            self.objects,
            k,
            generations=self.generations,
            next_generation=self._next_generation,
        )
        for k in sorted(self.objects)
        if k.startswith(prefix)
    ]

  def get_iam_policy(
      self, requested_policy_version: int = 3
  ) -> SimpleNamespace:
    del requested_policy_version
    return SimpleNamespace(bindings=self.iam_bindings)


class FakeVertexClient:
  """Mock Gemini Platform google-genai client for online and batch calls."""

  def __init__(self):
    self.online_models_called: list[str] = []
    self.created_batches: list[dict[str, object]] = []
    self.models = SimpleNamespace(generate_content=self._generate_content)
    self.batches = SimpleNamespace(create=self._create_batch)

  def _generate_content(self, model: str, contents, config=None):
    """Returns a fake Gemini PNG response containing IPTC/XMP metadata."""
    del contents, config
    self.online_models_called.append(model)
    pnginfo = PngImagePlugin.PngInfo()
    pnginfo.add_itxt("XML:com.adobe.xmp", _FAKE_GEMINI_XMP.decode("utf-8"))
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
    buf = io.BytesIO()
    Image.new("RGB", (512, 512), (240, 240, 240)).save(
        buf, format="PNG", pnginfo=pnginfo
    )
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


def test_gcs_run_store_generation_checked_json_write_and_conflict(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
  """Verifies generation-checked JSON reads, CAS writes, and 412 conflicts."""
  bucket = FakeBucket("stage-bkt")
  store = GcsRunStore(bucket=bucket, prefix="runs/r-cas")

  missing_payload, missing_gen = store.read_json_with_generation(
      "state/worker_status.json", default={}
  )
  assert isinstance(missing_payload, dict)
  assert not missing_payload
  assert missing_gen is None

  store.write_json("state/worker_status.json", {"status": "queued"})
  payload, gen1 = store.read_json_with_generation("state/worker_status.json")
  assert payload == {"status": "queued"}
  assert isinstance(gen1, int)

  recorded_match_args: list[int | None] = []
  orig_blob = bucket.blob

  def _recording_blob(key: str) -> FakeBlob:
    blob = orig_blob(key)
    orig_upload = blob.upload_from_string

    def _spy_upload(
        data: str | bytes,
        content_type: str = "",
        if_generation_match: int | None = None,
    ) -> None:
      recorded_match_args.append(if_generation_match)
      orig_upload(
          data,
          content_type=content_type,
          if_generation_match=if_generation_match,
      )

    monkeypatch.setattr(blob, "upload_from_string", _spy_upload)
    return blob

  monkeypatch.setattr(bucket, "blob", _recording_blob)

  assert store.write_json_if_generation_match(
      "state/worker_status.json",
      {"status": "running"},
      generation=gen1,
  )
  assert recorded_match_args == [gen1]

  updated_payload, gen2 = store.read_json_with_generation(
      "state/worker_status.json"
  )
  assert updated_payload == {"status": "running"}
  assert isinstance(gen2, int)
  assert gen2 > gen1

  assert not store.write_json_if_generation_match(
      "state/worker_status.json",
      {"status": "failed"},
      generation=gen1,
  )
  assert recorded_match_args == [gen1, gen1]
  assert store.read_json("state/worker_status.json") == {"status": "running"}


def test_gcs_run_store_read_json_with_generation_reloads_when_header_missing() -> (
    None
):
  """Verifies read_json_with_generation reloads and re-reads if header absent."""

  class _HeaderlessDownloadBlob:
    """Fake blob whose download leaves generation None until reload()."""

    def __init__(self, body: str, generation: int):
      self._body = body
      self._server_generation = generation
      self.generation: int | None = None
      self.reload_calls = 0
      self.download_match_args: list[int | None] = []

    def reload(self) -> None:
      """Populates blob.generation from server state."""
      self.reload_calls += 1
      self.generation = self._server_generation

    def download_as_text(
        self,
        encoding: str = "utf-8",
        if_generation_match: int | None = None,
    ) -> str:
      """Returns the body while enforcing optional generation preconditions."""
      del encoding
      self.download_match_args.append(if_generation_match)
      if (
          if_generation_match is not None
          and if_generation_match != self._server_generation
      ):
        raise api_exceptions.PreconditionFailed("generation mismatch")
      return self._body

  shared_blob = _HeaderlessDownloadBlob('{"status": "queued"}', generation=42)
  bucket = SimpleNamespace(name="stage-bkt", blob=lambda key: shared_blob)
  store = GcsRunStore(bucket=bucket, prefix="runs/r-reload")

  payload, generation = store.read_json_with_generation(
      "state/worker_status.json"
  )
  assert payload == {"status": "queued"}
  assert generation == 42
  assert shared_blob.reload_calls == 1
  assert shared_blob.download_match_args == [None, 42]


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
  # Verify pilot resized JPEG retains Gemini IPTC/XMP provenance tags.
  with Image.open(
      io.BytesIO(
          store.read_bytes("final_images/main_upscaled/SKU1_1500x1500.jpg")
      )
  ) as pilot_out_im:
    assert pilot_out_im.size == (1500, 1500)
    assert pilot_out_im.info.get("xmp") == _FAKE_GEMINI_XMP
    assert IptcImagePlugin.getiptcinfo(pilot_out_im) == {
        (2, 110): b"Made with Google AI"
    }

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


def test_pilot_upscale_emits_progress_and_persists_incrementally(monkeypatch):
  """Verifies pilot upscaling emits per-SKU progress and incremental JSON."""
  bucket = FakeBucket("stage-bkt")
  store = GcsRunStore(bucket=bucket, prefix="runs/r-pilot-up")
  client = FakeVertexClient()
  dummy_img = Image.new("RGB", (500, 500), (245, 245, 245))
  monkeypatch.setattr(
      "photosynthesis.vertex_runner.download_pil_rgb",
      lambda url, sess, check_dns=True: dummy_img,
  )

  items = [
      CatalogItem(
          id="SKU10",
          title="Coffee Grinder",
          image_link="https://cdn.example.com/10.jpg",
          src_dims=[500, 500],
          needs_upscale=True,
      ),
      CatalogItem(
          id="SKU11",
          title="Espresso Machine",
          image_link="https://cdn.example.com/11.jpg",
          src_dims=[500, 500],
          needs_upscale=True,
      ),
  ]

  events: list[dict[str, object]] = []
  persisted_counts: list[int] = []

  def _on_result(unused_entry: dict[str, object]) -> None:
    del unused_entry
    snap = store.read_json("state/pilot_upscale.json")
    assert snap is not None
    persisted_counts.append(len(snap["results"]))

  res = run_upscale_pilot(
      items,
      store,
      client,
      model_name=MODEL_LANCZOS,
      target_w=1500,
      target_h=1500,
      pilot_count=2,
      check_dns=False,
      progress_cb=events.append,
      on_result_cb=_on_result,
      pilot_write_throttle_sec=0.0,
  )
  assert res["ok_count"] == 2
  assert persisted_counts == [1, 2]
  assert any("Upscaling 1/2: SKU SKU10" in str(e["message"]) for e in events)
  assert any("Upscaling 2/2: SKU SKU11" in str(e["message"]) for e in events)
  first_item = events[0]["current_item"]
  assert isinstance(first_item, dict)
  assert first_item["sku_id"] == "SKU10"
  assert first_item["asset_label"] == "Main image"


def test_pilot_generate_precomputes_tasks_and_persists_incrementally(
    monkeypatch,
):
  """Verifies pilot generation precomputes total tasks and persists live."""
  bucket = FakeBucket("stage-bkt")
  store = GcsRunStore(bucket=bucket, prefix="runs/r-pilot-gen")
  client = FakeVertexClient()
  dummy_img = Image.new("RGB", (800, 800), (240, 240, 240))
  monkeypatch.setattr(
      "photosynthesis.vertex_runner.download_pil_rgb",
      lambda url, sess, check_dns=True: dummy_img,
  )

  items = [
      CatalogItem(
          id="SKU20",
          title="Example 4K Smart TV",
          image_link="https://cdn.example.com/20.jpg",
          src_dims=[800, 800],
          needs_lifestyle=True,
          missing_add_count=2,
      ),
      CatalogItem(
          id="SKU21",
          title="Bar Stool",
          image_link="https://cdn.example.com/21.jpg",
          src_dims=[800, 800],
          needs_lifestyle=True,
          missing_add_count=0,
      ),
  ]

  events: list[dict[str, object]] = []
  asset_snapshots: list[int] = []

  def _on_result(unused_sku_entry: dict[str, object]) -> None:
    del unused_sku_entry
    snap = store.read_json("state/pilot_generate.json")
    assert snap is not None
    asset_snapshots.append(
        sum(len(entry.get("assets") or []) for entry in snap["results"])
    )

  res = run_generation_pilot(
      items,
      store,
      client,
      model_name=MODEL_FLASH_IMAGE,
      target_w=1500,
      target_h=1500,
      pilot_count=2,
      check_dns=False,
      progress_cb=events.append,
      on_result_cb=_on_result,
      pilot_write_throttle_sec=0.0,
  )
  assert res["ok_assets"] == 3
  assert asset_snapshots == [1, 2, 3]
  assert all(e["total"] == 3 for e in events)
  assert any(
      "Generating 1/3: SKU SKU20 — Lifestyle scene" in str(e["message"])
      for e in events
  )
  assert any(
      "Generating 2/3: SKU SKU20 — Additional studio 1" in str(e["message"])
      for e in events
  )
  # Verify generated lifestyle JPEG retains Gemini IPTC/XMP metadata.
  with Image.open(
      io.BytesIO(
          store.read_bytes(
              "final_images/lifestyle/SKU20_lifestyle_1500x1500.jpg"
          )
      )
  ) as gen_out_im:
    assert gen_out_im.size == (1500, 1500)
    assert gen_out_im.info.get("xmp") == _FAKE_GEMINI_XMP
    assert IptcImagePlugin.getiptcinfo(gen_out_im) == {
        (2, 110): b"Made with Google AI"
    }


def test_vertex_batch_and_lanczos_emit_progress_phases(monkeypatch):
  """Verifies batch submission and Lanczos emit ordered phase events."""
  bucket = FakeBucket("stage-bkt")
  store = GcsRunStore(bucket=bucket, prefix="runs/r-batch-prog")
  client = FakeVertexClient()
  dummy_img = Image.new("RGB", (600, 600), (235, 235, 235))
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
          id="SKU30",
          title="Mixer",
          image_link="https://cdn.example.com/30.jpg",
          src_dims=[600, 600],
          needs_upscale=True,
      ),
      CatalogItem(
          id="SKU31",
          title="Blender",
          image_link="https://cdn.example.com/31.jpg",
          src_dims=[600, 600],
          needs_upscale=True,
      ),
  ]
  specs = build_upscale_task_specs(items, 1500, 1500)

  batch_events: list[dict[str, object]] = []
  build_and_submit_vertex_batch(
      step_tag="step4_upscale",
      model_name=MODEL_FLASH_IMAGE,
      task_specs=specs,
      vertex_client=client,
      store=store,
      target_w=1500,
      target_h=1500,
      check_dns=False,
      progress_cb=batch_events.append,
  )
  phases = [str(e["phase"]) for e in batch_events]
  assert "starting" in phases
  assert "staging_sources" in phases
  assert "building_jsonl" in phases
  assert "submitting_batch" in phases
  assert phases.index("staging_sources") < phases.index("building_jsonl")
  assert phases.index("building_jsonl") < phases.index("submitting_batch")

  lanczos_events: list[dict[str, object]] = []
  run_lanczos_batch(
      specs,
      store,
      target_w=1500,
      target_h=1500,
      force_resubmit=True,
      check_dns=False,
      progress_cb=lanczos_events.append,
  )
  assert lanczos_events[0]["phase"] == "lanczos_upscaling"
  assert lanczos_events[-1]["current"] == 2
  assert lanczos_events[-1]["total"] == 2
  assert "Pillow Lanczos (2/2)" in str(lanczos_events[-1]["message"])


def test_pilot_json_writes_are_throttled_under_fast_lanczos(monkeypatch):
  """Verifies pilot JSON persistence honors the minimum GCS write interval."""
  bucket = FakeBucket("stage-bkt")
  store = GcsRunStore(bucket=bucket, prefix="runs/r-pilot-throttle")
  dummy_img = Image.new("RGB", (400, 400), (240, 240, 240))
  monkeypatch.setattr(
      "photosynthesis.vertex_runner.download_pil_rgb",
      lambda url, sess, check_dns=True: dummy_img,
  )

  pilot_writes: list[float] = []
  now_val = [10.0]
  sleeps: list[float] = []

  def _fake_sleep(sec: float) -> None:
    sleeps.append(sec)
    now_val[0] += sec

  orig_write = store.write_json

  def _spy_write(rel_path: str, payload):
    if rel_path == "state/pilot_upscale.json":
      pilot_writes.append(now_val[0])
    return orig_write(rel_path, payload)

  store.write_json = _spy_write  # type: ignore[method-assign]

  items = [
      CatalogItem(
          id=f"SKU-{i}",
          title=f"Product {i}",
          image_link=f"https://cdn.example.com/{i}.jpg",
          src_dims=[400, 400],
          needs_upscale=True,
      )
      for i in range(10)
  ]

  res = run_upscale_pilot(
      items,
      store,
      None,
      model_name=MODEL_LANCZOS,
      target_w=1500,
      target_h=1500,
      pilot_count=10,
      check_dns=False,
      pilot_write_throttle_sec=1.2,
      clock=lambda: now_val[0],
      sleep_fn=_fake_sleep,
  )
  assert res["ok_count"] == 10
  # All 10 SKUs completed in 0 simulated seconds: only initial + final write.
  assert len(pilot_writes) == 2
  assert pilot_writes[1] - pilot_writes[0] == pytest.approx(1.2)
  assert len(sleeps) == 1
  assert sleeps[0] == pytest.approx(1.2)
  final_saved = store.read_json("state/pilot_upscale.json")
  assert not final_saved["in_progress"]
  assert len(final_saved["results"]) == 10


def test_pilot_flushes_in_progress_false_on_unexpected_exception(monkeypatch):
  """Verifies unexpected pilot errors still flush in_progress=False."""
  bucket = FakeBucket("stage-bkt")
  store = GcsRunStore(bucket=bucket, prefix="runs/r-pilot-err")
  dummy_img = Image.new("RGB", (400, 400), (240, 240, 240))
  monkeypatch.setattr(
      "photosynthesis.vertex_runner.download_pil_rgb",
      lambda url, sess, check_dns=True: dummy_img,
  )

  def _boom(unused_entry: dict[str, object]) -> None:
    del unused_entry
    raise RuntimeError("callback failure")

  items = [
      CatalogItem(
          id="SKU-ERR",
          title="Fragile Item",
          image_link="https://cdn.example.com/err.jpg",
          src_dims=[400, 400],
          needs_upscale=True,
      )
  ]
  with pytest.raises(RuntimeError, match="callback failure"):
    run_upscale_pilot(
        items,
        store,
        None,
        model_name=MODEL_LANCZOS,
        target_w=1500,
        target_h=1500,
        pilot_count=1,
        check_dns=False,
        on_result_cb=_boom,
        pilot_write_throttle_sec=0.0,
    )
  saved = store.read_json("state/pilot_upscale.json")
  assert saved is not None
  assert not saved["in_progress"]


def test_root_store_resolution_and_prompt_hash_cache_invalidation(monkeypatch):
  """Verifies root_store() and prompt_hash cache invalidation on prompt edits."""
  bucket = FakeBucket("stage-bkt")
  store_with_base = GcsRunStore(
      bucket=bucket, prefix="photosynthesis/runs/run-1"
  )
  assert store_with_base.root_store().prefix == "photosynthesis"
  store_no_base = GcsRunStore(bucket=bucket, prefix="runs/run-1")
  assert not store_no_base.root_store().prefix
  assert store_with_base.root_store().root_store().prefix == "photosynthesis"

  # Base prefix containing "runs/" keeps exact base_prefix via from_bucket_spec.
  fake_client = SimpleNamespace(bucket=FakeBucket)
  nested_root = GcsRunStore.from_bucket_spec(
      "gs://stage-bkt/runs/team-a", run_id="", gcs_client=fake_client
  )
  assert nested_root.root_store().prefix == "runs/team-a"
  nested_run = GcsRunStore.from_bucket_spec(
      "gs://stage-bkt/runs/team-a", run_id="run-99", gcs_client=fake_client
  )
  assert nested_run.prefix == "runs/team-a/runs/run-99"
  assert nested_run.root_store().prefix == "runs/team-a"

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
          id="SKU-HASH",
          title="Oak Table",
          image_link="https://cdn.example.com/table.jpg",
          src_dims=[600, 400],
          needs_upscale=True,
      )
  ]
  # Default compute_catalog_gaps uses MODEL_FLASH_LITE.
  gaps = compute_catalog_gaps(
      items, {"https://cdn.example.com/table.jpg": [600, 400]}, 1500, 1500
  )
  assert gaps["cost_estimate_usd"]["upscale_model"] == MODEL_FLASH_LITE
  assert gaps["cost_estimate_usd"]["generation_model"] == MODEL_FLASH_LITE

  # Run pilot with default prompt -> writes prompt_hash to results JSONL.
  run_upscale_pilot(
      items,
      store_with_base,
      client,
      model_name=MODEL_FLASH_LITE,
      target_w=1500,
      target_h=1500,
      fit_mode="pad",
      pilot_count=1,
      check_dns=False,
  )
  recs = store_with_base.read_jsonl("results/step4_upscale_results.jsonl")
  assert len(recs) == 1
  assert len(recs[0]["prompt_hash"]) == 16

  # Unchanged prompt reuses pilot output (already_complete=True).
  specs_default = build_upscale_task_specs(items, 1500, 1500)
  res_same = build_and_submit_vertex_batch(
      step_tag="step4_upscale",
      model_name=MODEL_FLASH_LITE,
      task_specs=specs_default,
      vertex_client=client,
      store=store_with_base,
      target_w=1500,
      target_h=1500,
      fit_mode="pad",
      check_dns=False,
  )
  assert res_same["already_complete"]
  assert res_same["reused_count"] == 1

  # Editing upscale prompt invalidates cache and triggers fresh submission!
  edited_cfg = get_default_prompt_config()
  edited_cfg["upscale_prompt"] = "Brand new edited upscale prompt v2."
  specs_edited = build_upscale_task_specs(
      items, 1500, 1500, prompt_config=edited_cfg
  )
  assert specs_edited[0]["prompt_hash"] == short_sha(
      "Brand new edited upscale prompt v2.", 16
  )
  res_edited = build_and_submit_vertex_batch(
      step_tag="step4_upscale",
      model_name=MODEL_FLASH_LITE,
      task_specs=specs_edited,
      vertex_client=client,
      store=store_with_base,
      target_w=1500,
      target_h=1500,
      fit_mode="pad",
      check_dns=False,
  )
  assert not res_edited["already_complete"]
  assert res_edited["reused_count"] == 0
  assert res_edited["submitted_count"] == 1
