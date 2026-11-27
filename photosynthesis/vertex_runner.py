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
"""Vertex AI Gemini image generation pilots, Lanczos worker, and Batch jobs."""

from collections import Counter
import concurrent.futures as cf
import io
import json
import logging
import random
import threading
import time
from typing import Any

from google import genai
from google.genai import types
from photosynthesis.gcs_store import GcsRunStore
from photosynthesis.models import CatalogItem
from photosynthesis.models import closest_aspect_ratio
from photosynthesis.models import compute_net_additional_angles
from photosynthesis.models import compute_usage_cost
from photosynthesis.models import estimate_cost_per_image
from photosynthesis.models import MAX_REQUESTS_PER_BATCH_SHARD
from photosynthesis.models import MODEL_FLASH_IMAGE
from photosynthesis.models import MODEL_LANCZOS
from photosynthesis.models import pick_vertex_image_size
from photosynthesis.models import safe_filename_id
from photosynthesis.models import short_sha
from photosynthesis.prober import download_pil_rgb
from photosynthesis.prober import fit_to_target
from photosynthesis.prober import make_http_session
from photosynthesis.prompts import build_additional_prompt
from photosynthesis.prompts import build_lifestyle_prompt
from photosynthesis.prompts import get_profile_label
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
  """Creates a Vertex AI google-genai client targeting location='global'."""
  if not project or not project.strip():
    raise ValueError("GCP project ID is required to initialize Vertex AI.")
  return genai.Client(
      vertexai=True,
      project=project.strip(),
      location="global",
      credentials=credentials,
  )


def preflight_check_models(
    vertex_client: Any, models: list[str]
) -> dict[str, dict[str, Any]]:
  """Probes each actually selected Gemini model on Vertex AI."""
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
          "message": "Vertex AI client is not initialized.",
      }
      continue
    try:
      vertex_client.models.generate_content(
          model=model_name, contents="Reply with OK."
      )
      results[model_name] = {
          "ok": True,
          "message": f"Model '{model_name}' reachable on Vertex AI (global).",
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
    upscale_model: str = MODEL_FLASH_IMAGE,
    generation_model: str = MODEL_FLASH_IMAGE,
    pilot_count: int = 10,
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
      gen_pairs.add((item.image_link, build_lifestyle_prompt(item)))

    net_angles = compute_net_additional_angles(
        item, generating_lifestyle=run_generate
    )
    item.missing_add_count = net_angles
    if net_angles > 0:
      additional_candidates += 1
      total_net_add_angles += net_angles
      for slot_idx in range(net_angles):
        gen_pairs.add(
            (item.image_link, build_additional_prompt(item, slot_idx))
        )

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
              "label": get_profile_label(key),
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
  """Calls Vertex AI Gemini online image generation for visual pilot QA."""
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

      out_im = Image.open(io.BytesIO(img_bytes)).convert("RGB")
      in_tok, out_tok, usd = compute_usage_cost(
          getattr(resp, "usage_metadata", None),
          model_name,
          target_w,
          target_h,
          is_batch=False,
      )
      return out_im, in_tok, out_tok, usd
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


def _encode_jpeg_bytes(im: Image.Image, quality: int = 92) -> bytes:
  buf = io.BytesIO()
  im.convert("RGB").save(buf, format="JPEG", quality=quality)
  return buf.getvalue()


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
) -> dict[str, Any]:
  """Runs real-time Step 2A Main Image Upscaling Pilot and caches reusable outputs."""
  candidates = [it for it in items if it.needs_upscale]
  selected = candidates[: max(1, int(pilot_count))] if candidates else []
  if not selected:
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

  for item in selected:
    sid = safe_filename_id(item.id)
    try:
      src_im = download_pil_rgb(item.image_link, sess, check_dns=check_dns)
      src_rel = f"src/{sid}_orig.jpg"
      store.save_pilot_jpeg(_encode_jpeg_bytes(src_im, quality=88), src_rel)
    except Exception as exc:
      results.append({
          "id": item.id,
          "title": item.title,
          "model": model_name,
          "status": "error",
          "error": f"Source download failed: {str(exc)[:180]}",
      })
      continue

    try:
      t0 = time.perf_counter()
      if model_name == MODEL_LANCZOS:
        final_im = fit_to_target(src_im, target_w, target_h, fit_mode)
        in_tok, out_tok, usd = 0, 0, 0.0
        api_sec = time.perf_counter() - t0
      else:
        raw_im, in_tok, out_tok, usd = call_gemini_image_online(
            vertex_client,
            model_name,
            src_im,
            UPSCALE_PROMPT,
            target_w,
            target_h,
            pacer=pacer,
        )
        api_sec = pacer.last_api_s or (time.perf_counter() - t0)
        final_im = fit_to_target(raw_im, target_w, target_h, fit_mode)

      jpeg_bytes = _encode_jpeg_bytes(final_im, quality=92)
      pilot_rel = f"step4_upscale/{sid}_{model_name}.jpg"
      store.save_pilot_jpeg(jpeg_bytes, pilot_rel)
      final_rel = f"main_upscaled/{sid}_{target_w}x{target_h}.jpg"
      gcs_uri = store.save_final_jpeg(jpeg_bytes, final_rel)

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
          "in_tokens": in_tok,
          "out_tokens": out_tok,
          "cost_usd": round(usd, 6),
          "gcs_path": gcs_uri,
          "rel_subpath": final_rel,
      })
      results.append({
          "id": item.id,
          "title": item.title,
          "model": model_name,
          "status": "ok",
          "src_dims": [src_im.width, src_im.height],
          "out_dims": [final_im.width, final_im.height],
          "api_sec": round(api_sec, 2),
          "in_tokens": in_tok,
          "out_tokens": out_tok,
          "cost_usd": round(usd, 6),
          "src_artifact_path": f"pilot_qa/{src_rel}",
          "out_artifact_path": f"pilot_qa/{pilot_rel}",
          "gcs_path": gcs_uri,
      })
    except Exception as exc:
      results.append({
          "id": item.id,
          "title": item.title,
          "model": model_name,
          "status": "error",
          "src_dims": [src_im.width, src_im.height],
          "src_artifact_path": f"pilot_qa/{src_rel}",
          "error": str(exc)[:220],
      })

  if reusable_records:
    store.upsert_results_jsonl("step4_upscale", reusable_records)

  payload = {
      "step": "upscale",
      "model": model_name,
      "target_w": target_w,
      "target_h": target_h,
      "fit_mode": fit_mode,
      "count": len(results),
      "ok_count": len(reusable_records),
      "wall_sec": round(time.perf_counter() - wall_t0, 2),
      "in_tokens": total_in_tok,
      "out_tokens": total_out_tok,
      "total_cost_usd": round(total_cost, 6),
      "results": results,
  }
  store.write_json("state/pilot_upscale.json", payload)
  return payload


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
) -> dict[str, Any]:
  """Runs real-time Step 3A Additional & Lifestyle Generation Pilot."""
  candidates = [
      it
      for it in items
      if it.src_dims is not None
      and (it.missing_add_count > 0 or it.needs_lifestyle)
  ]
  selected = candidates[: max(1, int(pilot_count))] if candidates else []
  if not selected:
    return {
        "step": "generate",
        "model": model_name,
        "count": 0,
        "total_cost_usd": 0.0,
        "results": [],
        "message": "No additional or lifestyle images needed.",
    }

  sess = make_http_session(pool_size=16)
  pacer = RatePacer(30)
  total_cost = 0.0
  total_in_tok = 0
  total_out_tok = 0
  reusable_records: list[dict[str, Any]] = []
  results: list[dict[str, Any]] = []
  wall_t0 = time.perf_counter()

  for item in selected:
    sid = safe_filename_id(item.id)
    try:
      src_im = download_pil_rgb(item.image_link, sess, check_dns=check_dns)
      src_rel = f"src/{sid}_orig.jpg"
      store.save_pilot_jpeg(_encode_jpeg_bytes(src_im, quality=88), src_rel)
    except Exception as exc:
      results.append({
          "id": item.id,
          "title": item.title,
          "prompt_profile": item.prompt_profile,
          "gpc_resolved": item.gpc_resolved,
          "status": "error",
          "error": f"Source download failed: {str(exc)[:180]}",
          "assets": [],
      })
      continue

    sku_entry: dict[str, Any] = {
        "id": item.id,
        "title": item.title,
        "model": model_name,
        "prompt_profile": item.prompt_profile,
        "profile_label": get_profile_label(item.prompt_profile),
        "gpc_resolved": item.gpc_resolved,
        "src_dims": [src_im.width, src_im.height],
        "src_artifact_path": f"pilot_qa/{src_rel}",
        "assets": [],
    }

    jobs_to_run: list[tuple[str, str, str, str, str, int]] = []
    if item.needs_lifestyle:
      jobs_to_run.append((
          "lifestyle",
          f"{item.id}::lifestyle",
          "step5_lifestyle",
          build_lifestyle_prompt(item),
          f"lifestyle/{sid}_lifestyle_{target_w}x{target_h}.jpg",
          1,
      ))
    if item.missing_add_count > 0:
      jobs_to_run.append((
          "additional_1",
          f"{item.id}::additional_1",
          "step5_additional",
          build_additional_prompt(item, 0),
          f"additional/{sid}_additional_1_{target_w}x{target_h}.jpg",
          1,
      ))

    for asset_kind, tkey, step_name, prompt, final_rel, slot_idx in jobs_to_run:
      try:
        t0 = time.perf_counter()
        raw_im, in_tok, out_tok, usd = call_gemini_image_online(
            vertex_client,
            model_name,
            src_im,
            prompt,
            target_w,
            target_h,
            pacer=pacer,
        )
        api_sec = pacer.last_api_s or (time.perf_counter() - t0)
        final_im = fit_to_target(raw_im, target_w, target_h, fit_mode)
        jpeg_bytes = _encode_jpeg_bytes(final_im, quality=92)
        pilot_rel = f"step5_generate/{sid}_{model_name}_{asset_kind}.jpg"
        store.save_pilot_jpeg(jpeg_bytes, pilot_rel)
        gcs_uri = store.save_final_jpeg(jpeg_bytes, final_rel)

        total_cost += usd
        total_in_tok += in_tok
        total_out_tok += out_tok

        reusable_records.append({
            "task_key": tkey,
            "id": item.id,
            "title": item.title,
            "step": step_name,
            "slot_index": slot_idx,
            "model": model_name,
            "status": "ok",
            "source": "pilot",
            "target_w": target_w,
            "target_h": target_h,
            "fit_mode": fit_mode,
            "in_tokens": in_tok,
            "out_tokens": out_tok,
            "cost_usd": round(usd, 6),
            "gcs_path": gcs_uri,
            "rel_subpath": final_rel,
        })
        sku_entry["assets"].append({
            "asset_type": asset_kind,
            "status": "ok",
            "out_dims": [final_im.width, final_im.height],
            "api_sec": round(api_sec, 2),
            "in_tokens": in_tok,
            "out_tokens": out_tok,
            "cost_usd": round(usd, 6),
            "out_artifact_path": f"pilot_qa/{pilot_rel}",
            "gcs_path": gcs_uri,
        })
      except Exception as exc:
        sku_entry["assets"].append({
            "asset_type": asset_kind,
            "status": "error",
            "error": str(exc)[:220],
        })

    results.append(sku_entry)

  if reusable_records:
    store.upsert_results_jsonl("step5_generate", reusable_records)

  payload = {
      "step": "generate",
      "model": model_name,
      "target_w": target_w,
      "target_h": target_h,
      "fit_mode": fit_mode,
      "count": len(results),
      "ok_assets": len(reusable_records),
      "wall_sec": round(time.perf_counter() - wall_t0, 2),
      "in_tokens": total_in_tok,
      "out_tokens": total_out_tok,
      "total_cost_usd": round(total_cost, 6),
      "results": results,
  }
  store.write_json("state/pilot_generate.json", payload)
  return payload


def build_upscale_task_specs(
    items: list[CatalogItem],
    target_w: int,
    target_h: int,
    scope: str = "all",
    max_items: int = 0,
) -> list[dict[str, Any]]:
  """Constructs Main Image Upscaling task specifications."""
  if scope == "at_risk_500":
    pool = [it for it in items if it.at_risk_500]
  else:
    pool = [it for it in items if it.needs_upscale]
  if max_items > 0:
    pool = pool[:max_items]

  specs: list[dict[str, Any]] = []
  for item in pool:
    sid = safe_filename_id(item.id)
    specs.append({
        "task_key": f"{item.id}::main_upscale",
        "id": item.id,
        "title": item.title,
        "image_link": item.image_link,
        "step": "step4_main_upscale",
        "slot_index": 1,
        "prompt": UPSCALE_PROMPT,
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
) -> list[dict[str, Any]]:
  """Constructs Additional (3+) and Lifestyle generation task specifications."""
  eligible = [it for it in items if it.src_dims is not None]
  if max_items > 0:
    eligible = eligible[:max_items]

  specs: list[dict[str, Any]] = []
  for item in eligible:
    sid = safe_filename_id(item.id)
    if generate_lifestyle and item.needs_lifestyle:
      specs.append({
          "task_key": f"{item.id}::lifestyle",
          "id": item.id,
          "title": item.title,
          "image_link": item.image_link,
          "step": "step5_lifestyle",
          "slot_index": 1,
          "prompt": build_lifestyle_prompt(item),
          "rel_subpath": f"lifestyle/{sid}_lifestyle_{target_w}x{target_h}.jpg",
      })
    if generate_additional:
      net_angles = compute_net_additional_angles(
          item, generating_lifestyle=generate_lifestyle
      )
      for slot_idx in range(net_angles):
        specs.append({
            "task_key": f"{item.id}::additional_{slot_idx + 1}",
            "id": item.id,
            "title": item.title,
            "image_link": item.image_link,
            "step": "step5_additional",
            "slot_index": slot_idx + 1,
            "prompt": build_additional_prompt(item, slot_idx),
            "rel_subpath": (
                f"additional/{sid}_additional_{slot_idx + 1}_"
                f"{target_w}x{target_h}.jpg"
            ),
        })
  return specs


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
) -> dict[str, Any]:
  """Runs $0.00 Pillow Lanczos resizing concurrently and saves results to GCS."""
  reusable = (
      set()
      if (force_resubmit and not retry_failed_only)
      else store.load_reusable_completed_task_keys(
          "step4_upscale", MODEL_LANCZOS, target_w, target_h, fit_mode
      )
  )
  todo = [t for t in task_specs if t["task_key"] not in reusable]
  if not todo:
    return {
        "mode": MODEL_LANCZOS,
        "status": "complete",
        "reused_count": len(task_specs),
        "processed_count": 0,
        "ok_count": 0,
        "error_count": 0,
        "cost_usd": 0.0,
    }

  t0 = time.perf_counter()
  sess = make_http_session(pool_size=max_workers + 8)
  records: list[dict[str, Any]] = []
  lock = threading.Lock()

  def _resize_one(spec: dict[str, Any]) -> None:
    try:
      src_im = download_pil_rgb(spec["image_link"], sess, check_dns=check_dns)
      final_im = fit_to_target(src_im, target_w, target_h, fit_mode)
      gcs_uri = store.save_final_jpeg(
          _encode_jpeg_bytes(final_im, quality=92), spec["rel_subpath"]
      )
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
          "in_tokens": 0,
          "out_tokens": 0,
          "cost_usd": 0.0,
          "gcs_path": "",
          "rel_subpath": spec["rel_subpath"],
      }
    with lock:
      records.append(rec)

  with cf.ThreadPoolExecutor(max_workers=max_workers) as executor:
    list(executor.map(_resize_one, todo))

  store.upsert_results_jsonl("step4_upscale", records)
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
) -> dict[str, Any]:
  """Stages inputs, deduplicates requests, shards JSONL <=150k, and submits.

  Supports three submission modes:
    - Default (force_resubmit=False, retry_failed_only=False): returns existing
      batch state idempotently if already submitted; otherwise skips already
      completed pilot/previous task keys.
    - retry_failed_only=True: preserves every task_key with status == 'ok' in
      results/<step_tag>_results.jsonl and submits a new Vertex AI Batch job
      strictly for missing or previously failed task keys (avoiding re-billing).
    - force_resubmit=True: clears reusable skip filter and submits all tasks.
  """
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

  reusable_keys = (
      set()
      if (force_resubmit and not retry_failed_only)
      else store.load_reusable_completed_task_keys(
          step_tag, model_name, target_w, target_h, fit_mode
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
      [t["image_link"] for t in remaining_specs], check_dns=check_dns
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

  for shard_idx in range(0, len(req_items), MAX_REQUESTS_PER_BATCH_SHARD):
    shard_num = shard_offset + (shard_idx // MAX_REQUESTS_PER_BATCH_SHARD) + 1
    chunk = req_items[shard_idx : shard_idx + MAX_REQUESTS_PER_BATCH_SHARD]
    in_rel = f"jobs/{step_tag}_{ts}/input_shard_{shard_num:03d}.jsonl"
    out_prefix_uri = store.gcs_uri(
        f"jobs/{step_tag}_{ts}/output_shard_{shard_num:03d}"
    )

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
    new_jobs_meta.append({
        "shard": shard_num,
        "job_name": batch_job.name,
        "display_name": disp_name,
        "input_gcs_uri": in_gcs_uri,
        "dest_gcs_uri": out_prefix_uri,
        "manifest_rel": manifest_rel,
        "model": model_name,
        "target_w": target_w,
        "target_h": target_h,
        "fit_mode": fit_mode,
        "request_count": len(chunk),
        "last_state": job_state,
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
  store.write_json(state_rel, state_payload)
  return {
      "already_submitted": False,
      "already_complete": False,
      "reused_count": skipped_reused,
      "submitted_count": len(dedup_requests),
      "failed_staging_urls": failed_staging,
      "state": state_payload,
  }
