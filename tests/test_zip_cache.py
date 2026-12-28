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
"""Unit tests for ZIP export cache invalidation and JPEG SHA-256 tracking."""

import base64
import hashlib
import io
import json
import types
import zipfile

from photosynthesis.exporter import export_chunked_zips_to_gcs
from photosynthesis.exporter import poll_and_unpack_batch_step
from photosynthesis.gcs_store import GcsRunStore
from photosynthesis.models import CatalogItem
from photosynthesis.models import MODEL_FLASH_IMAGE
from photosynthesis.models import MODEL_LANCZOS
from photosynthesis.models import short_sha
from photosynthesis.vertex_runner import build_upscale_task_specs
from photosynthesis.vertex_runner import run_generation_pilot
from photosynthesis.vertex_runner import run_lanczos_batch
from photosynthesis.vertex_runner import run_upscale_pilot
from PIL import Image
import pytest
from tests.test_vertex_runner import FakeBlob
from tests.test_vertex_runner import FakeBucket


class _CountingBlob(FakeBlob):
  """FakeBlob that records download and upload operations for cache tests."""

  def __init__(
      self,
      store_dict: dict[str, bytes],
      name: str,
      downloads: list[str],
      uploads: list[str],
      generations: dict[str, int] | None = None,
      next_generation: list[int] | None = None,
  ):
    super().__init__(
        store_dict,
        name,
        generations=generations,
        next_generation=next_generation,
    )
    self._downloads = downloads
    self._uploads = uploads

  def upload_from_string(
      self,
      data: str | bytes,
      content_type: str = "",
      if_generation_match: int | None = None,
  ) -> None:
    self._uploads.append(self.name)
    super().upload_from_string(
        data,
        content_type=content_type,
        if_generation_match=if_generation_match,
    )

  def download_as_bytes(self, if_generation_match: int | None = None) -> bytes:
    self._downloads.append(self.name)
    return super().download_as_bytes(if_generation_match=if_generation_match)

  def download_as_text(
      self,
      encoding: str = "utf-8",
      if_generation_match: int | None = None,
  ) -> str:
    # Keep text/JSON metadata reads separate from binary image download counts.
    return (
        super()
        .download_as_bytes(if_generation_match=if_generation_match)
        .decode(encoding)
    )


class _CountingBucket(FakeBucket):
  """FakeBucket that tracks blob downloads and uploads by object key."""

  def __init__(self, name: str = "stage-bkt"):
    super().__init__(name=name)
    self.downloads: list[str] = []
    self.uploads: list[str] = []

  def blob(self, key: str) -> _CountingBlob:
    return _CountingBlob(
        self.objects,
        key,
        self.downloads,
        self.uploads,
        generations=self.generations,
        next_generation=self._next_generation,
    )


def _make_png_bytes(
    width: int, height: int, color: tuple[int, int, int]
) -> bytes:
  buf = io.BytesIO()
  Image.new("RGB", (width, height), color).save(buf, format="PNG")
  return buf.getvalue()


def _make_jpeg_bytes(
    width: int, height: int, color: tuple[int, int, int]
) -> bytes:
  buf = io.BytesIO()
  Image.new("RGB", (width, height), color).save(buf, format="JPEG", quality=92)
  return buf.getvalue()


def _read_zip_member(
    store: GcsRunStore, zip_rel: str, member_name: str
) -> bytes:
  raw_zip = store.read_bytes(zip_rel)
  with zipfile.ZipFile(io.BytesIO(raw_zip), "r") as zf:
    return zf.read(member_name)


def _make_color_vertex_client(
    color: tuple[int, int, int],
) -> types.SimpleNamespace:
  """Returns a fake Gemini client emitting a solid PNG with fixed tokens."""
  png_bytes = _make_png_bytes(512, 512, color)

  def _generate_content(model: str, contents, config=None):
    del model, contents, config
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
            "prompt_token_count": 1200,
            "candidates_tokens_details": [
                {"modality": "IMAGE", "token_count": 1680}
            ],
        },
    )

  return types.SimpleNamespace(
      models=types.SimpleNamespace(generate_content=_generate_content)
  )


def test_lanczos_fit_mode_flip_rebuilds_zip_with_cropped_bytes(monkeypatch):
  """Verifies pad->crop Lanczos rerun updates jpeg_sha256 and rebuilds ZIP."""
  bucket = FakeBucket("stage-bkt")
  store = GcsRunStore(bucket=bucket, prefix="runs/r-lanczos-flip")
  # Wide studio packshot: white margins (corner is white) with a red center
  # square (x in [150, 450], full height). `pad` letterboxes white bars at top
  # and bottom; `crop` center-crops onto the red square.
  wide_packshot = Image.new("RGB", (600, 300), (255, 255, 255))
  wide_packshot.paste(Image.new("RGB", (300, 300), (220, 40, 40)), (150, 0))
  monkeypatch.setattr(
      "photosynthesis.vertex_runner.download_pil_rgb",
      lambda url, sess, check_dns=True: wide_packshot,
  )

  items = [
      CatalogItem(
          id="SKU-L1",
          title="Wide Product",
          image_link="https://cdn.example.com/wide.jpg",
          src_dims=[600, 300],
          needs_upscale=True,
      )
  ]
  specs = build_upscale_task_specs(items, 400, 400)
  rel_subpath = "main_upscaled/SKU-L1_400x400.jpg"

  # 1) Initial Lanczos run with fit_mode="pad" (white letterbox bars top/bottom)
  res_pad = run_lanczos_batch(
      specs, store, target_w=400, target_h=400, fit_mode="pad", check_dns=False
  )
  assert res_pad["ok_count"] == 1
  pad_recs = store.read_jsonl("results/step4_upscale_results.jsonl")
  pad_bytes = store.read_bytes(f"final_images/{rel_subpath}")
  pad_sha = hashlib.sha256(pad_bytes).hexdigest()
  assert len(pad_recs) == 1
  assert pad_recs[0]["fit_mode"] == "pad"
  assert "prompt_hash" in pad_recs[0]
  assert not pad_recs[0]["prompt_hash"]
  assert pad_recs[0]["jpeg_sha256"] == pad_sha
  assert pad_recs[0]["in_tokens"] == 0
  assert pad_recs[0]["out_tokens"] == 0

  zip_pad = export_chunked_zips_to_gcs(pad_recs, store, chunk_size=10)
  zip_rel = zip_pad["zip_files"][0]["rel_path"]
  archived_pad = _read_zip_member(store, zip_rel, rel_subpath)
  assert archived_pad == pad_bytes
  with Image.open(io.BytesIO(archived_pad)) as pad_im:
    r_pad, g_pad, b_pad = pad_im.getpixel((200, 10))
    assert min(r_pad, g_pad, b_pad) > 230

  # 2) In-place rerun with fit_mode="crop" (same rel_subpath, same 0|0 tokens)
  res_crop = run_lanczos_batch(
      specs, store, target_w=400, target_h=400, fit_mode="crop", check_dns=False
  )
  assert res_crop["reused_count"] == 0
  assert res_crop["ok_count"] == 1
  crop_recs = store.read_jsonl("results/step4_upscale_results.jsonl")
  crop_bytes = store.read_bytes(f"final_images/{rel_subpath}")
  crop_sha = hashlib.sha256(crop_bytes).hexdigest()
  assert crop_recs[0]["fit_mode"] == "crop"
  assert "prompt_hash" in crop_recs[0]
  assert not crop_recs[0]["prompt_hash"]
  assert crop_recs[0]["jpeg_sha256"] == crop_sha
  assert crop_sha != pad_sha
  assert crop_recs[0]["gcs_path"] == pad_recs[0]["gcs_path"]
  assert crop_recs[0]["rel_subpath"] == pad_recs[0]["rel_subpath"]

  # Step 4 ZIP export MUST detect the change and rebuild with cropped bytes.
  zip_crop = export_chunked_zips_to_gcs(crop_recs, store, chunk_size=10)
  assert (
      zip_crop["zip_files"][0]["signature"]
      != zip_pad["zip_files"][0]["signature"]
  )
  archived_crop = _read_zip_member(store, zip_rel, rel_subpath)
  assert archived_crop == crop_bytes
  with Image.open(io.BytesIO(archived_crop)) as crop_im:
    r_crop, g_crop, b_crop = crop_im.getpixel((200, 10))
    assert r_crop > 180
    assert g_crop < 80
    assert b_crop < 80


def test_batch_unpack_force_resubmit_and_prompt_hash_rebuild_multi_sku_zips():
  """Verifies batch unpack rebuilds multi-SKU dedup ZIPs on rerun/prompt edit."""
  bucket = FakeBucket("stage-bkt")
  store = GcsRunStore(bucket=bucket, prefix="runs/r-batch-cache")
  src_uri = "gs://stage-bkt/runs/r-batch-cache/src_images/shared.jpg"
  rel_sku1 = "lifestyle/SKU1_lifestyle_400x400.jpg"
  rel_sku2 = "lifestyle/SKU2_lifestyle_400x400.jpg"

  def _run_batch_round(
      shard_num: int,
      prompt_text: str,
      prompt_hash: str,
      color: tuple[int, int, int],
  ) -> dict[str, object]:
    sig = short_sha(f"{src_uri}||{prompt_text}", 24)
    manifest_rel = f"jobs/round_{shard_num}/manifest.json"
    out_dir = f"jobs/round_{shard_num}/out"
    store.write_json(
        manifest_rel,
        {
            sig: [
                {
                    "task_key": "SKU1::lifestyle",
                    "id": "SKU1",
                    "title": "Shared Asset One",
                    "step": "step5_lifestyle",
                    "slot_index": 1,
                    "prompt_hash": prompt_hash,
                    "rel_subpath": rel_sku1,
                },
                {
                    "task_key": "SKU2::lifestyle",
                    "id": "SKU2",
                    "title": "Shared Asset Two",
                    "step": "step5_lifestyle",
                    "slot_index": 1,
                    "prompt_hash": prompt_hash,
                    "rel_subpath": rel_sku2,
                },
            ]
        },
    )
    b64_img = base64.b64encode(_make_png_bytes(400, 400, color)).decode("ascii")
    pred_line = json.dumps({
        "request": {
            "contents": [{
                "parts": [
                    {"fileData": {"fileUri": src_uri}},
                    {"text": prompt_text},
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
    })
    store.save_bytes(f"{out_dir}/predictions.jsonl", pred_line.encode("utf-8"))
    store.write_json(
        "state/step5_generate_batch_state.json",
        {
            "step_tag": "step5_generate",
            "model": MODEL_FLASH_IMAGE,
            "target_w": 400,
            "target_h": 400,
            "fit_mode": "pad",
            "manifest_rel": manifest_rel,
            "jobs": [{
                "shard": shard_num,
                "job_name": (
                    "projects/p/locations/global/"
                    f"batchPredictionJobs/{shard_num}"
                ),
                "dest_gcs_uri": store.gcs_uri(out_dir),
                "manifest_rel": manifest_rel,
                "request_count": 1,
                "processed": False,
            }],
        },
    )
    fake_vertex = types.SimpleNamespace(
        batches=types.SimpleNamespace(
            get=lambda name, od=out_dir: types.SimpleNamespace(
                name=name,
                state="JOB_STATE_SUCCEEDED",
                completion_stats=types.SimpleNamespace(
                    successful_count=1, failed_count=0, incomplete_count=0
                ),
                output_info=types.SimpleNamespace(
                    gcs_output_directory=store.gcs_uri(od)
                ),
                error=None,
            )
        )
    )
    res = poll_and_unpack_batch_step("step5_generate", store, fake_vertex)
    assert res["newly_unpacked"] == 2
    recs = store.read_jsonl("results/step5_generate_results.jsonl")
    # chunk_size=1 isolates SKU1 (1100|1680) and deduped SKU2 (0|0) into
    # separate ZIP shards so both shard signatures are verified independently.
    return export_chunked_zips_to_gcs(recs, store, chunk_size=1)

  # Round 1: initial green output
  zip_r1 = _run_batch_round(1, "Prompt v1", "1111111111111111", (40, 180, 60))
  recs_r1 = {
      r["id"]: r
      for r in store.read_jsonl("results/step5_generate_results.jsonl")
  }
  r1_bytes = store.read_bytes(f"final_images/{rel_sku1}")
  r1_sha = hashlib.sha256(r1_bytes).hexdigest()
  assert recs_r1["SKU1"]["jpeg_sha256"] == r1_sha
  assert recs_r1["SKU2"]["jpeg_sha256"] == r1_sha
  assert recs_r1["SKU2"]["in_tokens"] == 0
  assert recs_r1["SKU2"]["out_tokens"] == 0

  # Round 2: force_resubmit with IDENTICAL prompt_hash, fit_mode, and tokens,
  # but newly generated blue image bytes.
  zip_r2 = _run_batch_round(2, "Prompt v1", "1111111111111111", (30, 80, 220))
  r2_bytes = store.read_bytes(f"final_images/{rel_sku1}")
  assert r2_bytes != r1_bytes
  for idx in (0, 1):
    assert (
        zip_r2["zip_files"][idx]["signature"]
        != zip_r1["zip_files"][idx]["signature"]
    )
  assert (
      _read_zip_member(
          store, f"zips/{zip_r2['rel_to_zip'][rel_sku1]}", rel_sku1
      )
      == r2_bytes
  )
  assert (
      _read_zip_member(
          store, f"zips/{zip_r2['rel_to_zip'][rel_sku2]}", rel_sku2
      )
      == r2_bytes
  )

  # Round 3: edited prompt_hash with identical token counts and yellow output.
  zip_r3 = _run_batch_round(3, "Prompt v2", "2222222222222222", (230, 210, 40))
  r3_bytes = store.read_bytes(f"final_images/{rel_sku1}")
  assert r3_bytes != r2_bytes
  for idx in (0, 1):
    assert (
        zip_r3["zip_files"][idx]["signature"]
        != zip_r2["zip_files"][idx]["signature"]
    )
  assert (
      _read_zip_member(
          store, f"zips/{zip_r3['rel_to_zip'][rel_sku1]}", rel_sku1
      )
      == r3_bytes
  )
  assert (
      _read_zip_member(
          store, f"zips/{zip_r3['rel_to_zip'][rel_sku2]}", rel_sku2
      )
      == r3_bytes
  )


def test_pilot_writers_persist_jpeg_sha256_and_invalidate_zip_cache(
    monkeypatch,
):
  """Verifies pilot upscale/generate persist jpeg_sha256 and bust ZIP cache."""
  bucket = FakeBucket("stage-bkt")
  store = GcsRunStore(bucket=bucket, prefix="runs/r-pilot-sha")
  src_img = Image.new("RGB", (300, 300), (200, 200, 200))
  monkeypatch.setattr(
      "photosynthesis.vertex_runner.download_pil_rgb",
      lambda url, sess, check_dns=True: src_img,
  )

  items = [
      CatalogItem(
          id="SKU-P1",
          title="Ceramic Mug",
          image_link="https://cdn.example.com/mug.jpg",
          src_dims=[300, 300],
          needs_upscale=True,
          needs_lifestyle=True,
          missing_add_count=1,
      )
  ]

  # Step 2A upscale pilot (green) + Step 3A generation pilot (green)
  green_client = _make_color_vertex_client((30, 170, 60))
  run_upscale_pilot(
      items,
      store,
      green_client,
      model_name=MODEL_FLASH_IMAGE,
      target_w=400,
      target_h=400,
      fit_mode="pad",
      pilot_count=1,
      check_dns=False,
      pilot_write_throttle_sec=0.0,
  )
  run_generation_pilot(
      items,
      store,
      green_client,
      model_name=MODEL_FLASH_IMAGE,
      target_w=400,
      target_h=400,
      fit_mode="pad",
      pilot_count=1,
      check_dns=False,
      pilot_write_throttle_sec=0.0,
  )

  up_recs_1 = store.read_jsonl("results/step4_upscale_results.jsonl")
  gen_recs_1 = store.read_jsonl("results/step5_generate_results.jsonl")
  assert len(up_recs_1) == 1
  assert len(gen_recs_1) == 2
  for rec in up_recs_1 + gen_recs_1:
    saved_bytes = store.read_bytes(f"final_images/{rec['rel_subpath']}")
    assert rec["jpeg_sha256"] == hashlib.sha256(saved_bytes).hexdigest()

  zip_1 = export_chunked_zips_to_gcs(
      up_recs_1 + gen_recs_1, store, chunk_size=10
  )

  # Re-run upscale pilot with identical config/tokens producing purple bytes.
  purple_client = _make_color_vertex_client((140, 40, 200))
  run_upscale_pilot(
      items,
      store,
      purple_client,
      model_name=MODEL_FLASH_IMAGE,
      target_w=400,
      target_h=400,
      fit_mode="pad",
      pilot_count=1,
      check_dns=False,
      pilot_write_throttle_sec=0.0,
  )
  up_recs_2 = store.read_jsonl("results/step4_upscale_results.jsonl")
  assert up_recs_2[0]["jpeg_sha256"] != up_recs_1[0]["jpeg_sha256"]

  zip_2 = export_chunked_zips_to_gcs(
      up_recs_2 + gen_recs_1, store, chunk_size=10
  )
  assert (
      zip_2["zip_files"][0]["signature"] != zip_1["zip_files"][0]["signature"]
  )
  up_rel = up_recs_2[0]["rel_subpath"]
  expected_purple = store.read_bytes(f"final_images/{up_rel}")
  assert (
      _read_zip_member(store, zip_2["zip_files"][0]["rel_path"], up_rel)
      == expected_purple
  )


def test_unchanged_reexport_hits_zip_cache_without_rebuilding():
  """Verifies unchanged metadata and jpeg_sha256 skip ZIP download/upload."""
  bucket = _CountingBucket("stage-bkt")
  store = GcsRunStore(bucket=bucket, prefix="runs/r-cache-hit")
  img_bytes = _make_jpeg_bytes(200, 200, (50, 120, 210))
  rel_subpath = "main_upscaled/SKU-HIT_400x400.jpg"
  uri = store.save_final_jpeg(img_bytes, rel_subpath)
  recs = [{
      "task_key": "SKU-HIT::main_upscale",
      "id": "SKU-HIT",
      "title": "Cached Item",
      "step": "step4_main_upscale",
      "slot_index": 1,
      "model": MODEL_LANCZOS,
      "source": "lanczos",
      "status": "ok",
      "fit_mode": "pad",
      "prompt_hash": "",
      "jpeg_sha256": hashlib.sha256(img_bytes).hexdigest(),
      "in_tokens": 0,
      "out_tokens": 0,
      "cost_usd": 0.0,
      "gcs_path": uri,
      "rel_subpath": rel_subpath,
  }]

  first = export_chunked_zips_to_gcs(recs, store, chunk_size=10)
  bucket.downloads.clear()
  bucket.uploads.clear()

  second = export_chunked_zips_to_gcs(recs, store, chunk_size=10)
  assert second["zip_files"] == first["zip_files"]
  assert not bucket.downloads
  assert not [k for k in bucket.uploads if k.endswith(".zip")]


def test_legacy_records_without_cache_fields_skip_and_upgrade_cleanly():
  """Verifies legacy records missing cache fields remain compatible."""
  bucket = _CountingBucket("stage-bkt")
  store = GcsRunStore(bucket=bucket, prefix="runs/r-legacy")
  img_v1 = _make_jpeg_bytes(200, 200, (90, 90, 90))
  rel1 = "main_upscaled/SKU-LEG1_400x400.jpg"
  rel2 = "main_upscaled/SKU-LEG2_400x400.jpg"
  uri1 = store.save_final_jpeg(img_v1, rel1)
  uri2 = store.save_final_jpeg(img_v1, rel2)

  # Legacy records: one omits the new keys entirely; another stores None.
  legacy_recs = [
      {
          "id": "SKU-LEG1",
          "title": "Legacy Missing Keys",
          "step": "step4_main_upscale",
          "model": MODEL_FLASH_IMAGE,
          "source": "batch",
          "status": "ok",
          "in_tokens": 1000,
          "out_tokens": 1680,
          "gcs_path": uri1,
          "rel_subpath": rel1,
      },
      {
          "id": "SKU-LEG2",
          "title": "Legacy None Keys",
          "step": "step4_main_upscale",
          "model": MODEL_FLASH_IMAGE,
          "source": "batch",
          "status": "ok",
          "fit_mode": None,
          "prompt_hash": None,
          "jpeg_sha256": None,
          "in_tokens": 1000,
          "out_tokens": 1680,
          "gcs_path": uri2,
          "rel_subpath": rel2,
      },
  ]

  first = export_chunked_zips_to_gcs(legacy_recs, store, chunk_size=10)
  bucket.downloads.clear()
  bucket.uploads.clear()

  second = export_chunked_zips_to_gcs(legacy_recs, store, chunk_size=10)
  assert second["zip_files"] == first["zip_files"]
  assert not bucket.downloads
  assert not [k for k in bucket.uploads if k.endswith(".zip")]

  # Upgrading a legacy record with newly persisted metadata rebuilds the ZIP.
  img_v2 = _make_jpeg_bytes(200, 200, (10, 200, 150))
  store.save_final_jpeg(img_v2, rel1)
  upgraded_recs = [
      {
          **legacy_recs[0],
          "fit_mode": "crop",
          "prompt_hash": "abcdef0123456789",
          "jpeg_sha256": hashlib.sha256(img_v2).hexdigest(),
      },
      legacy_recs[1],
  ]
  upgraded = export_chunked_zips_to_gcs(upgraded_recs, store, chunk_size=10)
  assert (
      upgraded["zip_files"][0]["signature"]
      != first["zip_files"][0]["signature"]
  )
  assert (
      _read_zip_member(store, upgraded["zip_files"][0]["rel_path"], rel1)
      == img_v2
  )


@pytest.mark.parametrize(
    ("field_name", "updated_value"),
    [
        ("fit_mode", "crop"),
        ("prompt_hash", "bbbbbbbbbbbbbbbb"),
        ("jpeg_sha256", "f" * 64),
    ],
)
def test_sig_meta_invalidates_on_each_cache_field_independently(
    field_name: str, updated_value: str
):
  """Verifies fit_mode, prompt_hash, and jpeg_sha256 each bust ZIP cache."""
  bucket = _CountingBucket("stage-bkt")
  store = GcsRunStore(bucket=bucket, prefix=f"runs/r-field-{field_name}")
  img_bytes = _make_jpeg_bytes(200, 200, (70, 140, 200))
  rel_subpath = "main_upscaled/SKU-IND_400x400.jpg"
  uri = store.save_final_jpeg(img_bytes, rel_subpath)

  base_rec = {
      "id": "SKU-IND",
      "title": "Field Invalidation Item",
      "step": "step4_main_upscale",
      "model": MODEL_FLASH_IMAGE,
      "source": "batch",
      "status": "ok",
      "fit_mode": "pad",
      "prompt_hash": "aaaaaaaaaaaaaaaa",
      "jpeg_sha256": hashlib.sha256(img_bytes).hexdigest(),
      "in_tokens": 1100,
      "out_tokens": 1680,
      "gcs_path": uri,
      "rel_subpath": rel_subpath,
  }
  first = export_chunked_zips_to_gcs([base_rec], store, chunk_size=10)
  bucket.downloads.clear()
  bucket.uploads.clear()

  updated_rec = {**base_rec, field_name: updated_value}
  second = export_chunked_zips_to_gcs([updated_rec], store, chunk_size=10)
  assert (
      second["zip_files"][0]["signature"] != first["zip_files"][0]["signature"]
  )
  assert len(bucket.downloads) == 1
  assert len([k for k in bucket.uploads if k.endswith(".zip")]) == 1
