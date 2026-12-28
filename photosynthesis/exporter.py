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
"""Gemini Platform Batch output unpacker and exporter.

Unpacks Batch outputs, builds chunked GCS ZIP archives, and writes the CSV
report.
"""

import base64
from collections.abc import Callable
import concurrent.futures as cf
import csv
import datetime
import hashlib
import io
import json
import logging
import os
import tempfile
import types
from typing import Any
import zipfile

from photosynthesis.gcs_store import ALLOWED_FINAL_IMAGE_PREFIXES
from photosynthesis.gcs_store import GcsRunStore
from photosynthesis.gcs_store import parse_gcs_uri
from photosynthesis.gcs_store import validate_rel_path
from photosynthesis.models import build_vertex_batch_console_url
from photosynthesis.models import build_vertex_batch_list_console_url
from photosynthesis.models import CatalogItem
from photosynthesis.models import compute_usage_cost
from photosynthesis.models import DEFAULT_IMAGES_PER_ZIP
from photosynthesis.models import parse_iso_utc
from photosynthesis.models import sanitize_csv_cell
from photosynthesis.models import short_sha
from photosynthesis.models import to_iso_utc
from photosynthesis.prober import resize_image_bytes_to_jpeg

logger = logging.getLogger(__name__)

ACTIVE_STATES = frozenset({
    "JOB_STATE_QUEUED",
    "JOB_STATE_PENDING",
    "JOB_STATE_RUNNING",
    "JOB_STATE_UPDATING",
})
SUCCESS_STATES = frozenset({
    "JOB_STATE_SUCCEEDED",
    "JOB_STATE_PARTIALLY_SUCCEEDED",
})
FAILURE_STATES = frozenset({
    "JOB_STATE_FAILED",
    "JOB_STATE_CANCELLED",
    "JOB_STATE_CANCELLING",
    "JOB_STATE_EXPIRED",
})
TERMINAL_STATES = SUCCESS_STATES | FAILURE_STATES

MANIFEST_HEADERS = [
    "id",
    "title",
    "step",
    "model",
    "source",
    "status",
    "zip_archive_file",
    "archive_image_path",
    "also_counts_for_3plus_additional",
    "in_tokens",
    "out_tokens",
    "cost_usd",
    "currency",
    "gcs_staging_uri",
]


def validate_archive_subpath(rel_path: str) -> str:
  """Validates a ZIP archive member path against ZIP-Slip path traversal."""
  clean = validate_rel_path(rel_path)
  if not clean.startswith(ALLOWED_FINAL_IMAGE_PREFIXES):
    raise ValueError(
        f"Archive path must reside under {ALLOWED_FINAL_IMAGE_PREFIXES}:"
        f" '{rel_path}'."
    )
  if not clean.lower().endswith((".jpg", ".jpeg", ".png")):
    raise ValueError(f"Unexpected non-image archive path: '{rel_path}'.")
  return clean


def extract_req_sig_and_image(
    obj: dict[str, Any],
) -> tuple[str | None, str | None, dict[str, Any] | None, str]:
  """Extracts (req_sig, b64_image, usage_dict, err_msg) from predictions line."""
  req = obj.get("request") or {}
  file_uri = ""
  prompt_txt = ""
  for content in req.get("contents") or []:
    for part in content.get("parts") or []:
      fd = part.get("fileData") or part.get("file_data")
      if fd and not file_uri:
        file_uri = fd.get("fileUri") or fd.get("file_uri") or ""
      if "text" in part and not prompt_txt:
        prompt_txt = part["text"]
  if not file_uri or not prompt_txt:
    return None, None, None, "missing_request_echo"

  req_sig = short_sha(f"{file_uri}||{prompt_txt}", 24)
  status_val = obj.get("status")
  if status_val:
    return req_sig, None, None, str(status_val)[:200]

  resp = obj.get("response") or {}
  usage = resp.get("usageMetadata") or resp.get("usage_metadata")
  for cand in resp.get("candidates") or []:
    content_obj = cand.get("content") or {}
    for part in content_obj.get("parts") or []:
      inline = part.get("inlineData") or part.get("inline_data")
      if inline and inline.get("data"):
        return req_sig, inline["data"], usage, ""
  return req_sig, None, usage, "no_inline_image_in_response"


STAGE_DESCRIPTIONS = types.MappingProxyType({
    "not_submitted": (
        "No Gemini Platform Batch job submitted yet"
        " (Pilot or local Lanczos only)."
    ),
    "queued": (
        "Queued in Gemini Platform Serverless Batch for 50% discounted"
        " capacity (typically 2–10 min)."
    ),
    "running": "Running batch inference on Gemini Platform.",
    "succeeded": (
        "Batch inference succeeded and outputs are unpacked in Cloud Storage."
    ),
    "succeeded_unpacked_pending": (
        "Batch inference succeeded — click Unpack & Build ZIPs to save"
        " deliverables."
    ),
    "partial": (
        "Batch completed with partial failures; successful outputs are saved"
        " and failed tasks can be retried."
    ),
    "failed": (
        "Gemini Platform Batch job failed or was cancelled. Review errors or"
        " retry failed tasks."
    ),
})


def _compute_elapsed_sec(
    start_time: str | None,
    create_time: str | None,
    end_time: str | None,
    now: datetime.datetime | None = None,
) -> int:
  """Computes non-negative elapsed seconds from start/create to end or now."""
  anchor = parse_iso_utc(start_time) or parse_iso_utc(create_time)
  if anchor is None:
    return 0
  end_dt = (
      parse_iso_utc(end_time)
      or now
      or datetime.datetime.now(datetime.timezone.utc)
  )
  return max(0, int((end_dt - anchor).total_seconds()))


def _extract_completion_stats(
    stats_obj: Any, total_reqs: int
) -> dict[str, int]:
  """Extracts structured completion counters from a BatchJob object."""
  if not stats_obj:
    return {
        "total": total_reqs,
        "succeeded": 0,
        "failed": 0,
        "incomplete": total_reqs,
    }
  if isinstance(stats_obj, dict):
    succ = int(
        stats_obj.get("successful_count") or stats_obj.get("succeeded") or 0
    )
    fail = int(stats_obj.get("failed_count") or stats_obj.get("failed") or 0)
    inc = int(
        stats_obj.get("incomplete_count") or stats_obj.get("incomplete") or 0
    )
  else:
    succ = int(getattr(stats_obj, "successful_count", 0) or 0)
    fail = int(getattr(stats_obj, "failed_count", 0) or 0)
    inc = int(getattr(stats_obj, "incomplete_count", 0) or 0)
  return {
      "total": total_reqs,
      "succeeded": succ,
      "failed": fail,
      "incomplete": inc,
  }


def _to_completion_stats_dict(stats: dict[str, int]) -> dict[str, int]:
  """Converts internal stats counters to completion_stats field names."""
  return {
      "successful_count": int(stats.get("succeeded", 0) or 0),
      "failed_count": int(stats.get("failed", 0) or 0),
      "incomplete_count": int(stats.get("incomplete", 0) or 0),
  }


def _build_shard_entry(
    jb: dict[str, Any],
    state_str: str,
    req_cnt: int,
    stats: dict[str, int],
    project_id: str = "",
) -> dict[str, Any]:
  """Builds an enriched shard status dictionary with timestamps and stats."""
  create_time = to_iso_utc(jb.get("create_time"))
  start_time = to_iso_utc(jb.get("start_time"))
  update_time = to_iso_utc(jb.get("update_time"))
  end_time = to_iso_utc(jb.get("end_time"))
  job_name = str(jb.get("job_name") or "")
  console_url = build_vertex_batch_console_url(job_name, project_id=project_id)
  return {
      "shard": jb.get("shard"),
      "job_name": jb.get("job_name"),
      "console_url": console_url,
      "state": state_str,
      "processed": bool(jb.get("processed")),
      "request_count": req_cnt,
      "stats": stats,
      "completion_stats": _to_completion_stats_dict(stats),
      "create_time": create_time,
      "start_time": start_time,
      "update_time": update_time,
      "end_time": end_time,
      "elapsed_sec": _compute_elapsed_sec(start_time, create_time, end_time),
  }


def _summarize_batch_step(
    code: str,
    jobs_summary: list[dict[str, Any]],
    errors: list[str],
    newly_unpacked: int,
    project_id: str = "",
) -> dict[str, Any]:
  """Builds an enriched batch step summary with stage, counts, and elapsed."""
  total_requests = sum(int(j.get("request_count") or 0) for j in jobs_summary)
  succeeded_requests = sum(
      int((j.get("completion_stats") or {}).get("successful_count") or 0)
      for j in jobs_summary
  )
  failed_requests = sum(
      int((j.get("completion_stats") or {}).get("failed_count") or 0)
      for j in jobs_summary
  )
  completed_requests = succeeded_requests + failed_requests

  states = [str(j.get("state") or "") for j in jobs_summary]
  running_states = {"JOB_STATE_RUNNING", "JOB_STATE_UPDATING"}
  queued_states = {"JOB_STATE_QUEUED", "JOB_STATE_PENDING"}

  if code == "not_submitted" or not jobs_summary:
    stage = "not_submitted"
  elif any(st in running_states for st in states):
    stage = "running"
  elif any(st in queued_states for st in states):
    stage = "queued"
  elif code == "still_running":
    stage = "running"
  elif any(st == "JOB_STATE_PARTIALLY_SUCCEEDED" for st in states) or (
      any(st in SUCCESS_STATES for st in states)
      and any(st in FAILURE_STATES for st in states)
  ):
    stage = "partial"
  elif code == "failed" or all(st in FAILURE_STATES for st in states):
    stage = "failed"
  elif all(st in SUCCESS_STATES for st in states):
    if failed_requests > 0 and succeeded_requests == 0:
      stage = "failed"
    elif failed_requests > 0:
      stage = "partial"
    else:
      stage = "succeeded"
  else:
    # Any unrecognized or transient state (e.g. JOB_STATE_PAUSED,
    # JOB_STATE_UNSPECIFIED, "") stays active so polling does not stop early.
    stage = "running"

  active_elapsed = [
      int(j.get("elapsed_sec") or 0)
      for j in jobs_summary
      if str(j.get("state") or "") not in TERMINAL_STATES
  ]
  all_elapsed = [int(j.get("elapsed_sec") or 0) for j in jobs_summary]
  elapsed_sec = (
      max(active_elapsed)
      if active_elapsed
      else (max(all_elapsed) if all_elapsed else 0)
  )

  shard_urls = [
      str(j.get("console_url") or "")
      for j in jobs_summary
      if j.get("console_url")
  ]
  if len(jobs_summary) == 1 and shard_urls:
    step_console_url = shard_urls[0]
  elif len(jobs_summary) > 1:
    step_console_url = build_vertex_batch_list_console_url(project_id) or (
        shard_urls[0] if shard_urls else ""
    )
  else:
    step_console_url = ""

  if stage == "succeeded":
    all_processed = bool(jobs_summary) and all(
        bool(j.get("processed")) for j in jobs_summary
    )
    stage_description = (
        STAGE_DESCRIPTIONS["succeeded"]
        if all_processed
        else STAGE_DESCRIPTIONS["succeeded_unpacked_pending"]
    )
  else:
    stage_description = STAGE_DESCRIPTIONS[stage]

  return {
      "code": code,
      "stage": stage,
      "stage_description": stage_description,
      "console_url": step_console_url,
      "total_requests": total_requests,
      "completed_requests": completed_requests,
      "succeeded_requests": succeeded_requests,
      "failed_requests": failed_requests,
      "elapsed_sec": elapsed_sec,
      "is_active": stage in ("queued", "running"),
      "jobs": jobs_summary,
      "errors": errors,
      "newly_unpacked": newly_unpacked,
  }


def summarize_persisted_batch_state(
    state: dict[str, Any] | None,
    project_id: str = "",
) -> dict[str, Any] | None:
  """Builds an enriched BatchStepInfo snapshot from persisted GCS batch state.

  Args:
    state: Persisted batch state dictionary loaded from GCS, or None.
    project_id: Optional GCP project ID used as an override/fallback when
      building Gemini Platform Cloud Console deep links.

  Returns:
    Enriched batch step summary dictionary, or None when `state` is empty or
    contains no submitted jobs.
  """
  if not state or not state.get("jobs"):
    return None
  jobs_summary: list[dict[str, Any]] = []
  for jb in state["jobs"]:
    last_st = str(jb.get("last_state") or "JOB_STATE_PENDING")
    req_cnt = int(
        jb.get("request_count") or state.get("unique_batch_requests") or 0
    )
    stats = _extract_completion_stats(jb.get("stats"), req_cnt)
    jobs_summary.append(
        _build_shard_entry(jb, last_st, req_cnt, stats, project_id=project_id)
    )
  if any(
      str(j.get("state") or "") not in TERMINAL_STATES for j in jobs_summary
  ):
    code = "still_running"
  else:
    latest_state = str(jobs_summary[-1].get("state") or "")
    code = "failed" if latest_state in FAILURE_STATES else "ready"
  return _summarize_batch_step(code, jobs_summary, [], 0, project_id=project_id)


def poll_and_unpack_batch_step(
    step_tag: str,
    store: GcsRunStore,
    vertex_client: Any,
    max_workers: int = 32,
    progress_cb: Callable[[dict[str, Any]], None] | None = None,
    project_id: str = "",
    unpack_outputs: bool = True,
) -> dict[str, Any]:
  """Polls step_tag Gemini Platform Batch jobs and optionally unpacks shards.

  Args:
    step_tag: Pipeline step identifier (`step4_upscale` or `step5_generate`).
    store: Backing GCS run store.
    vertex_client: Initialized google-genai client, or None when no active jobs
      require polling.
    max_workers: Maximum concurrency when downloading and saving outputs.
    progress_cb: Optional callback receiving progress event dicts (`phase`,
      `message`, `current`, `total`); passing None disables progress events.
    project_id: Optional GCP project ID used to build Cloud Console links.
    unpack_outputs: When True, unpacks newly succeeded shard outputs to GCS;
      when False, performs a status-only poll without unpacking.

  Returns:
    Enriched batch step summary dictionary with stage, counts, elapsed time,
    and per-shard Cloud Console deep links.
  """
  state_rel = f"state/{step_tag}_batch_state.json"
  state = store.read_json(state_rel)
  if not state or not state.get("jobs"):
    return _summarize_batch_step(
        "not_submitted", [], [], 0, project_id=project_id
    )

  before_snapshot = json.dumps(state, sort_keys=True)
  errors: list[str] = []
  jobs_summary: list[dict[str, Any]] = []

  for jb in state["jobs"]:
    last_st = jb.get("last_state")
    req_cnt = int(
        jb.get("request_count") or state.get("unique_batch_requests") or 0
    )
    if (jb.get("processed") and last_st in SUCCESS_STATES) or (
        last_st in FAILURE_STATES
    ):
      cached_stats = _extract_completion_stats(jb.get("stats"), req_cnt)
      jobs_summary.append(
          _build_shard_entry(
              jb,
              str(last_st or ""),
              req_cnt,
              cached_stats,
              project_id=project_id,
          )
      )
      continue

    if vertex_client is None:
      raise RuntimeError(
          "Gemini Platform client is required to poll active batch jobs."
      )
    job_obj = vertex_client.batches.get(name=jb["job_name"])
    st_str = str(getattr(job_obj.state, "value", job_obj.state)).rsplit(".", 1)[
        -1
    ]
    jb["last_state"] = st_str
    stats = _extract_completion_stats(
        getattr(job_obj, "completion_stats", None), req_cnt
    )
    jb["stats"] = stats
    for ts_field in ("create_time", "start_time", "update_time", "end_time"):
      ts_iso = to_iso_utc(getattr(job_obj, ts_field, None))
      if ts_iso is not None:
        jb[ts_field] = ts_iso

    err_obj = getattr(job_obj, "error", None)
    if err_obj and getattr(err_obj, "message", None):
      errors.append(str(err_obj.message))

    out_info = getattr(job_obj, "output_info", None)
    out_uri = (
        (
            out_info.get("gcs_output_directory")
            if isinstance(out_info, dict)
            else getattr(out_info, "gcs_output_directory", None)
        )
        or (
            out_info.get("gcsOutputDirectory")
            if isinstance(out_info, dict)
            else None
        )
        or jb.get("dest_gcs_uri")
    )
    if out_uri:
      jb["resolved_output_uri"] = out_uri

    jobs_summary.append(
        _build_shard_entry(jb, st_str, req_cnt, stats, project_id=project_id)
    )

  def _persist_state_if_changed() -> None:
    if json.dumps(state, sort_keys=True) != before_snapshot:
      store.write_json(state_rel, state)

  if any(jb.get("last_state") not in TERMINAL_STATES for jb in state["jobs"]):
    _persist_state_if_changed()
    return _summarize_batch_step(
        "still_running", jobs_summary, errors, 0, project_id=project_id
    )

  # Unpack any newly succeeded shards first so retry/partial-failure jobs never
  # deadlock behind an earlier failed attempt.
  if unpack_outputs:
    unprocessed = [
        jb
        for jb in state["jobs"]
        if jb.get("last_state") in SUCCESS_STATES and not jb.get("processed")
    ]
  else:
    unprocessed = []
  if not unprocessed:
    latest_state = state["jobs"][-1].get("last_state")
    code = "failed" if latest_state in FAILURE_STATES else "ready"
    _persist_state_if_changed()
    return _summarize_batch_step(
        code, jobs_summary, errors, 0, project_id=project_id
    )

  newly_unpacked = 0
  new_records: list[dict[str, Any]] = []
  total_expected = sum(int(jb.get("request_count") or 0) for jb in unprocessed)
  if progress_cb is not None:
    progress_cb({
        "phase": "unpacking_outputs",
        "message": (
            f"Unpacking generated images (0/{total_expected})..."
            if total_expected > 0
            else "Unpacking generated images..."
        ),
        "current": 0,
        "total": total_expected,
        "force": True,
    })

  for jb in unprocessed:
    manifest_rel = jb.get("manifest_rel") or state.get("manifest_rel")
    manifest = store.read_json(manifest_rel, default={}) if manifest_rel else {}
    model_name = jb.get("model") or state["model"]
    target_w = int(jb.get("target_w") or state["target_w"])
    target_h = int(jb.get("target_h") or state["target_h"])
    fit_mode = jb.get("fit_mode") or state.get("fit_mode", "pad")

    out_uri = jb.get("resolved_output_uri") or jb["dest_gcs_uri"]
    out_bucket_name, out_prefix = parse_gcs_uri(out_uri, default_prefix="")
    if out_bucket_name == store.bucket_name:
      out_bucket = store.bucket
    elif store.gcs_client is not None:
      out_bucket = store.gcs_client.bucket(out_bucket_name)
    else:
      raise RuntimeError(
          f"Cannot access external output bucket '{out_bucket_name}' without"
          " gcs_client."
      )

    jsonl_blobs = [
        b
        for b in out_bucket.list_blobs(prefix=out_prefix)
        if b.name.endswith(".jsonl")
    ]

    def _unpack_one(
        work_item: tuple[str | None, str | None, dict[str, Any] | None, str],
        _manifest: dict[str, Any] = manifest,
        _model: str = model_name,
        _tw: int = target_w,
        _th: int = target_h,
        _fmode: str = fit_mode,
    ) -> list[dict[str, Any]]:
      req_sig, b64_str, usage, err_msg = work_item
      targets = _manifest.get(req_sig) or []
      if not targets:
        return []
      if err_msg or not b64_str:
        return [
            {
                "task_key": t["task_key"],
                "id": t["id"],
                "title": t["title"],
                "step": t["step"],
                "slot_index": t["slot_index"],
                "model": _model,
                "status": f"error: {err_msg or 'empty'}",
                "source": "batch",
                "target_w": _tw,
                "target_h": _th,
                "fit_mode": _fmode,
                "prompt_hash": str(t.get("prompt_hash") or ""),
                "jpeg_sha256": "",
                "in_tokens": 0,
                "out_tokens": 0,
                "cost_usd": 0.0,
                "gcs_path": "",
                "rel_subpath": t["rel_subpath"],
            }
            for t in targets
        ]

      try:
        raw_bytes = base64.b64decode(b64_str)
        jpeg_bytes, _ = resize_image_bytes_to_jpeg(
            raw_bytes, _tw, _th, fit_mode=_fmode, quality=92
        )
        jpeg_sha256 = hashlib.sha256(jpeg_bytes).hexdigest()

        in_tok, out_tok, total_req_usd = compute_usage_cost(
            usage, _model, _tw, _th, is_batch=True
        )
        out_recs: list[dict[str, Any]] = []
        for idx_t, t in enumerate(targets):
          gcs_uri = store.save_final_jpeg(jpeg_bytes, t["rel_subpath"])
          out_recs.append({
              "task_key": t["task_key"],
              "id": t["id"],
              "title": t["title"],
              "step": t["step"],
              "slot_index": t["slot_index"],
              "model": _model,
              "status": "ok",
              "source": "batch",
              "target_w": _tw,
              "target_h": _th,
              "fit_mode": _fmode,
              "prompt_hash": str(t.get("prompt_hash") or ""),
              "jpeg_sha256": jpeg_sha256,
              "in_tokens": in_tok if idx_t == 0 else 0,
              "out_tokens": out_tok if idx_t == 0 else 0,
              "cost_usd": round(total_req_usd if idx_t == 0 else 0.0, 6),
              "gcs_path": gcs_uri,
              "rel_subpath": t["rel_subpath"],
          })
        return out_recs
      except Exception as exc:
        return [
            {
                "task_key": t["task_key"],
                "id": t["id"],
                "title": t["title"],
                "step": t["step"],
                "slot_index": t["slot_index"],
                "model": _model,
                "status": f"error: decode_or_save_failed ({str(exc)[:160]})",
                "source": "batch",
                "target_w": _tw,
                "target_h": _th,
                "fit_mode": _fmode,
                "prompt_hash": str(t.get("prompt_hash") or ""),
                "jpeg_sha256": "",
                "in_tokens": 0,
                "out_tokens": 0,
                "cost_usd": 0.0,
                "gcs_path": "",
                "rel_subpath": t["rel_subpath"],
            }
            for t in targets
        ]

    # Process predictions in bounded line chunks to keep peak RAM bounded.
    with cf.ThreadPoolExecutor(max_workers=max_workers) as executor:
      chunk_buf: list[
          tuple[str | None, str | None, dict[str, Any] | None, str]
      ] = []

      def _flush_chunk() -> None:
        nonlocal newly_unpacked
        if not chunk_buf:
          return
        for rec_list in executor.map(_unpack_one, chunk_buf):
          new_records.extend(rec_list)
          newly_unpacked += len(rec_list)
        chunk_buf.clear()
        if progress_cb is not None:
          denom = max(total_expected, newly_unpacked)
          progress_cb({
              "phase": "unpacking_outputs",
              "message": (
                  f"Unpacking generated images ({newly_unpacked}/{denom})..."
              ),
              "current": newly_unpacked,
              "total": denom,
          })

      for blob in jsonl_blobs:
        if hasattr(blob, "open"):
          with blob.open("r", encoding="utf-8") as stream_fh:
            line_iter = stream_fh
            for raw_line in line_iter:
              if not raw_line.strip():
                continue
              try:
                parsed = extract_req_sig_and_image(json.loads(raw_line))
              except json.JSONDecodeError:
                continue
              if parsed[0] is not None:
                chunk_buf.append(parsed)
              if len(chunk_buf) >= 128:
                _flush_chunk()
        else:
          for raw_line in blob.download_as_text(encoding="utf-8").splitlines():
            if not raw_line.strip():
              continue
            try:
              parsed = extract_req_sig_and_image(json.loads(raw_line))
            except json.JSONDecodeError:
              continue
            if parsed[0] is not None:
              chunk_buf.append(parsed)
            if len(chunk_buf) >= 128:
              _flush_chunk()
      _flush_chunk()

    jb["processed"] = True

  if new_records:
    store.upsert_results_jsonl(step_tag, new_records)
  store.write_json(state_rel, state)

  for entry in jobs_summary:
    if entry["state"] in SUCCESS_STATES:
      entry["processed"] = True

  if progress_cb is not None and newly_unpacked > 0:
    progress_cb({
        "phase": "unpacking_outputs",
        "message": (
            f"Unpacked {newly_unpacked} generated image(s) to Cloud Storage."
        ),
        "current": newly_unpacked,
        "total": max(total_expected, newly_unpacked),
        "force": True,
    })

  latest_state = state["jobs"][-1].get("last_state")
  final_code = "failed" if latest_state in FAILURE_STATES else "ready"
  return _summarize_batch_step(
      final_code, jobs_summary, errors, newly_unpacked, project_id=project_id
  )


def export_chunked_zips_to_gcs(
    ok_records: list[dict[str, Any]],
    store: GcsRunStore,
    chunk_size: int = DEFAULT_IMAGES_PER_ZIP,
    max_workers: int = 32,
    progress_cb: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
  """Packages finalized JPEGs into chunked ZIP_STORED archives in GCS.

  Args:
    ok_records: Successful result records containing `rel_subpath` and
      `gcs_path`.
    store: Backing GCS run store.
    chunk_size: Maximum number of images per ZIP archive part.
    max_workers: Maximum concurrency when reading finalized JPEGs from GCS.
    progress_cb: Optional callback receiving progress event dicts (`phase`,
      `message`, `current`, `total`); passing None disables progress events.

  Returns:
    Summary dictionary with `zipped_images`, `zip_parts`, `zip_files`, and
    `rel_to_zip` mapping.
  """
  rel_to_entry: dict[str, tuple[str, str]] = {}
  for rec in ok_records:
    rel = (rec.get("rel_subpath") or "").lstrip("/")
    gp = str(rec.get("gcs_path") or "")
    if rel and gp.startswith("gs://"):
      safe_rel = validate_archive_subpath(rel)
      sig_meta = (
          f"{rec.get('model') or ''}|{rec.get('source') or ''}|"
          f"{rec.get('fit_mode') or ''}|{rec.get('prompt_hash') or ''}|"
          f"{rec.get('jpeg_sha256') or ''}|"
          f"{rec.get('in_tokens', 0)}|{rec.get('out_tokens', 0)}"
      )
      rel_to_entry[safe_rel] = (gp, sig_meta)

  items_sorted = sorted(rel_to_entry.items())
  if not items_sorted:
    return {
        "zipped_images": 0,
        "zip_parts": 0,
        "zip_files": [],
        "rel_to_zip": {},
    }

  total_parts = (len(items_sorted) + chunk_size - 1) // chunk_size
  prior_index = store.read_json("zips/zips_index.json", default={}) or {}
  prior_files = {f["filename"]: f for f in prior_index.get("zip_files") or []}

  zip_files: list[dict[str, Any]] = []
  rel_to_zip: dict[str, str] = {}

  def _fetch_image(
      entry: tuple[str, tuple[str, str]],
  ) -> tuple[str, bytes]:
    rel_sub, (gcs_uri, _) = entry
    b_name, b_key = parse_gcs_uri(gcs_uri, default_prefix="")
    if b_name == store.bucket_name:
      data = store.bucket.blob(b_key).download_as_bytes()
    elif store.gcs_client is not None:
      data = store.gcs_client.bucket(b_name).blob(b_key).download_as_bytes()
    else:
      data = store.read_bytes(f"final_images/{rel_sub}")
    return rel_sub, data

  for part_idx in range(total_parts):
    part_num = part_idx + 1
    if progress_cb is not None:
      progress_cb({
          "phase": "building_zips",
          "message": (
              f"Building deliverable ZIP archives ({part_num}/{total_parts})..."
          ),
          "current": part_num - 1,
          "total": total_parts,
          "force": True,
      })

    part_items = items_sorted[
        part_idx * chunk_size : (part_idx + 1) * chunk_size
    ]
    zip_filename = f"images_part_{part_num:03d}_of_{total_parts:03d}.zip"
    zip_rel = f"zips/{zip_filename}"
    shard_sig = short_sha(
        json.dumps([(rp, gp, meta) for rp, (gp, meta) in part_items]), 32
    )
    for rel_sub, _ in part_items:
      rel_to_zip[rel_sub] = zip_filename

    prev = prior_files.get(zip_filename)
    if prev and prev.get("signature") == shard_sig and store.exists(zip_rel):
      zip_files.append(prev)
      if progress_cb is not None:
        progress_cb({
            "phase": "building_zips",
            "message": (
                "Building deliverable ZIP archives"
                f" ({part_num}/{total_parts})..."
            ),
            "current": part_num,
            "total": total_parts,
            "force": True,
        })
      continue

    fd, tmp_zip_path = tempfile.mkstemp(
        suffix=f"_part_{part_num:03d}.zip", dir=tempfile.gettempdir()
    )
    os.close(fd)
    try:
      with zipfile.ZipFile(
          tmp_zip_path, "w", compression=zipfile.ZIP_STORED
      ) as zf:
        zf.comment = shard_sig.encode("utf-8")
        with cf.ThreadPoolExecutor(max_workers=max_workers) as executor:
          for sub_i in range(0, len(part_items), 256):
            sub_slice = part_items[sub_i : sub_i + 256]
            for rel_sub, img_bytes in executor.map(_fetch_image, sub_slice):
              zf.writestr(validate_archive_subpath(rel_sub), img_bytes)

      size_bytes = os.path.getsize(tmp_zip_path)
      zip_blob = store.bucket.blob(store.blob_path(zip_rel))
      if hasattr(zip_blob, "upload_from_filename"):
        zip_blob.upload_from_filename(
            tmp_zip_path, content_type="application/zip"
        )
        gcs_uri = store.gcs_uri(zip_rel)
      else:
        with open(tmp_zip_path, "rb") as zfh:
          gcs_uri = store.save_bytes(
              zip_rel, zfh.read(), content_type="application/zip"
          )
      zip_files.append({
          "filename": zip_filename,
          "rel_path": zip_rel,
          "gcs_uri": gcs_uri,
          "image_count": len(part_items),
          "size_bytes": size_bytes,
          "signature": shard_sig,
      })
      if progress_cb is not None:
        progress_cb({
            "phase": "building_zips",
            "message": (
                "Building deliverable ZIP archives"
                f" ({part_num}/{total_parts})..."
            ),
            "current": part_num,
            "total": total_parts,
            "force": True,
        })
    finally:
      if os.path.exists(tmp_zip_path):
        os.remove(tmp_zip_path)

  index_payload = {
      "zipped_images": len(items_sorted),
      "zip_parts": len(zip_files),
      "zip_files": zip_files,
      "rel_to_zip": rel_to_zip,
  }
  store.write_json("zips/zips_index.json", index_payload)
  return {
      "zipped_images": len(items_sorted),
      "zip_parts": len(zip_files),
      "zip_files": zip_files,
      "rel_to_zip": rel_to_zip,
  }


def write_manifest_csv(
    all_records: list[dict[str, Any]],
    catalog_by_id: dict[str, CatalogItem],
    rel_to_zip: dict[str, str],
    store: GcsRunStore,
) -> dict[str, Any]:
  """Writes the 14-column CSV-injection-sanitized cost and asset manifest."""
  buf = io.StringIO()
  writer = csv.writer(buf)
  writer.writerow(MANIFEST_HEADERS)

  total_cost = 0.0
  ok_count = 0
  failed_count = 0

  sorted_records = sorted(
      all_records,
      key=lambda r: (
          str(r.get("id", "")),
          str(r.get("step", "")),
          int(r.get("slot_index", 0)),
      ),
  )

  for rec in sorted_records:
    oid = str(rec.get("id", ""))
    step = str(rec.get("step", ""))
    status = str(rec.get("status", ""))
    rel = str(rec.get("rel_subpath") or "").lstrip("/")
    cost = float(rec.get("cost_usd", 0.0) or 0.0)
    total_cost += cost
    if status == "ok":
      ok_count += 1
    else:
      failed_count += 1

    reuse_note = ""
    if status == "ok" and step == "step5_lifestyle":
      cat_item = catalog_by_id.get(oid)
      if (
          cat_item is not None
          and not cat_item.exclude_additional
          and len(cat_item.additional_image_urls) < 3
      ):
        reuse_note = "yes"

    writer.writerow([
        sanitize_csv_cell(oid),
        sanitize_csv_cell(rec.get("title", "")),
        sanitize_csv_cell(step),
        sanitize_csv_cell(rec.get("model", "")),
        sanitize_csv_cell(rec.get("source", "batch")),
        sanitize_csv_cell(status),
        sanitize_csv_cell(rel_to_zip.get(rel, "")),
        sanitize_csv_cell(rel),
        reuse_note,
        int(rec.get("in_tokens", 0) or 0),
        int(rec.get("out_tokens", 0) or 0),
        round(cost, 6),
        "USD",
        sanitize_csv_cell(rec.get("gcs_path", "")),
    ])

  rel_path = "deliverables/image_manifest_and_cost_report.csv"
  gcs_uri = store.save_bytes(
      rel_path, buf.getvalue().encode("utf-8"), content_type="text/csv"
  )
  return {
      "rel_path": rel_path,
      "gcs_uri": gcs_uri,
      "row_count": len(sorted_records),
      "ok_count": ok_count,
      "failed_count": failed_count,
      "total_cost_usd": round(total_cost, 6),
  }


def collect_status_and_export(
    store: GcsRunStore,
    vertex_client: Any,
    catalog_items: list[CatalogItem],
    build_zips: bool = True,
    chunk_size: int = DEFAULT_IMAGES_PER_ZIP,
    progress_cb: Callable[[dict[str, Any]], None] | None = None,
    project_id: str = "",
    unpack_outputs: bool = True,
) -> dict[str, Any]:
  """Polls Gemini Platform batches, unpacks finished shards, and exports ZIPs.

  Args:
    store: Backing GCS run store.
    vertex_client: Initialized google-genai client, or None when no active jobs
      require polling.
    catalog_items: Parsed catalog items used to populate manifest metadata.
    build_zips: Whether to package successful outputs into chunked ZIPs when no
      batch jobs are running.
    chunk_size: Maximum number of images per ZIP part.
    progress_cb: Optional callback receiving progress event dicts (`phase`,
      `message`, `current`, `total`); passing None disables progress events.
    project_id: Optional GCP project ID used to build Cloud Console links.
    unpack_outputs: When True, unpacks newly succeeded shards into GCS; when
      False, preserves prior deliverable metadata on read-only status polls.

  Returns:
    Export and batch status summary dictionary persisted to
    `state/export_summary.json`.
  """
  if progress_cb is not None:
    progress_cb({
        "phase": "polling_batch",
        "message": "Checking Gemini Platform Batch job status...",
        "current": 0,
        "total": 0,
    })
  upscale_info = poll_and_unpack_batch_step(
      "step4_upscale",
      store,
      vertex_client,
      progress_cb=progress_cb,
      project_id=project_id,
      unpack_outputs=unpack_outputs,
  )
  generate_info = poll_and_unpack_batch_step(
      "step5_generate",
      store,
      vertex_client,
      progress_cb=progress_cb,
      project_id=project_id,
      unpack_outputs=unpack_outputs,
  )

  prior_export = store.read_json("state/export_summary.json", default={}) or {}
  all_records = store.read_jsonl(
      "results/step4_upscale_results.jsonl"
  ) + store.read_jsonl("results/step5_generate_results.jsonl")
  ok_records = [r for r in all_records if r.get("status") == "ok"]
  failed_records = [r for r in all_records if r.get("status") != "ok"]

  any_running = upscale_info["code"] == "still_running" or (
      generate_info["code"] == "still_running"
  )

  if build_zips and ok_records and not any_running:
    zip_summary = export_chunked_zips_to_gcs(
        ok_records, store, chunk_size=chunk_size, progress_cb=progress_cb
    )
  else:
    prior_zips = store.read_json("zips/zips_index.json", default={}) or {}
    prior_export_zips = prior_export.get("zips") or {}
    zip_summary = {
        "zipped_images": (
            prior_zips.get("zipped_images")
            if prior_zips
            else prior_export_zips.get("zipped_images", 0)
        ),
        "zip_parts": (
            prior_zips.get("zip_parts")
            if prior_zips
            else prior_export_zips.get("zip_parts", 0)
        ),
        "zip_files": (
            prior_zips.get("zip_files")
            if prior_zips
            else prior_export_zips.get("zip_files", [])
        ),
        "rel_to_zip": prior_zips.get("rel_to_zip", {}),
    }

  catalog_by_id = {item.id: item for item in catalog_items}
  prior_manifest = prior_export.get("manifest")
  rel_to_zip = zip_summary.get("rel_to_zip", {})
  manifest_digest = short_sha(
      json.dumps(
          {"records": all_records, "rel_to_zip": rel_to_zip}, sort_keys=True
      ),
      24,
  )
  manifest_regenerated = False
  if not unpack_outputs and not all_records:
    manifest_info = prior_manifest
  elif (
      not unpack_outputs
      and not build_zips
      and isinstance(prior_manifest, dict)
      and prior_manifest.get("source_digest") == manifest_digest
  ):
    manifest_info = prior_manifest
  else:
    manifest_info = write_manifest_csv(
        all_records, catalog_by_id, rel_to_zip, store
    )
    manifest_info["source_digest"] = manifest_digest
    manifest_regenerated = True

  if (
      not unpack_outputs
      and not all_records
      and isinstance(prior_export.get("counts"), dict)
  ):
    counts_dict = prior_export["counts"]
    total_cost_usd = float(prior_export.get("total_cost_usd", 0.0) or 0.0)
  else:
    main_ok = sum(
        1 for r in ok_records if r.get("step") == "step4_main_upscale"
    )
    add_ok = sum(1 for r in ok_records if r.get("step") == "step5_additional")
    life_ok = sum(1 for r in ok_records if r.get("step") == "step5_lifestyle")
    counts_dict = {
        "main_upscaled_ok": main_ok,
        "additional_ok": add_ok,
        "lifestyle_ok": life_ok,
        "total_ok": len(ok_records),
        "total_failed": len(failed_records),
    }
    if manifest_regenerated and isinstance(manifest_info, dict):
      total_cost_usd = float(manifest_info.get("total_cost_usd", 0.0) or 0.0)
    else:
      total_cost_usd = round(
          sum(float(r.get("cost_usd", 0.0) or 0.0) for r in all_records), 6
      )

  summary = {
      "any_running": any_running,
      "upscale_batch": upscale_info,
      "generate_batch": generate_info,
      "counts": counts_dict,
      "zips": {
          "zipped_images": zip_summary["zipped_images"],
          "zip_parts": zip_summary["zip_parts"],
          "zip_files": zip_summary["zip_files"],
      },
      "manifest": manifest_info,
      "final_images_gcs_prefix": f"{store.gcs_uri('final_images')}/",
      "total_cost_usd": total_cost_usd,
  }
  store.write_json("state/export_summary.json", summary)
  return summary
