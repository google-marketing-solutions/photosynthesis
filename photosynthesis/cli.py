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
"""Command-line interface for headless CI/CD and batch automation."""

import argparse
import json
import os
import pathlib
import sys
import time
from typing import Any
import uuid

from photosynthesis.exporter import collect_status_and_export
from photosynthesis.gcs_store import GcsRunStore
from photosynthesis.models import CatalogItem
from photosynthesis.models import MODEL_FLASH_LITE
from photosynthesis.models import MODEL_LANCZOS
from photosynthesis.models import parse_target_size
from photosynthesis.models import VALID_GENERATION_MODELS
from photosynthesis.models import VALID_UPSCALE_MODELS
from photosynthesis.prober import probe_urls_concurrent
from photosynthesis.prompts import load_prompt_config
from photosynthesis.prompts import reroute_catalog_items
from photosynthesis.schema import parse_csv_bytes
from photosynthesis.schema import validate_and_normalize_rows
from photosynthesis.taxonomy import FALLBACK_L1_GPC_MAP
from photosynthesis.taxonomy import load_public_gpc_taxonomy
from photosynthesis.vertex_runner import build_and_submit_vertex_batch
from photosynthesis.vertex_runner import build_generation_task_specs
from photosynthesis.vertex_runner import build_upscale_task_specs
from photosynthesis.vertex_runner import compute_catalog_gaps
from photosynthesis.vertex_runner import create_vertex_client
from photosynthesis.vertex_runner import preflight_check_models
from photosynthesis.vertex_runner import run_generation_pilot
from photosynthesis.vertex_runner import run_lanczos_batch
from photosynthesis.vertex_runner import run_upscale_pilot


def _load_local_csv(path: str | os.PathLike[str]) -> list[dict[str, Any]]:
  file_path = pathlib.Path(path)
  with file_path.open("rb") as fh:
    return parse_csv_bytes(fh.read(), filename=file_path.name)


def _cmd_validate(args: argparse.Namespace) -> int:
  raw_rows = _load_local_csv(args.input)
  gpc_map = load_public_gpc_taxonomy()
  report = validate_and_normalize_rows(raw_rows, gpc_map=gpc_map)
  summary = report.to_summary_dict()
  print(json.dumps(summary, indent=2))
  return 0 if report.valid else 2


def _cmd_audit(args: argparse.Namespace) -> int:
  target_w, target_h = parse_target_size(args.target_size)
  run_id = args.run_id or f"cli-{uuid.uuid4().hex[:10]}"
  store = GcsRunStore.from_bucket_spec(
      args.bucket, run_id=run_id, project=args.project
  )
  gpc_map = load_public_gpc_taxonomy(
      cache_reader=lambda: store.read_json("cache/gpc_taxonomy.json"),
      cache_writer=lambda data: store.write_json(
          "cache/gpc_taxonomy.json", data
      ),
  )
  raw_rows = _load_local_csv(args.input)
  prompt_config = load_prompt_config(store)
  report = validate_and_normalize_rows(
      raw_rows, gpc_map=gpc_map, prompt_config=prompt_config
  )
  if not report.valid:
    print(json.dumps(report.to_summary_dict(), indent=2), file=sys.stderr)
    return 2

  existing_cache = store.read_json("cache/url_dimensions_cache.json", {}) or {}
  dims_map = probe_urls_concurrent(
      [it.image_link for it in report.items if it.image_link],
      existing_cache=existing_cache,
  )
  store.write_json("cache/url_dimensions_cache.json", dims_map)

  gaps = compute_catalog_gaps(
      report.items,
      dims_map,
      target_w=target_w,
      target_h=target_h,
      upscale_model=args.upscale_model,
      generation_model=args.generation_model,
      prompt_config=prompt_config,
  )
  store.write_json("state/catalog.json", [it.to_dict() for it in report.items])
  run_meta = {
      "run_id": run_id,
      "project": args.project,
      "bucket": args.bucket,
      "target_w": target_w,
      "target_h": target_h,
      "fit_mode": args.fit_mode,
      "upscale_model": args.upscale_model,
      "generation_model": args.generation_model,
      "validation": report.to_summary_dict(),
      "gaps": gaps,
  }
  store.write_json("state/run_meta.json", run_meta)
  print(json.dumps(run_meta, indent=2))
  return 0


def _load_catalog(store: GcsRunStore) -> list[CatalogItem]:
  raw = store.read_json("state/catalog.json", default=[]) or []
  if not raw:
    raise RuntimeError(
        "No catalog found for this run_id. Run 'photosynthesis audit' first."
    )
  return [CatalogItem.from_dict(entry) for entry in raw]


def _load_cached_taxonomy(store: GcsRunStore) -> dict[str, str]:
  """Loads cached GPC taxonomy from root GCS, falling back to L1 map."""
  cached = store.root_store().read_json("cache/gpc_taxonomy.json", default=None)
  if isinstance(cached, dict) and len(cached) > 100:
    return {str(k): str(v) for k, v in cached.items()}
  return dict(FALLBACK_L1_GPC_MAP)


def _cmd_pilot(args: argparse.Namespace) -> int:
  store = GcsRunStore.from_bucket_spec(
      args.bucket, run_id=args.run_id, project=args.project
  )
  meta = store.read_json("state/run_meta.json", default={}) or {}
  items = _load_catalog(store)
  target_w = int(meta.get("target_w", 1500))
  target_h = int(meta.get("target_h", 1500))
  fit_mode = args.fit_mode or meta.get("fit_mode", "pad")
  model_name = args.model or (
      meta.get("upscale_model", MODEL_FLASH_LITE)
      if args.step == "upscale"
      else meta.get("generation_model", MODEL_FLASH_LITE)
  )
  prompt_config = load_prompt_config(store)
  vertex_client = (
      None
      if model_name == MODEL_LANCZOS
      else create_vertex_client(args.project)
  )
  if vertex_client is not None:
    preflight = preflight_check_models(vertex_client, [model_name])
    if not preflight[model_name]["ok"]:
      print(json.dumps(preflight, indent=2), file=sys.stderr)
      return 1

  if args.step == "upscale":
    result = run_upscale_pilot(
        items,
        store,
        vertex_client,
        model_name=model_name,
        target_w=target_w,
        target_h=target_h,
        fit_mode=fit_mode,
        pilot_count=args.count,
        prompt_config=prompt_config,
    )
  else:
    reroute_catalog_items(items, _load_cached_taxonomy(store), prompt_config)
    result = run_generation_pilot(
        items,
        store,
        vertex_client,
        model_name=model_name,
        target_w=target_w,
        target_h=target_h,
        fit_mode=fit_mode,
        pilot_count=args.count,
        prompt_config=prompt_config,
    )
  print(json.dumps(result, indent=2))
  return 0


def _cmd_submit_batch(args: argparse.Namespace) -> int:
  store = GcsRunStore.from_bucket_spec(
      args.bucket, run_id=args.run_id, project=args.project
  )
  meta = store.read_json("state/run_meta.json", default={}) or {}
  items = _load_catalog(store)
  target_w = int(meta.get("target_w", 1500))
  target_h = int(meta.get("target_h", 1500))
  fit_mode = args.fit_mode or meta.get("fit_mode", "pad")

  prompt_config = load_prompt_config(store)
  if args.step == "upscale":
    model_name = args.model or meta.get("upscale_model", MODEL_FLASH_LITE)
    if model_name not in VALID_UPSCALE_MODELS:
      print(
          f"Invalid upscale model '{model_name}'. Allowed:"
          f" {VALID_UPSCALE_MODELS}",
          file=sys.stderr,
      )
      return 2
    specs = build_upscale_task_specs(
        items,
        target_w,
        target_h,
        scope=args.scope,
        max_items=args.max_items,
        prompt_config=prompt_config,
    )
    if model_name == MODEL_LANCZOS:
      res = run_lanczos_batch(
          specs,
          store,
          target_w=target_w,
          target_h=target_h,
          fit_mode=fit_mode,
          force_resubmit=args.force,
          retry_failed_only=args.retry_failed_only,
      )
      print(json.dumps(res, indent=2))
      return 0
    step_tag = "step4_upscale"
  else:
    model_name = args.model or meta.get("generation_model", MODEL_FLASH_LITE)
    if model_name not in VALID_GENERATION_MODELS:
      print(
          f"Invalid generation model '{model_name}'. Allowed:"
          f" {VALID_GENERATION_MODELS}",
          file=sys.stderr,
      )
      return 2
    reroute_catalog_items(items, _load_cached_taxonomy(store), prompt_config)
    specs = build_generation_task_specs(
        items,
        target_w,
        target_h,
        max_items=args.max_items,
        prompt_config=prompt_config,
    )
    step_tag = "step5_generate"

  vertex_client = create_vertex_client(args.project)
  res = build_and_submit_vertex_batch(
      step_tag=step_tag,
      model_name=model_name,
      task_specs=specs,
      vertex_client=vertex_client,
      store=store,
      target_w=target_w,
      target_h=target_h,
      fit_mode=fit_mode,
      force_resubmit=args.force,
      retry_failed_only=args.retry_failed_only,
  )
  print(json.dumps(res, indent=2))
  return 0


def _cmd_status_or_export(args: argparse.Namespace, build_zips: bool) -> int:
  store = GcsRunStore.from_bucket_spec(
      args.bucket, run_id=args.run_id, project=args.project
  )
  items = _load_catalog(store)
  vertex_client = create_vertex_client(args.project) if args.project else None

  while True:
    summary = collect_status_and_export(
        store, vertex_client, items, build_zips=build_zips
    )
    if not getattr(args, "wait", False) or not summary["any_running"]:
      break
    time.sleep(30)

  any_failed = (
      summary["upscale_batch"]["code"] == "failed"
      or summary["generate_batch"]["code"] == "failed"
  )
  download_dir = getattr(args, "download_dir", "")
  if (
      build_zips
      and download_dir
      and not summary["any_running"]
      and not any_failed
  ):
    os.makedirs(download_dir, exist_ok=True)
    manifest_rel = summary["manifest"]["rel_path"]
    with open(
        os.path.join(download_dir, "image_manifest_and_cost_report.csv"), "wb"
    ) as fh:
      fh.write(store.read_bytes(manifest_rel))
    for zf in summary["zips"]["zip_files"]:
      out_path = os.path.join(download_dir, os.path.basename(zf["filename"]))
      with open(out_path, "wb") as fh:
        fh.write(store.read_bytes(zf["rel_path"]))

  print(json.dumps(summary, indent=2))
  if build_zips and (summary["any_running"] or any_failed):
    return 1
  return 0


def build_parser() -> argparse.ArgumentParser:
  """Constructs the CLI argument parser."""
  parser = argparse.ArgumentParser(
      prog="photosynthesis",
      description=(
          "GMC Partner Image Optimiser CLI (Gemini Platform Batch + GCS)."
      ),
  )
  sub = parser.add_subparsers(dest="command", required=True)

  p_val = sub.add_parser("validate", help="Validate an input CSV locally.")
  p_val.add_argument("--input", required=True, help="Path to CSV/TSV file.")

  p_aud = sub.add_parser("audit", help="Validate, probe images, and size gaps.")
  p_aud.add_argument("--input", required=True, help="Path to CSV/TSV file.")
  p_aud.add_argument("--project", required=True, help="GCP project ID.")
  p_aud.add_argument("--bucket", required=True, help="gs:// staging bucket.")
  p_aud.add_argument("--run-id", default="", help="Optional custom run ID.")
  p_aud.add_argument("--target-size", default="1500x1500")
  p_aud.add_argument("--fit-mode", default="pad", choices=["pad", "crop"])
  p_aud.add_argument(
      "--upscale-model",
      default=MODEL_FLASH_LITE,
      choices=list(VALID_UPSCALE_MODELS),
  )
  p_aud.add_argument(
      "--generation-model",
      default=MODEL_FLASH_LITE,
      choices=list(VALID_GENERATION_MODELS),
  )

  p_pil = sub.add_parser("pilot", help="Run real-time visual pilot QA.")
  p_pil.add_argument("--project", required=True)
  p_pil.add_argument("--bucket", required=True)
  p_pil.add_argument("--run-id", required=True)
  p_pil.add_argument("--step", required=True, choices=["upscale", "generate"])
  p_pil.add_argument("--model", default="")
  p_pil.add_argument("--fit-mode", default="", choices=["", "pad", "crop"])
  p_pil.add_argument("--count", type=int, default=10)

  p_sub = sub.add_parser(
      "submit-batch",
      help="Submit Gemini Platform Batch job.",
  )
  p_sub.add_argument("--project", required=True)
  p_sub.add_argument("--bucket", required=True)
  p_sub.add_argument("--run-id", required=True)
  p_sub.add_argument("--step", required=True, choices=["upscale", "generate"])
  p_sub.add_argument("--model", default="")
  p_sub.add_argument("--fit-mode", default="", choices=["", "pad", "crop"])
  p_sub.add_argument("--scope", default="all", choices=["all", "at_risk_500"])
  p_sub.add_argument("--max-items", type=int, default=0)
  p_sub.add_argument("--retry-failed-only", action="store_true")
  p_sub.add_argument("--force", action="store_true")

  p_st = sub.add_parser("status", help="Poll Gemini Platform Batch status.")
  p_st.add_argument("--project", required=True)
  p_st.add_argument("--bucket", required=True)
  p_st.add_argument("--run-id", required=True)
  p_st.add_argument("--wait", action="store_true")

  p_exp = sub.add_parser("export", help="Unpack batch outputs and build ZIPs.")
  p_exp.add_argument("--project", required=True)
  p_exp.add_argument("--bucket", required=True)
  p_exp.add_argument("--run-id", required=True)
  p_exp.add_argument("--download-dir", default="")
  p_exp.add_argument("--wait", action="store_true")

  return parser


def main(argv: list[str] | None = None) -> int:
  """Entrypoint for the photosynthesis CLI."""
  parser = build_parser()
  args = parser.parse_args(argv)
  if args.command == "validate":
    return _cmd_validate(args)
  if args.command == "audit":
    return _cmd_audit(args)
  if args.command == "pilot":
    return _cmd_pilot(args)
  if args.command == "submit-batch":
    return _cmd_submit_batch(args)
  if args.command == "status":
    return _cmd_status_or_export(args, build_zips=False)
  if args.command == "export":
    return _cmd_status_or_export(args, build_zips=True)
  return 1


if __name__ == "__main__":
  sys.exit(main())
