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
"""Gemini Platform image generation pilots, Lanczos worker, and Batch jobs."""

from collections import Counter
from collections.abc import Callable
import concurrent.futures as cf
import hashlib
import io
import json
import logging
import random
import threading
import time
from typing import Any
from typing import NamedTuple

from google import genai
from google.genai import types
from photosynthesis.gcs_store import CancellableTimer
from photosynthesis.gcs_store import GcsRunStore
from photosynthesis.gcs_store import ThrottledJsonWriter
from photosynthesis.models import build_vertex_batch_console_url
from photosynthesis.models import CatalogItem
from photosynthesis.models import closest_aspect_ratio
from photosynthesis.models import compute_net_additional_angles
from photosynthesis.models import compute_usage_cost
from photosynthesis.models import estimate_cost_per_image
from photosynthesis.models import MAX_REQUESTS_PER_BATCH_SHARD
from photosynthesis.models import MODEL_FLASH_LITE
from photosynthesis.models import MODEL_LANCZOS
from photosynthesis.models import pick_vertex_image_size
from photosynthesis.models import short_sha
from photosynthesis.models import to_iso_utc
from photosynthesis.models import unique_filename_id
from photosynthesis.models import utc_now_iso
from photosynthesis.prober import download_pil_rgb
from photosynthesis.prober import fit_to_target
from photosynthesis.prober import make_http_session
from photosynthesis.prober import resize_image_bytes_to_jpeg
from photosynthesis.prompts import build_additional_prompt
from photosynthesis.prompts import build_lifestyle_prompt
from photosynthesis.prompts import CATEGORY_PROMPT_PROFILES
from photosynthesis.prompts import get_profile_label
from photosynthesis.prompts import get_upscale_prompt
from photosynthesis.prompts import UPSCALE_PROMPT
from PIL import Image

logger = logging.getLogger(__name__)


class RatePacer:
  """Thread-safe requests-per-minute pacer for real-time pilot calls."""

  def __init__(self, max_rpm: int = 30):
    self._min_interval = 60.0 / max(1, max_rpm)
    self._lock = threading.Lock()
    self._last_ts = 0.0
    self.last_api_s = 0.0

  def wait(self) -> None:
    """Sleeps if necessary to honor max_rpm."""
    with self._lock:
      now = time.monotonic()
      gap = self._min_interval - (now - self._last_ts)
      if gap > 0:
        time.sleep(gap)
      self._last_ts = time.monotonic()


def create_vertex_client(project: str, credentials: Any = None) -> genai.Client:
  """Creates a Gemini Platform google-genai client.

  Targets `location='global'`.
  """
  if not project or not project.strip():
    raise ValueError(
        "GCP project ID is required to initialize Gemini Platform."
    )
  return genai.Client(
      vertexai=True,
      project=project.strip(),
      location="global",
      credentials=credentials,
  )


def preflight_check_models(
    vertex_client: Any, models: list[str]
) -> dict[str, dict[str, Any]]:
  """Probes each actually selected Gemini model on Gemini Platform."""
  results: dict[str, dict[str, Any]] = {}
  unique_models = list(dict.fromkeys(m for m in models if m))
  for model_name in unique_models:
    if model_name == MODEL_LANCZOS:
      results[model_name] = {
          "ok": True,
          "message": "Local Pillow Lanczos resize selected ($0.00 USD).",
      }
      continue
    if vertex_client is None:
      results[model_name] = {
          "ok": False,
          "message": "Gemini Platform client is not initialized.",
      }
      continue
    try:
      vertex_client.models.generate_content(
          model=model_name, contents="Reply with OK."
      )
      results[model_name] = {
          "ok": True,
          "message": (
              f"Model '{model_name}' reachable on Gemini Platform (global)."
          ),
      }
    except Exception as exc:
      results[model_name] = {
          "ok": False,
          "message": f"Model '{model_name}' preflight failed: {str(exc)[:240]}",
      }
  return results


def compute_catalog_gaps(
    items: list[CatalogItem],
    dims_map: dict[str, list[int] | None],
    target_w: int,
    target_h: int,
    run_upscale: bool = True,
    run_generate: bool = True,
    upscale_model: str = MODEL_FLASH_LITE,
    generation_model: str = MODEL_FLASH_LITE,
    pilot_count: int = 10,
    prompt_config: dict[str, Any] | None = None,
) -> dict[str, Any]:
  """Annotates catalog items with probed dimensions and computes gap/cost KPIs."""
  upscale_candidates = 0
  at_risk_500 = 0
  unreachable_main = 0
  excluded_main = 0
  excluded_additional = 0
  excluded_lifestyle = 0
  lifestyle_candidates = 0
  additional_candidates = 0
  total_net_add_angles = 0
  profile_counts: Counter[str] = Counter()

  upscale_urls: set[str] = set()
  gen_pairs: set[tuple[str, str]] = set()

  for item in items:
    profile_counts[item.prompt_profile] += 1
    if item.exclude_main:
      excluded_main += 1
    if item.exclude_additional:
      excluded_additional += 1
    if item.exclude_lifestyle:
      excluded_lifestyle += 1

    dims = dims_map.get(item.image_link) if item.image_link else None
    item.src_dims = (
        [int(dims[0]), int(dims[1])]
        if isinstance(dims, (list, tuple)) and len(dims) == 2
        else None
    )
    item.at_risk_500 = False
    item.needs_upscale = False
    item.needs_lifestyle = False
    item.missing_add_count = 0

    if item.src_dims is None:
      if item.image_link and not item.exclude_main:
        unreachable_main += 1
      continue

    if not item.exclude_main:
      if item.src_dims[0] < 500 or item.src_dims[1] < 500:
        item.at_risk_500 = True
        at_risk_500 += 1
      if item.src_dims[0] < target_w or item.src_dims[1] < target_h:
        item.needs_upscale = True
        upscale_candidates += 1
        upscale_urls.add(item.image_link)

    if not item.lifestyle_image_link and not item.exclude_lifestyle:
      item.needs_lifestyle = True
      lifestyle_candidates += 1
      gen_pairs.add(
          (item.image_link, build_lifestyle_prompt(item, prompt_config))
      )

    net_angles = compute_net_additional_angles(
        item, generating_lifestyle=run_generate
    )
    item.missing_add_count = net_angles
    if net_angles > 0:
      additional_candidates += 1
      total_net_add_angles += net_angles
      for slot_idx in range(net_angles):
        gen_pairs.add((
            item.image_link,
            build_additional_prompt(item, slot_idx, prompt_config),
        ))

  unique_upscale_tasks = len(upscale_urls) if run_upscale else 0
  unique_generate_tasks = len(gen_pairs) if run_generate else 0

  up_batch_unit = estimate_cost_per_image(
      upscale_model, target_w, target_h, is_batch=True
  )
  up_online_unit = estimate_cost_per_image(
      upscale_model, target_w, target_h, is_batch=False
  )
  gen_batch_unit = estimate_cost_per_image(
      generation_model, target_w, target_h, is_batch=True
  )
  gen_online_unit = estimate_cost_per_image(
      generation_model, target_w, target_h, is_batch=False
  )

  pilot_up_n = min(pilot_count, upscale_candidates) if run_upscale else 0
  pilot_gen_skus = [
      it
      for it in items
      if it.src_dims is not None
      and (it.missing_add_count > 0 or it.needs_lifestyle)
  ][:pilot_count]
  pilot_gen_n = (
      sum(
          (1 if it.needs_lifestyle else 0)
          + (1 if it.missing_add_count > 0 else 0)
          for it in pilot_gen_skus
      )
      if run_generate
      else 0
  )

  est_upscale_batch_usd = round(unique_upscale_tasks * up_batch_unit, 4)
  est_generate_batch_usd = round(unique_generate_tasks * gen_batch_unit, 4)
  est_pilot_usd = round(
      pilot_up_n * up_online_unit + pilot_gen_n * gen_online_unit, 4
  )

  return {
      "total_skus": len(items),
      "reachable_skus": sum(1 for it in items if it.src_dims is not None),
      "unreachable_main_skus": unreachable_main,
      "excluded_main_skus": excluded_main,
      "excluded_additional_skus": excluded_additional,
      "excluded_lifestyle_skus": excluded_lifestyle,
      "at_risk_500_skus": at_risk_500,
      "upscale_candidates": upscale_candidates,
      "additional_candidates": additional_candidates,
      "total_net_additional_images": total_net_add_angles,
      "lifestyle_candidates": lifestyle_candidates,
      "total_deliverable_images": (
          (upscale_candidates if run_upscale else 0)
          + (total_net_add_angles + lifestyle_candidates if run_generate else 0)
      ),
      "unique_upscale_tasks": unique_upscale_tasks,
      "unique_generate_tasks": unique_generate_tasks,
      "profile_distribution": [
          {
              "profile": key,
              "label": get_profile_label(key, prompt_config),
              "count": count,
          }
          for key, count in profile_counts.most_common()
      ],
      "cost_estimate_usd": {
          "upscale_model": upscale_model,
          "generation_model": generation_model,
          "upscale_batch_unit_usd": round(up_batch_unit, 5),
          "generate_batch_unit_usd": round(gen_batch_unit, 5),
          "estimated_pilot_online_usd": est_pilot_usd,
          "estimated_upscale_batch_usd": est_upscale_batch_usd,
          "estimated_generate_batch_usd": est_generate_batch_usd,
          "estimated_total_batch_usd": round(
              est_upscale_batch_usd + est_generate_batch_usd, 4
          ),
      },
  }


def _call_gemini_image_online_raw(
    vertex_client: Any,
    model_name: str,
    src_im: Image.Image,
    prompt: str,
    target_w: int,
    target_h: int,
    pacer: RatePacer | None = None,
    max_retries: int = 5,
) -> tuple[bytes, int, int, float]:
  """Calls Gemini Platform online image generation and returns raw bytes."""
  buf = io.BytesIO()
  src_im.convert("RGB").save(buf, format="PNG")
  aspect = closest_aspect_ratio(target_w, target_h)
  img_size = pick_vertex_image_size(target_w, target_h, model_name)
  cfg = types.GenerateContentConfig(
      response_modalities=["IMAGE"],
      image_config=types.ImageConfig(aspect_ratio=aspect, image_size=img_size),
  )
  img_part = types.Part.from_bytes(data=buf.getvalue(), mime_type="image/png")

  last_err: Exception | None = None
  for attempt in range(max_retries):
    if pacer is not None:
      pacer.wait()
    try:
      api_t0 = time.perf_counter()
      resp = vertex_client.models.generate_content(
          model=model_name, contents=[img_part, prompt], config=cfg
      )
      if pacer is not None:
        pacer.last_api_s = time.perf_counter() - api_t0

      img_bytes = None
      for cand in resp.candidates or []:
        parts_list = (cand.content.parts or []) if cand.content else []
        for part in parts_list:
          if part.inline_data and part.inline_data.data:
            img_bytes = part.inline_data.data
            break
        if img_bytes:
          break

      if not img_bytes:
        reason = (
            getattr(resp.candidates[0], "finish_reason", None)
            if resp.candidates
            else getattr(resp, "prompt_feedback", None)
        )
        raise RuntimeError(f"Model returned no image (finish_reason={reason})")

      in_tok, out_tok, usd = compute_usage_cost(
          getattr(resp, "usage_metadata", None),
          model_name,
          target_w,
          target_h,
          is_batch=False,
      )
      return bytes(img_bytes), in_tok, out_tok, usd
    except Exception as exc:
      last_err = exc
      err_s = str(exc)
      is_transient_empty = (
          "Model returned no image" in err_s
          and not any(
              blk in err_s.upper()
              for blk in ("SAFETY", "PROHIBITED", "BLOCKLIST")
          )
          and attempt < 2
      )
      if not is_transient_empty and not any(
          code in err_s
          for code in ("429", "RESOURCE_EXHAUSTED", "500", "503", "UNAVAILABLE")
      ):
        raise
      time.sleep(min(45.0, (2**attempt) + random.random()))

  raise last_err or RuntimeError("Online image generation failed.")


def call_gemini_image_online(
    vertex_client: Any,
    model_name: str,
    src_im: Image.Image,
    prompt: str,
    target_w: int,
    target_h: int,
    pacer: RatePacer | None = None,
    max_retries: int = 5,
) -> tuple[Image.Image, int, int, float]:
  """Calls Gemini Platform online image generation for visual pilot QA."""
  img_bytes, in_tok, out_tok, usd = _call_gemini_image_online_raw(
      vertex_client,
      model_name,
      src_im,
      prompt,
      target_w,
      target_h,
      pacer=pacer,
      max_retries=max_retries,
  )
  with Image.open(io.BytesIO(img_bytes)) as opened_im:
    out_im = opened_im.convert("RGB")
  return out_im, in_tok, out_tok, usd


def _encode_jpeg_bytes(im: Image.Image, quality: int = 92) -> bytes:
  buf = io.BytesIO()
  im.convert("RGB").save(buf, format="JPEG", quality=quality)
  return buf.getvalue()


def _short_title(title: str, max_len: int = 44) -> str:
  """Returns a concise single-line title suitable for live progress messages."""
  cleaned = " ".join((title or "").split())
  if len(cleaned) <= max_len:
    return cleaned
  return f"{cleaned[: max_len - 3].rstrip()}..."


class _PlannedPilotAsset(NamedTuple):
  """Single scheduled image generation task within a generation pilot."""

  asset_kind: str
  task_key: str
  step_name: str
  prompt: str
  final_rel: str
  slot_idx: int
  asset_label: str


def run_upscale_pilot(
    items: list[CatalogItem],
    store: GcsRunStore,
    vertex_client: Any,
    model_name: str,
    target_w: int,
    target_h: int,
    fit_mode: str = "pad",
    pilot_count: int = 10,
    check_dns: bool = True,
    progress_cb: Callable[[dict[str, Any]], None] | None = None,
    on_result_cb: Callable[[dict[str, Any]], None] | None = None,
    pilot_write_throttle_sec: float = 1.2,
    clock: Callable[[], float] | None = None,
    sleep_fn: Callable[[float], None] | None = None,
    timer_factory: (
        Callable[[float, Callable[[], None]], CancellableTimer] | None
    ) = None,
    prompt_config: dict[str, Any] | None = None,
) -> dict[str, Any]:
  """Runs Step 2A Main Image Upscaling Pilot and caches reusable outputs.

  Args:
    items: Probed catalog items to filter for upscale candidates.
    store: Backing GCS run store for pilot previews and finalized outputs.
    vertex_client: Initialized google-genai client (ignored for Lanczos).
    model_name: Upscale model identifier (`lanczos` or Gemini image model).
    target_w: Output image width in pixels.
    target_h: Output image height in pixels.
    fit_mode: Aspect fitting mode (`pad` or `crop`).
    pilot_count: Maximum number of SKUs to process in the pilot.
    check_dns: Whether to validate resolved public IP addresses (SSRF guard).
    progress_cb: Optional callback receiving progress event dicts (`phase`,
      `message`, `current`, `total`, `percent`, `current_item`); passing None
      disables progress events.
    on_result_cb: Optional callback invoked with each SKU result dictionary as
      it completes; passing None skips per-item notifications.
    pilot_write_throttle_sec: Minimum GCS write interval for incremental
      `state/pilot_upscale.json` persistence.
    clock: Optional monotonic clock callable for deterministic throttling;
      passing None defaults to `time.monotonic`.
    sleep_fn: Optional sleep callable used before terminal flush; passing None
      defaults to `time.sleep`.
    timer_factory: Optional factory returning a `CancellableTimer` for
      trailing-edge flushes; passing None defaults to daemon `threading.Timer`.
    prompt_config: Optional global prompt configuration overriding built-in
      defaults.

  Returns:
    Final pilot upscale summary dictionary persisted to GCS.
  """
  candidates = [it for it in items if it.needs_upscale]
  selected = candidates[: max(1, int(pilot_count))] if candidates else []
  if not selected:
    if progress_cb is not None:
      progress_cb({
          "phase": "pilot_upscale",
          "message": "No main images require upscaling.",
          "current": 0,
          "total": 0,
          "percent": 100,
      })
    return {
        "step": "upscale",
        "model": model_name,
        "count": 0,
        "total_cost_usd": 0.0,
        "results": [],
        "message": "No main images require upscaling.",
    }

  sess = make_http_session(pool_size=16)
  pacer = RatePacer(30)
  total_cost = 0.0
  total_in_tok = 0
  total_out_tok = 0
  reusable_records: list[dict[str, Any]] = []
  results: list[dict[str, Any]] = []
  wall_t0 = time.perf_counter()
  total = len(selected)
  pilot_writer = ThrottledJsonWriter(
      store,
      "state/pilot_upscale.json",
      min_interval_sec=pilot_write_throttle_sec,
      clock=clock,
      sleep_fn=sleep_fn,
      timer_factory=timer_factory,
  )

  def _build_payload(in_progress: bool) -> dict[str, Any]:
    return {
        "step": "upscale",
        "model": model_name,
        "target_w": target_w,
        "target_h": target_h,
        "fit_mode": fit_mode,
        "count": len(results),
        "total_planned": total,
        "ok_count": len(reusable_records),
        "in_progress": in_progress,
        "wall_sec": round(time.perf_counter() - wall_t0, 2),
        "in_tokens": total_in_tok,
        "out_tokens": total_out_tok,
        "total_cost_usd": round(total_cost, 6),
        "results": list(results),
    }

  pilot_writer.write(_build_payload(in_progress=True), terminal=False)
  completed_normally = False
  try:
    for idx, item in enumerate(selected, start=1):
      sid = unique_filename_id(item.id)
      short_title = _short_title(item.title)
      item_meta = {
          "sku_id": item.id,
          "title": short_title,
          "asset_label": "Main image",
      }
      if progress_cb is not None:
        if short_title:
          msg = f"Upscaling {idx}/{total}: SKU {item.id} — {short_title}"
        else:
          msg = f"Upscaling {idx}/{total}: SKU {item.id}"
        progress_cb({
            "phase": "pilot_upscale",
            "message": msg,
            "current": idx,
            "total": total,
            "percent": int(((idx - 1) / total) * 100),
            "current_item": item_meta,
        })

      try:
        src_im = download_pil_rgb(item.image_link, sess, check_dns=check_dns)
        src_rel = f"src/{sid}_orig.jpg"
        store.save_pilot_jpeg(_encode_jpeg_bytes(src_im, quality=88), src_rel)
      except Exception as exc:
        err_entry = {
            "id": item.id,
            "title": item.title,
            "model": model_name,
            "status": "error",
            "error": f"Source download failed: {str(exc)[:180]}",
        }
        results.append(err_entry)
        pilot_writer.write(
            _build_payload(in_progress=(idx < total)), terminal=False
        )
        if on_result_cb is not None:
          on_result_cb(err_entry)
        if progress_cb is not None:
          progress_cb({
              "phase": "pilot_upscale",
              "message": (
                  f"Completed {idx}/{total}: SKU {item.id} (source error)"
              ),
              "current": idx,
              "total": total,
              "percent": int((idx / total) * 100),
              "current_item": item_meta,
          })
        continue

      upscale_prompt = get_upscale_prompt(prompt_config)
      prompt_hash = (
          short_sha(upscale_prompt, 16) if model_name != MODEL_LANCZOS else ""
      )
      try:
        t0 = time.perf_counter()
        if model_name == MODEL_LANCZOS:
          final_im = fit_to_target(src_im, target_w, target_h, fit_mode)
          out_dims = final_im.size
          jpeg_bytes = _encode_jpeg_bytes(final_im, quality=92)
          in_tok, out_tok, usd = 0, 0, 0.0
          api_sec = time.perf_counter() - t0
        else:
          raw_bytes, in_tok, out_tok, usd = _call_gemini_image_online_raw(
              vertex_client,
              model_name,
              src_im,
              upscale_prompt,
              target_w,
              target_h,
              pacer=pacer,
          )
          api_sec = pacer.last_api_s or (time.perf_counter() - t0)
          jpeg_bytes, out_dims = resize_image_bytes_to_jpeg(
              raw_bytes, target_w, target_h, fit_mode=fit_mode, quality=92
          )

        pilot_rel = f"step4_upscale/{sid}_{model_name}.jpg"
        store.save_pilot_jpeg(jpeg_bytes, pilot_rel)
        final_rel = f"main_upscaled/{sid}_{target_w}x{target_h}.jpg"
        gcs_uri = store.save_final_jpeg(jpeg_bytes, final_rel)
        jpeg_sha256 = hashlib.sha256(jpeg_bytes).hexdigest()

        total_cost += usd
        total_in_tok += in_tok
        total_out_tok += out_tok

        reusable_records.append({
            "task_key": f"{item.id}::main_upscale",
            "id": item.id,
            "title": item.title,
            "step": "step4_main_upscale",
            "slot_index": 1,
            "model": model_name,
            "status": "ok",
            "source": "pilot",
            "target_w": target_w,
            "target_h": target_h,
            "fit_mode": fit_mode,
            "prompt_hash": prompt_hash,
            "jpeg_sha256": jpeg_sha256,
            "in_tokens": in_tok,
            "out_tokens": out_tok,
            "cost_usd": round(usd, 6),
            "gcs_path": gcs_uri,
            "rel_subpath": final_rel,
        })
        ok_entry = {
            "id": item.id,
            "title": item.title,
            "model": model_name,
            "status": "ok",
            "src_dims": [src_im.width, src_im.height],
            "out_dims": [out_dims[0], out_dims[1]],
            "api_sec": round(api_sec, 2),
            "in_tokens": in_tok,
            "out_tokens": out_tok,
            "cost_usd": round(usd, 6),
            "src_artifact_path": f"pilot_qa/{src_rel}",
            "out_artifact_path": f"pilot_qa/{pilot_rel}",
            "gcs_path": gcs_uri,
        }
        results.append(ok_entry)
      except Exception as exc:
        err_entry = {
            "id": item.id,
            "title": item.title,
            "model": model_name,
            "status": "error",
            "src_dims": [src_im.width, src_im.height],
            "src_artifact_path": f"pilot_qa/{src_rel}",
            "error": str(exc)[:220],
        }
        results.append(err_entry)

      pilot_writer.write(
          _build_payload(in_progress=(idx < total)), terminal=False
      )
      if on_result_cb is not None:
        on_result_cb(results[-1])
      if progress_cb is not None:
        if short_title:
          done_msg = f"Upscaled {idx}/{total}: SKU {item.id} — {short_title}"
        else:
          done_msg = f"Upscaled {idx}/{total}: SKU {item.id}"
        progress_cb({
            "phase": "pilot_upscale",
            "message": done_msg,
            "current": idx,
            "total": total,
            "percent": int((idx / total) * 100),
            "current_item": item_meta,
        })

    if reusable_records:
      store.upsert_results_jsonl("step4_upscale", reusable_records)

    payload = _build_payload(in_progress=False)
    pilot_writer.write(payload, terminal=True)
    completed_normally = True
    return payload
  finally:
    if not completed_normally:
      try:
        pilot_writer.write(_build_payload(in_progress=False), terminal=True)
      except Exception:
        logger.exception("Failed flushing terminal upscale pilot state")


def run_generation_pilot(
    items: list[CatalogItem],
    store: GcsRunStore,
    vertex_client: Any,
    model_name: str,
    target_w: int,
    target_h: int,
    fit_mode: str = "pad",
    pilot_count: int = 10,
    check_dns: bool = True,
    progress_cb: Callable[[dict[str, Any]], None] | None = None,
    on_result_cb: Callable[[dict[str, Any]], None] | None = None,
    pilot_write_throttle_sec: float = 1.2,
    clock: Callable[[], float] | None = None,
    sleep_fn: Callable[[float], None] | None = None,
    timer_factory: (
        Callable[[float, Callable[[], None]], CancellableTimer] | None
    ) = None,
    prompt_config: dict[str, Any] | None = None,
) -> dict[str, Any]:
  """Runs real-time Step 3A Additional & Lifestyle Generation Pilot.

  Args:
    items: Probed catalog items to filter for generation candidates.
    store: Backing GCS run store for pilot previews and finalized outputs.
    vertex_client: Initialized google-genai client.
    model_name: Gemini image generation model identifier.
    target_w: Output image width in pixels.
    target_h: Output image height in pixels.
    fit_mode: Aspect fitting mode (`pad` or `crop`).
    pilot_count: Maximum number of SKUs to process in the pilot.
    check_dns: Whether to validate resolved public IP addresses (SSRF guard).
    progress_cb: Optional callback receiving progress event dicts (`phase`,
      `message`, `current`, `total`, `percent`, `current_item`); passing None
      disables progress events.
    on_result_cb: Optional callback invoked with each SKU entry after an asset
      completes; passing None skips per-item notifications.
    pilot_write_throttle_sec: Minimum GCS write interval for incremental
      `state/pilot_generate.json` persistence.
    clock: Optional monotonic clock callable for deterministic throttling;
      passing None defaults to `time.monotonic`.
    sleep_fn: Optional sleep callable used before terminal flush; passing None
      defaults to `time.sleep`.
    timer_factory: Optional factory returning a `CancellableTimer` for
      trailing-edge flushes; passing None defaults to daemon `threading.Timer`.
    prompt_config: Optional global prompt configuration overriding built-in
      defaults.

  Returns:
    Final pilot generation summary dictionary persisted to GCS.
  """
  candidates = [
      it
      for it in items
      if it.src_dims is not None
      and (it.missing_add_count > 0 or it.needs_lifestyle)
  ]
  selected = candidates[: max(1, int(pilot_count))] if candidates else []
  if not selected:
    if progress_cb is not None:
      progress_cb({
          "phase": "pilot_generate",
          "message": "No additional or lifestyle images needed.",
          "current": 0,
          "total": 0,
          "percent": 100,
      })
    return {
        "step": "generate",
        "model": model_name,
        "count": 0,
        "total_cost_usd": 0.0,
        "results": [],
        "message": "No additional or lifestyle images needed.",
    }

  planned: list[tuple[CatalogItem, list[_PlannedPilotAsset]]] = []
  for item in selected:
    sid = unique_filename_id(item.id)
    jobs_to_run: list[_PlannedPilotAsset] = []
    if item.needs_lifestyle:
      jobs_to_run.append(
          _PlannedPilotAsset(
              asset_kind="lifestyle",
              task_key=f"{item.id}::lifestyle",
              step_name="step5_lifestyle",
              prompt=build_lifestyle_prompt(item, prompt_config),
              final_rel=f"lifestyle/{sid}_lifestyle_{target_w}x{target_h}.jpg",
              slot_idx=1,
              asset_label="Lifestyle scene",
          )
      )
    if item.missing_add_count > 0:
      jobs_to_run.append(
          _PlannedPilotAsset(
              asset_kind="additional_1",
              task_key=f"{item.id}::additional_1",
              step_name="step5_additional",
              prompt=build_additional_prompt(item, 0, prompt_config),
              final_rel=(
                  f"additional/{sid}_additional_1_{target_w}x{target_h}.jpg"
              ),
              slot_idx=1,
              asset_label="Additional studio 1",
          )
      )
    planned.append((item, jobs_to_run))

  total_tasks = max(1, sum(len(jobs) for _, jobs in planned))

  sess = make_http_session(pool_size=16)
  pacer = RatePacer(30)
  total_cost = 0.0
  total_in_tok = 0
  total_out_tok = 0
  reusable_records: list[dict[str, Any]] = []
  results: list[dict[str, Any]] = []
  wall_t0 = time.perf_counter()
  task_idx = 0
  pilot_writer = ThrottledJsonWriter(
      store,
      "state/pilot_generate.json",
      min_interval_sec=pilot_write_throttle_sec,
      clock=clock,
      sleep_fn=sleep_fn,
      timer_factory=timer_factory,
  )

  def _build_payload(in_progress: bool) -> dict[str, Any]:
    return {
        "step": "generate",
        "model": model_name,
        "target_w": target_w,
        "target_h": target_h,
        "fit_mode": fit_mode,
        "count": len(results),
        "total_planned_tasks": total_tasks,
        "ok_assets": len(reusable_records),
        "in_progress": in_progress,
        "wall_sec": round(time.perf_counter() - wall_t0, 2),
        "in_tokens": total_in_tok,
        "out_tokens": total_out_tok,
        "total_cost_usd": round(total_cost, 6),
        "results": list(results),
    }

  pilot_writer.write(_build_payload(in_progress=True), terminal=False)
  completed_normally = False
  try:
    for item, jobs_to_run in planned:
      sid = unique_filename_id(item.id)
      short_title = _short_title(item.title)
      try:
        src_im = download_pil_rgb(item.image_link, sess, check_dns=check_dns)
        src_rel = f"src/{sid}_orig.jpg"
        store.save_pilot_jpeg(_encode_jpeg_bytes(src_im, quality=88), src_rel)
      except Exception as exc:
        task_idx += len(jobs_to_run)
        err_entry = {
            "id": item.id,
            "title": item.title,
            "prompt_profile": item.prompt_profile,
            "gpc_resolved": item.gpc_resolved,
            "status": "error",
            "error": f"Source download failed: {str(exc)[:180]}",
            "assets": [],
        }
        results.append(err_entry)
        pilot_writer.write(
            _build_payload(in_progress=(task_idx < total_tasks)), terminal=False
        )
        if on_result_cb is not None:
          on_result_cb(err_entry)
        if progress_cb is not None:
          progress_cb({
              "phase": "pilot_generate",
              "message": (
                  f"Skipped SKU {item.id} ({task_idx}/{total_tasks}): source"
                  " download failed"
              ),
              "current": task_idx,
              "total": total_tasks,
              "percent": int((task_idx / total_tasks) * 100),
              "current_item": {
                  "sku_id": item.id,
                  "title": short_title,
                  "asset_label": "Source image",
              },
          })
        continue

      sku_entry: dict[str, Any] = {
          "id": item.id,
          "title": item.title,
          "model": model_name,
          "prompt_profile": item.prompt_profile,
          "profile_label": get_profile_label(
              item.prompt_profile, prompt_config
          ),
          "gpc_resolved": item.gpc_resolved,
          "src_dims": [src_im.width, src_im.height],
          "src_artifact_path": f"pilot_qa/{src_rel}",
          "assets": [],
      }
      results.append(sku_entry)

      for planned_asset in jobs_to_run:
        task_idx += 1
        item_meta = {
            "sku_id": item.id,
            "title": short_title,
            "asset_label": planned_asset.asset_label,
        }
        if progress_cb is not None:
          if short_title:
            msg = (
                f"Generating {task_idx}/{total_tasks}: SKU {item.id} —"
                f" {planned_asset.asset_label} ({short_title})"
            )
          else:
            msg = (
                f"Generating {task_idx}/{total_tasks}: SKU {item.id} —"
                f" {planned_asset.asset_label}"
            )
          progress_cb({
              "phase": "pilot_generate",
              "message": msg,
              "current": task_idx,
              "total": total_tasks,
              "percent": int(((task_idx - 1) / total_tasks) * 100),
              "current_item": item_meta,
          })

        try:
          t0 = time.perf_counter()
          raw_bytes, in_tok, out_tok, usd = _call_gemini_image_online_raw(
              vertex_client,
              model_name,
              src_im,
              planned_asset.prompt,
              target_w,
              target_h,
              pacer=pacer,
          )
          api_sec = pacer.last_api_s or (time.perf_counter() - t0)
          jpeg_bytes, out_dims = resize_image_bytes_to_jpeg(
              raw_bytes, target_w, target_h, fit_mode=fit_mode, quality=92
          )
          pilot_rel = (
              f"step5_generate/{sid}_{model_name}_"
              f"{planned_asset.asset_kind}.jpg"
          )
          store.save_pilot_jpeg(jpeg_bytes, pilot_rel)
          gcs_uri = store.save_final_jpeg(jpeg_bytes, planned_asset.final_rel)
          jpeg_sha256 = hashlib.sha256(jpeg_bytes).hexdigest()

          total_cost += usd
          total_in_tok += in_tok
          total_out_tok += out_tok

          reusable_records.append({
              "task_key": planned_asset.task_key,
              "id": item.id,
              "title": item.title,
              "step": planned_asset.step_name,
              "slot_index": planned_asset.slot_idx,
              "model": model_name,
              "status": "ok",
              "source": "pilot",
              "target_w": target_w,
              "target_h": target_h,
              "fit_mode": fit_mode,
              "prompt_hash": short_sha(planned_asset.prompt, 16),
              "jpeg_sha256": jpeg_sha256,
              "in_tokens": in_tok,
              "out_tokens": out_tok,
              "cost_usd": round(usd, 6),
              "gcs_path": gcs_uri,
              "rel_subpath": planned_asset.final_rel,
          })
          sku_entry["assets"].append({
              "asset_type": planned_asset.asset_kind,
              "status": "ok",
              "out_dims": [out_dims[0], out_dims[1]],
              "api_sec": round(api_sec, 2),
              "in_tokens": in_tok,
              "out_tokens": out_tok,
              "cost_usd": round(usd, 6),
              "out_artifact_path": f"pilot_qa/{pilot_rel}",
              "gcs_path": gcs_uri,
          })
        except Exception as exc:
          sku_entry["assets"].append({
              "asset_type": planned_asset.asset_kind,
              "status": "error",
              "error": str(exc)[:220],
          })

        pilot_writer.write(
            _build_payload(in_progress=(task_idx < total_tasks)), terminal=False
        )
        if on_result_cb is not None:
          on_result_cb(sku_entry)
        if progress_cb is not None:
          if short_title:
            done_msg = (
                f"Generated {task_idx}/{total_tasks}: SKU {item.id} —"
                f" {planned_asset.asset_label} ({short_title})"
            )
          else:
            done_msg = (
                f"Generated {task_idx}/{total_tasks}: SKU {item.id} —"
                f" {planned_asset.asset_label}"
            )
          progress_cb({
              "phase": "pilot_generate",
              "message": done_msg,
              "current": task_idx,
              "total": total_tasks,
              "percent": int((task_idx / total_tasks) * 100),
              "current_item": item_meta,
          })

    if reusable_records:
      store.upsert_results_jsonl("step5_generate", reusable_records)

    payload = _build_payload(in_progress=False)
    pilot_writer.write(payload, terminal=True)
    completed_normally = True
    return payload
  finally:
    if not completed_normally:
      try:
        pilot_writer.write(_build_payload(in_progress=False), terminal=True)
      except Exception:
        logger.exception("Failed flushing terminal generation pilot state")


def build_upscale_task_specs(
    items: list[CatalogItem],
    target_w: int,
    target_h: int,
    scope: str = "all",
    max_items: int = 0,
    prompt_config: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
  """Constructs Main Image Upscaling task specifications."""
  if scope == "at_risk_500":
    pool = [it for it in items if it.at_risk_500]
  else:
    pool = [it for it in items if it.needs_upscale]
  if max_items > 0:
    pool = pool[:max_items]

  upscale_prompt = get_upscale_prompt(prompt_config)
  prompt_hash = short_sha(upscale_prompt, 16)
  default_prompt_hash = short_sha(UPSCALE_PROMPT, 16)
  specs: list[dict[str, Any]] = []
  for item in pool:
    sid = unique_filename_id(item.id)
    specs.append({
        "task_key": f"{item.id}::main_upscale",
        "id": item.id,
        "title": item.title,
        "image_link": item.image_link,
        "step": "step4_main_upscale",
        "slot_index": 1,
        "prompt": upscale_prompt,
        "prompt_hash": prompt_hash,
        "default_prompt_hash": default_prompt_hash,
        "rel_subpath": f"main_upscaled/{sid}_{target_w}x{target_h}.jpg",
    })
  return specs


def build_generation_task_specs(
    items: list[CatalogItem],
    target_w: int,
    target_h: int,
    generate_lifestyle: bool = True,
    generate_additional: bool = True,
    max_items: int = 0,
    prompt_config: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
  """Constructs Additional (3+) and Lifestyle generation task specifications."""
  eligible = [it for it in items if it.src_dims is not None]
  if max_items > 0:
    eligible = eligible[:max_items]

  specs: list[dict[str, Any]] = []
  for item in eligible:
    sid = unique_filename_id(item.id)
    is_builtin_profile = item.prompt_profile in CATEGORY_PROMPT_PROFILES
    if generate_lifestyle and item.needs_lifestyle:
      prompt = build_lifestyle_prompt(item, prompt_config)
      default_hash = (
          short_sha(build_lifestyle_prompt(item, None), 16)
          if is_builtin_profile
          else ""
      )
      specs.append({
          "task_key": f"{item.id}::lifestyle",
          "id": item.id,
          "title": item.title,
          "image_link": item.image_link,
          "step": "step5_lifestyle",
          "slot_index": 1,
          "prompt": prompt,
          "prompt_hash": short_sha(prompt, 16),
          "default_prompt_hash": default_hash,
          "rel_subpath": f"lifestyle/{sid}_lifestyle_{target_w}x{target_h}.jpg",
      })
    if generate_additional:
      net_angles = compute_net_additional_angles(
          item, generating_lifestyle=generate_lifestyle
      )
      for slot_idx in range(net_angles):
        prompt = build_additional_prompt(item, slot_idx, prompt_config)
        default_hash = (
            short_sha(build_additional_prompt(item, slot_idx, None), 16)
            if is_builtin_profile
            else ""
        )
        specs.append({
            "task_key": f"{item.id}::additional_{slot_idx + 1}",
            "id": item.id,
            "title": item.title,
            "image_link": item.image_link,
            "step": "step5_additional",
            "slot_index": slot_idx + 1,
            "prompt": prompt,
            "prompt_hash": short_sha(prompt, 16),
            "default_prompt_hash": default_hash,
            "rel_subpath": (
                f"additional/{sid}_additional_{slot_idx + 1}_"
                f"{target_w}x{target_h}.jpg"
            ),
        })
  return specs


def _supersede_upscale_batch_state(
    store: GcsRunStore,
    superseded_by: str = MODEL_LANCZOS,
) -> int:
  """Archives stale Step 2B Gemini batch jobs when Lanczos takes over.

  When a run previously submitted a Gemini Platform Batch job for
  `step4_upscale` and later executes `$0.00` Pillow Lanczos, leaving non-empty
  `jobs` in `state/step4_upscale_batch_state.json` keeps
  `poll_and_unpack_batch_step` and `collect_status_and_export` blocked on stale
  `JOB_STATE_RUNNING` or `JOB_STATE_FAILED` shards and lets late-finishing
  Gemini shards overwrite Lanczos JPEGs.

  Archiving prior `jobs` into `superseded_jobs` and clearing `jobs` to `[]`
  transitions persisted batch state to `not_submitted` without modifying
  historical cost entries in `results/step4_upscale_results.jsonl`. When no
  batch state file exists or `jobs` is already empty, this is a no-op so
  pure-Lanczos runs never create a spurious batch state file.

  Args:
    store: Backing GCS run store.
    superseded_by: Execution mode superseding the prior Gemini batch jobs.

  Returns:
    Number of prior job entries archived into `superseded_jobs`.
  """
  state_rel = "state/step4_upscale_batch_state.json"
  existing_state = store.read_json(state_rel)
  if not isinstance(existing_state, dict):
    return 0
  prior_jobs = existing_state.get("jobs")
  if not isinstance(prior_jobs, list) or not prior_jobs:
    return 0

  superseded_at = utc_now_iso()
  existing_superseded = existing_state.get("superseded_jobs")
  superseded_history: list[dict[str, Any]] = (
      list(existing_superseded) if isinstance(existing_superseded, list) else []
  )
  for job in prior_jobs:
    archived_job = dict(job) if isinstance(job, dict) else {"raw_job": job}
    archived_job["superseded_at"] = superseded_at
    archived_job["superseded_by"] = superseded_by
    superseded_history.append(archived_job)

  updated_state = dict(existing_state)
  updated_state["jobs"] = []
  updated_state["superseded_jobs"] = superseded_history
  updated_state["superseded_at"] = superseded_at
  updated_state["superseded_by"] = superseded_by
  store.write_json(state_rel, updated_state)
  logger.info(
      "Superseded %d stale step4_upscale batch job(s) with %s.",
      len(prior_jobs),
      superseded_by,
  )
  return len(prior_jobs)


def run_lanczos_batch(
    task_specs: list[dict[str, Any]],
    store: GcsRunStore,
    target_w: int,
    target_h: int,
    fit_mode: str = "pad",
    force_resubmit: bool = False,
    retry_failed_only: bool = False,
    max_workers: int = 32,
    check_dns: bool = True,
    progress_cb: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
  """Runs $0.00 Pillow Lanczos resizing concurrently and saves results to GCS.

  Because Step 2B batch state (`state/step4_upscale_batch_state.json`) is
  run-global, any non-empty prior Gemini batch `jobs` are archived into
  `superseded_jobs` and cleared to `[]` across both the normal processing path
  and the all-reused (`not todo`) fast-path (including `retry_failed_only` runs)
  while preserving historical cost records in
  `results/step4_upscale_results.jsonl`.

  Args:
    task_specs: Main image upscaling task specifications.
    store: Backing GCS run store.
    target_w: Target width in pixels.
    target_h: Target height in pixels.
    fit_mode: Aspect fitting mode (`pad` or `crop`).
    force_resubmit: When True (and not `retry_failed_only`), reprocesses all
      tasks instead of reusing prior successes.
    retry_failed_only: When True, skips previously succeeded task keys.
    max_workers: Maximum concurrent worker threads.
    check_dns: Whether to validate resolved public IP addresses (SSRF guard).
    progress_cb: Optional callback receiving progress event dicts (`phase`,
      `message`, `current`, `total`); passing None disables progress events.

  Returns:
    Summary dictionary with reused, succeeded, error counts, elapsed time, and
    superseded prior Gemini batch job count.
  """
  reusable = (
      set()
      if (force_resubmit and not retry_failed_only)
      else store.load_reusable_completed_task_keys(
          "step4_upscale", MODEL_LANCZOS, target_w, target_h, fit_mode
      )
  )
  todo = [t for t in task_specs if t["task_key"] not in reusable]
  if not todo:
    superseded_count = _supersede_upscale_batch_state(store)
    if progress_cb is not None:
      progress_cb({
          "phase": "lanczos_upscaling",
          "message": (
              f"All main images already upscaled ({len(task_specs)} reused)."
          ),
          "current": len(task_specs),
          "total": len(task_specs),
          "percent": 100,
          "force": True,
      })
    return {
        "mode": MODEL_LANCZOS,
        "status": "complete",
        "reused_count": len(task_specs),
        "processed_count": 0,
        "ok_count": 0,
        "error_count": 0,
        "cost_usd": 0.0,
        "superseded_batch_jobs": superseded_count,
    }

  t0 = time.perf_counter()
  sess = make_http_session(pool_size=max_workers + 8)
  records: list[dict[str, Any]] = []
  lock = threading.Lock()
  cb_lock = threading.Lock()
  total_todo = len(todo)

  if progress_cb is not None:
    progress_cb({
        "phase": "lanczos_upscaling",
        "message": (
            f"Upscaling main images with Pillow Lanczos (0/{total_todo})..."
        ),
        "current": 0,
        "total": total_todo,
    })

  def _resize_one(spec: dict[str, Any]) -> None:
    try:
      src_im = download_pil_rgb(spec["image_link"], sess, check_dns=check_dns)
      final_im = fit_to_target(src_im, target_w, target_h, fit_mode)
      jpeg_bytes = _encode_jpeg_bytes(final_im, quality=92)
      gcs_uri = store.save_final_jpeg(jpeg_bytes, spec["rel_subpath"])
      rec = {
          "task_key": spec["task_key"],
          "id": spec["id"],
          "title": spec["title"],
          "step": spec["step"],
          "slot_index": spec["slot_index"],
          "model": MODEL_LANCZOS,
          "status": "ok",
          "source": "lanczos",
          "target_w": target_w,
          "target_h": target_h,
          "fit_mode": fit_mode,
          "prompt_hash": "",
          "jpeg_sha256": hashlib.sha256(jpeg_bytes).hexdigest(),
          "in_tokens": 0,
          "out_tokens": 0,
          "cost_usd": 0.0,
          "gcs_path": gcs_uri,
          "rel_subpath": spec["rel_subpath"],
      }
    except Exception as exc:
      rec = {
          "task_key": spec["task_key"],
          "id": spec["id"],
          "title": spec["title"],
          "step": spec["step"],
          "slot_index": spec["slot_index"],
          "model": MODEL_LANCZOS,
          "status": f"error: {str(exc)[:200]}",
          "source": "lanczos",
          "target_w": target_w,
          "target_h": target_h,
          "fit_mode": fit_mode,
          "prompt_hash": "",
          "jpeg_sha256": "",
          "in_tokens": 0,
          "out_tokens": 0,
          "cost_usd": 0.0,
          "gcs_path": "",
          "rel_subpath": spec["rel_subpath"],
      }
    with lock:
      records.append(rec)
    if progress_cb is not None:
      with cb_lock:
        with lock:
          done = len(records)
        progress_cb({
            "phase": "lanczos_upscaling",
            "message": (
                "Upscaling main images with Pillow Lanczos"
                f" ({done}/{total_todo})..."
            ),
            "current": done,
            "total": total_todo,
        })

  with cf.ThreadPoolExecutor(max_workers=max_workers) as executor:
    list(executor.map(_resize_one, todo))

  store.upsert_results_jsonl("step4_upscale", records)
  superseded_count = _supersede_upscale_batch_state(store)
  ok_cnt = sum(1 for r in records if r["status"] == "ok")
  return {
      "mode": MODEL_LANCZOS,
      "status": "complete",
      "reused_count": len(task_specs) - len(todo),
      "processed_count": len(records),
      "ok_count": ok_cnt,
      "error_count": len(records) - ok_cnt,
      "wall_sec": round(time.perf_counter() - t0, 2),
      "cost_usd": 0.0,
      "superseded_batch_jobs": superseded_count,
  }


def build_and_submit_vertex_batch(
    step_tag: str,
    model_name: str,
    task_specs: list[dict[str, Any]],
    vertex_client: Any,
    store: GcsRunStore,
    target_w: int,
    target_h: int,
    fit_mode: str = "pad",
    force_resubmit: bool = False,
    retry_failed_only: bool = False,
    check_dns: bool = True,
    progress_cb: Callable[[dict[str, Any]], None] | None = None,
    project_id: str = "",
) -> dict[str, Any]:
  """Stages inputs, deduplicates requests, shards JSONL <=150k, and submits.

  Supports three submission modes:
    - Default (force_resubmit=False, retry_failed_only=False): returns existing
      batch state idempotently if already submitted; otherwise skips already
      completed pilot/previous task keys.
    - retry_failed_only=True: preserves every task_key with status == 'ok' in
      results/<step_tag>_results.jsonl and submits a new Gemini Platform Batch
      job strictly for missing or previously failed task keys (avoiding
      re-billing).
    - force_resubmit=True: clears reusable skip filter and submits all tasks.

  Args:
    step_tag: Pipeline step identifier (`step4_upscale` or `step5_generate`).
    model_name: Gemini Platform image model identifier.
    task_specs: Task specifications generated for the batch step.
    vertex_client: Initialized google-genai client.
    store: Backing GCS run store.
    target_w: Target width in pixels.
    target_h: Target height in pixels.
    fit_mode: Aspect fitting mode (`pad` or `crop`).
    force_resubmit: Whether to ignore reusable results and resubmit all tasks.
    retry_failed_only: Whether to submit only missing or failed task keys.
    check_dns: Whether to validate resolved public IP addresses (SSRF guard).
    progress_cb: Optional callback receiving progress event dicts (`phase`,
      `message`, `current`, `total`); passing None disables progress events.
    project_id: Optional GCP project ID used to build Cloud Console links.

  Returns:
    Batch submission summary dictionary including persisted GCS state metadata.
  """
  if progress_cb is not None:
    progress_cb({
        "phase": "starting",
        "message": "Preparing batch tasks...",
        "current": 0,
        "total": 0,
        "force": True,
    })

  state_rel = f"state/{step_tag}_batch_state.json"
  existing_state = store.read_json(state_rel)

  if (
      existing_state
      and existing_state.get("jobs")
      and not force_resubmit
      and not retry_failed_only
  ):
    return {
        "already_submitted": True,
        "state": existing_state,
    }

  expected_prompt_hashes = {
      str(t["task_key"]): str(
          t.get("prompt_hash") or short_sha(str(t.get("prompt") or ""), 16)
      )
      for t in task_specs
  }
  default_prompt_hashes = {
      str(t["task_key"]): str(t["default_prompt_hash"])
      for t in task_specs
      if "default_prompt_hash" in t
  }
  reusable_keys = (
      set()
      if (force_resubmit and not retry_failed_only)
      else store.load_reusable_completed_task_keys(
          step_tag,
          model_name,
          target_w,
          target_h,
          fit_mode,
          expected_prompt_hashes=expected_prompt_hashes,
          default_prompt_hashes=default_prompt_hashes or None,
      )
  )
  remaining_specs = [
      t for t in task_specs if t["task_key"] not in reusable_keys
  ]
  skipped_reused = len(task_specs) - len(remaining_specs)

  if not remaining_specs:
    return {
        "already_complete": True,
        "reused_count": skipped_reused,
        "submitted_count": 0,
        "state": existing_state,
    }

  url_to_gcs, failed_staging = store.stage_unique_sources(
      [t["image_link"] for t in remaining_specs],
      check_dns=check_dns,
      progress_cb=progress_cb,
  )
  aspect = closest_aspect_ratio(target_w, target_h)
  img_size = pick_vertex_image_size(target_w, target_h, model_name)

  dedup_requests: dict[str, dict[str, Any]] = {}
  for spec in remaining_specs:
    gcs_uri = url_to_gcs.get(spec["image_link"])
    if not gcs_uri:
      continue
    prompt = spec["prompt"]
    req_sig = short_sha(f"{gcs_uri}||{prompt}", 24)
    if req_sig not in dedup_requests:
      dedup_requests[req_sig] = {
          "file_uri": gcs_uri,
          "prompt": prompt,
          "targets": [],
      }
    dedup_requests[req_sig]["targets"].append({
        "task_key": spec["task_key"],
        "id": spec["id"],
        "title": spec["title"],
        "step": spec["step"],
        "slot_index": spec.get("slot_index", 1),
        "prompt_hash": str(spec.get("prompt_hash") or short_sha(prompt, 16)),
        "rel_subpath": spec["rel_subpath"],
    })

  if not dedup_requests:
    raise RuntimeError(
        f"No valid source images could be staged for {step_tag} "
        f"({len(failed_staging)} source download error(s))."
    )

  ts = time.strftime("%Y%m%d_%H%M%S")
  manifest_rel = f"jobs/{step_tag}_{ts}/request_manifest.json"
  store.write_json(
      manifest_rel,
      {sig: entry["targets"] for sig, entry in dedup_requests.items()},
  )

  req_items = list(dedup_requests.items())
  new_jobs_meta: list[dict[str, Any]] = []
  prior_jobs = (
      list(existing_state.get("jobs", []))
      if (retry_failed_only and existing_state)
      else []
  )
  shard_offset = len(prior_jobs)
  total_shards = max(
      1,
      (len(req_items) + MAX_REQUESTS_PER_BATCH_SHARD - 1)
      // MAX_REQUESTS_PER_BATCH_SHARD,
  )

  for local_idx, shard_idx in enumerate(
      range(0, len(req_items), MAX_REQUESTS_PER_BATCH_SHARD), start=1
  ):
    shard_num = shard_offset + local_idx
    chunk = req_items[shard_idx : shard_idx + MAX_REQUESTS_PER_BATCH_SHARD]
    in_rel = f"jobs/{step_tag}_{ts}/input_shard_{shard_num:03d}.jsonl"
    out_prefix_uri = store.gcs_uri(
        f"jobs/{step_tag}_{ts}/output_shard_{shard_num:03d}"
    )

    if progress_cb is not None:
      progress_cb({
          "phase": "building_jsonl",
          "message": (
              "Building & uploading Gemini Platform JSONL shard"
              f" ({local_idx}/{total_shards})..."
          ),
          "current": local_idx,
          "total": total_shards,
          "force": True,
      })

    lines: list[str] = []
    for _, entry in chunk:
      req_obj = {
          "request": {
              "contents": [{
                  "role": "user",
                  "parts": [
                      {
                          "fileData": {
                              "mimeType": "image/jpeg",
                              "fileUri": entry["file_uri"],
                          }
                      },
                      {"text": entry["prompt"]},
                  ],
              }],
              "generationConfig": {
                  "responseModalities": ["IMAGE"],
                  "imageConfig": {
                      "aspectRatio": aspect,
                      "imageSize": img_size,
                  },
              },
          }
      }
      lines.append(json.dumps(req_obj, separators=(",", ":")))

    in_gcs_uri = store.save_bytes(
        in_rel,
        ("\n".join(lines) + "\n").encode("utf-8"),
        content_type="application/jsonl",
    )
    disp_name = f"photosyn_{step_tag}_{ts}_p{shard_num:02d}"

    if progress_cb is not None:
      progress_cb({
          "phase": "submitting_batch",
          "message": (
              "Submitting Gemini Platform Batch job"
              f" (shard {local_idx}/{total_shards})..."
          ),
          "current": local_idx,
          "total": total_shards,
          "force": True,
      })

    batch_job = vertex_client.batches.create(
        model=model_name,
        src={"gcs_uri": [in_gcs_uri], "format": "jsonl"},
        config={
            "display_name": disp_name,
            "dest": {"gcs_uri": out_prefix_uri, "format": "jsonl"},
        },
    )
    job_state = str(getattr(batch_job.state, "value", batch_job.state)).rsplit(
        ".", 1
    )[-1]
    create_time_iso = (
        to_iso_utc(getattr(batch_job, "create_time", None)) or utc_now_iso()
    )
    console_url = build_vertex_batch_console_url(
        batch_job.name, project_id=project_id
    )
    new_jobs_meta.append({
        "shard": shard_num,
        "job_name": batch_job.name,
        "display_name": disp_name,
        "console_url": console_url,
        "input_gcs_uri": in_gcs_uri,
        "dest_gcs_uri": out_prefix_uri,
        "manifest_rel": manifest_rel,
        "model": model_name,
        "target_w": target_w,
        "target_h": target_h,
        "fit_mode": fit_mode,
        "request_count": len(chunk),
        "last_state": job_state,
        "create_time": create_time_iso,
        "processed": False,
        "is_retry": retry_failed_only,
    })

  all_jobs = prior_jobs + new_jobs_meta
  state_payload = {
      "step_tag": step_tag,
      "created_at": ts,
      "model": model_name,
      "target_w": target_w,
      "target_h": target_h,
      "fit_mode": fit_mode,
      "reused_count": skipped_reused,
      "total_sku_tasks": len(remaining_specs),
      "unique_batch_requests": len(dedup_requests),
      "failed_staging_urls": len(failed_staging),
      "manifest_rel": manifest_rel,
      "jobs": all_jobs,
  }
  existing_superseded = (
      existing_state.get("superseded_jobs")
      if isinstance(existing_state, dict)
      else None
  )
  if isinstance(existing_superseded, list) and existing_superseded:
    state_payload["superseded_jobs"] = list(existing_superseded)
  store.write_json(state_rel, state_payload)
  return {
      "already_submitted": False,
      "already_complete": False,
      "reused_count": skipped_reused,
      "submitted_count": len(dedup_requests),
      "failed_staging_urls": failed_staging,
      "state": state_payload,
  }
