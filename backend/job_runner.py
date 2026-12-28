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
"""Execution engine shared by FastAPI BFF and Cloud Run Job workers."""

from collections.abc import Callable
from collections.abc import Mapping
from collections.abc import Sequence
import json
import logging
import os
import threading
import time
import types
from typing import Any

from photosynthesis.exporter import collect_status_and_export
from photosynthesis.gcs_store import CancellableTimer
from photosynthesis.gcs_store import GcsRunStore
from photosynthesis.gcs_store import ThrottledJsonWriter
from photosynthesis.models import build_cloud_run_console_url
from photosynthesis.models import build_vertex_batch_console_url
from photosynthesis.models import CatalogItem
from photosynthesis.models import MODEL_FLASH_LITE
from photosynthesis.models import MODEL_LANCZOS
from photosynthesis.models import utc_now_iso
from photosynthesis.prober import probe_urls_concurrent
from photosynthesis.prompts import load_prompt_config
from photosynthesis.prompts import reroute_catalog_items
from photosynthesis.taxonomy import FALLBACK_L1_GPC_MAP
from photosynthesis.vertex_runner import build_and_submit_vertex_batch
from photosynthesis.vertex_runner import build_generation_task_specs
from photosynthesis.vertex_runner import build_upscale_task_specs
from photosynthesis.vertex_runner import compute_catalog_gaps
from photosynthesis.vertex_runner import create_vertex_client
from photosynthesis.vertex_runner import run_generation_pilot
from photosynthesis.vertex_runner import run_lanczos_batch
from photosynthesis.vertex_runner import run_upscale_pilot

logger = logging.getLogger(__name__)

DEFAULT_PROGRESS_THROTTLE_SEC = 1.2
_GLOBAL_WORKER_STATUS_PATH = "state/worker_status.json"
_DISPATCH_ERROR_MAX_LEN = 300
_DEFAULT_STATUS_PHASES = types.MappingProxyType({
    "completed": "completed",
    "failed": "failed",
})
BATCH_STEP_STATUS_PATHS = types.MappingProxyType({
    "submit_upscale": "state/batch_status_upscale.json",
    "submit_generate": "state/batch_status_generate.json",
})


def _status_paths_for_action(action: str) -> tuple[str, ...]:
  """Returns the GCS status object paths persisted for an action."""
  step_path = BATCH_STEP_STATUS_PATHS.get(action)
  if step_path:
    return (_GLOBAL_WORKER_STATUS_PATH, step_path)
  return (_GLOBAL_WORKER_STATUS_PATH,)


def _build_worker_status_payload(
    action: str,
    status: str,
    detail: Mapping[str, Any] | None = None,
    error: str = "",
    *,
    phase: str | None = None,
    message: str = "",
    current: int = 0,
    total: int = 0,
    percent: int | None = None,
    current_item: Mapping[str, Any] | None = None,
    started_at: str | None = None,
    console_url: str = "",
    batch_console_urls: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
  """Builds a normalized worker status payload for GCS persistence."""
  now_iso = utc_now_iso()
  resolved_phase = phase or _DEFAULT_STATUS_PHASES.get(status, "starting")
  return {
      "action": action,
      "job_type": action,
      "step": action,
      "status": status,
      "phase": resolved_phase,
      "message": message,
      "current": int(current),
      "total": int(total),
      "percent": percent,
      "current_item": dict(current_item) if current_item is not None else None,
      "console_url": console_url,
      "batch_console_urls": [dict(entry) for entry in batch_console_urls or ()],
      "started_at": started_at or now_iso,
      "updated_at": now_iso,
      "detail": dict(detail) if detail else {},
      "error": error,
  }


def _write_worker_status(
    store: GcsRunStore,
    action: str,
    status: str,
    detail: Mapping[str, Any] | None = None,
    error: str = "",
    *,
    phase: str | None = None,
    message: str = "",
    current: int = 0,
    total: int = 0,
    percent: int | None = None,
    current_item: Mapping[str, Any] | None = None,
    started_at: str | None = None,
    console_url: str = "",
    batch_console_urls: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
  """Writes normalized worker status JSON to global and per-step GCS paths."""
  payload = _build_worker_status_payload(
      action,
      status,
      detail=detail,
      error=error,
      phase=phase,
      message=message,
      current=current,
      total=total,
      percent=percent,
      current_item=current_item,
      started_at=started_at,
      console_url=console_url,
      batch_console_urls=batch_console_urls,
  )
  for status_path in _status_paths_for_action(action):
    store.write_json(status_path, payload)
  return payload


def _rollback_queued_cloud_run_status(
    store: GcsRunStore,
    *,
    action: str,
    started_at: str,
    job_resource: str,
    console_url: str,
    error: str,
) -> None:
  """Transitions still-queued status files for a failed dispatch to failed.

  Inspects each target status file independently and performs a
  generation-checked conditional write (`if_generation_match`) so a concurrent
  sibling step, retry, or fast worker that updates the object before or during
  rollback is never overwritten. Secondary GCS errors are logged as warnings
  and suppressed so they never mask the original dispatch exception.

  Args:
    store: Backing GCS run store.
    action: Pipeline action identifier whose dispatch failed.
    started_at: ISO-8601 UTC timestamp recorded in the pre-RPC queued write.
    job_resource: Full Cloud Run Job resource path attempted for dispatch.
    console_url: Fallback Cloud Run Job console deep link.
    error: Dispatch failure message, truncated to 300 characters.
  """
  failed_payload = _build_worker_status_payload(
      action,
      "failed",
      detail={
          "mode": "cloud_run_job",
          "job": job_resource,
          "execution": "",
      },
      error=error[:_DISPATCH_ERROR_MAX_LEN],
      phase="failed",
      message="Failed to dispatch Cloud Run Job.",
      started_at=started_at,
      console_url=console_url,
  )
  for status_path in _status_paths_for_action(action):
    try:
      current_state, generation = store.read_json_with_generation(
          status_path, default={}
      )
      if not isinstance(current_state, dict) or generation is None:
        continue
      if (
          current_state.get("step") == action
          and current_state.get("status") == "queued"
          and current_state.get("started_at") == started_at
      ):
        if not store.write_json_if_generation_match(
            status_path, failed_payload, generation=generation
        ):
          logger.info(
              "Skipped queued Cloud Run status rollback at %s for '%s'"
              " because status was updated concurrently.",
              status_path,
              action,
          )
    except Exception:
      # Secondary GCS errors must not mask the original dispatch failure or
      # prevent rolling back the remaining status file.
      logger.warning(
          "Failed to roll back queued Cloud Run status at %s for '%s'",
          status_path,
          action,
          exc_info=True,
      )


class ProgressReporter:
  """Thread-safe throttled reporter enforcing a strict per-object min interval.

  Attributes:
    store: Backing GCS run store.
    step: Pipeline action identifier (e.g. `probe`, `submit_upscale`).
    throttle_sec: Minimum interval in seconds between writes per GCS object.
    started_at: ISO-8601 UTC start timestamp preserved across updates.
    console_url: Cloud Run worker Cloud Console deep link retained on updates.
    batch_console_urls: List of Gemini Platform batch shard Cloud Console links.
  """

  def __init__(
      self,
      store: GcsRunStore,
      step: str,
      throttle_sec: float = DEFAULT_PROGRESS_THROTTLE_SEC,
      started_at: str | None = None,
      clock: Callable[[], float] | None = None,
      sleep_fn: Callable[[float], None] | None = None,
      timer_factory: (
          Callable[[float, Callable[[], None]], CancellableTimer] | None
      ) = None,
      console_url: str = "",
      initial_write_ts: float | None = None,
  ):
    """Initializes a throttled progress reporter for a single job step.

    Args:
      store: Backing GCS run store.
      step: Pipeline action identifier (e.g. `probe`, `submit_upscale`).
      throttle_sec: Minimum interval in seconds between GCS writes per object.
      started_at: Optional inherited ISO-8601 UTC start timestamp; passing None
        defaults to the current UTC timestamp.
      clock: Optional monotonic clock callable; defaults to `time.monotonic`.
      sleep_fn: Optional sleep callable used for terminal flush backoff;
        defaults to `time.sleep`.
      timer_factory: Optional cancellable timer factory for trailing flushes;
        defaults to a daemon `threading.Timer`.
      console_url: Optional Cloud Run console deep link to retain on updates.
      initial_write_ts: Optional timestamp of a preceding external status write;
        passing None allows an immediate first write.
    """
    self.store = store
    self.step = step
    self.throttle_sec = max(0.0, float(throttle_sec))
    self.started_at = started_at or utc_now_iso()
    self.console_url = console_url
    self.batch_console_urls: list[dict[str, Any]] = []
    self._clock = clock or time.monotonic
    self._sleep = sleep_fn or time.sleep
    self._lock = threading.Lock()
    self._last_phase: str | None = None
    self._last_current: int = 0
    self._last_total: int = 0
    self._global_writer = ThrottledJsonWriter(
        store,
        "state/worker_status.json",
        min_interval_sec=self.throttle_sec,
        clock=self._clock,
        sleep_fn=self._sleep,
        timer_factory=timer_factory,
        initial_write_ts=initial_write_ts,
    )
    step_path = BATCH_STEP_STATUS_PATHS.get(step)
    self._step_writer: ThrottledJsonWriter | None = None
    if step_path:
      self._step_writer = ThrottledJsonWriter(
          store,
          step_path,
          min_interval_sec=self.throttle_sec,
          clock=self._clock,
          sleep_fn=self._sleep,
          timer_factory=timer_factory,
          initial_write_ts=initial_write_ts,
      )

  def flush_pending(self) -> bool:
    """Flushes any pending trailing-edge progress snapshots."""
    flushed_global = self._global_writer.flush_pending()
    flushed_step = (
        self._step_writer.flush_pending()
        if self._step_writer is not None
        else False
    )
    return flushed_global or flushed_step

  def _build_payload(
      self,
      phase: str,
      message: str,
      *,
      current: int,
      total: int,
      percent: int | None,
      current_item: dict[str, Any] | None,
      status: str,
      detail: dict[str, Any] | None,
      error: str,
  ) -> dict[str, Any]:
    """Builds a normalized worker status payload for GCS persistence."""
    cur_int = max(0, int(current))
    tot_int = max(0, int(total))
    if percent is None:
      if tot_int > 0:
        pct_val: int | None = max(
            0, min(100, int(round((cur_int / tot_int) * 100)))
        )
      else:
        pct_val = None
    else:
      pct_val = max(0, min(100, int(percent)))
    return {
        "action": self.step,
        "job_type": self.step,
        "step": self.step,
        "status": status,
        "phase": phase,
        "message": message,
        "current": cur_int,
        "total": tot_int,
        "percent": pct_val,
        "current_item": current_item,
        "console_url": self.console_url,
        "batch_console_urls": list(self.batch_console_urls),
        "started_at": self.started_at,
        "updated_at": utc_now_iso(),
        "detail": detail or {},
        "error": error,
    }

  def update(
      self,
      phase: str,
      message: str,
      *,
      current: int = 0,
      total: int = 0,
      percent: int | None = None,
      current_item: dict[str, Any] | None = None,
      status: str = "running",
      detail: dict[str, Any] | None = None,
      error: str = "",
      console_url: str | None = None,
      batch_console_urls: list[dict[str, Any]] | None = None,
  ) -> dict[str, Any] | None:
    """Records a progress or terminal status update enforcing min interval.

    Non-terminal updates (`status == "running"`) inside the throttle window are
    coalesced and flushed on the trailing edge; terminal updates (`completed` or
    `failed`) sleep out any remaining window and retry transient write failures.

    Args:
      phase: Pipeline phase identifier.
      message: Human-readable status text.
      current: Current item index or completed count.
      total: Total expected items.
      percent: Explicit completion percentage (0-100), or None to compute.
      current_item: Optional active SKU metadata dictionary.
      status: Worker lifecycle state (`running`, `completed`, `failed`).
      detail: Optional structured diagnostic metadata.
      error: Error description when `status` is `failed`.
      console_url: Optional Cloud Run console deep link to retain.
      batch_console_urls: Optional list of Gemini Platform batch console links.

    Returns:
      The persisted status payload if written immediately, or None if throttled.

    Raises:
      Exception: Re-raises the first terminal GCS write error after attempting
        both global and per-step status writes.
    """
    with self._lock:
      if console_url is not None:
        self.console_url = console_url
      if batch_console_urls is not None:
        self.batch_console_urls = list(batch_console_urls)
      payload = self._build_payload(
          phase=phase,
          message=message,
          current=current,
          total=total,
          percent=percent,
          current_item=current_item,
          status=status,
          detail=detail,
          error=error,
      )
      self._last_phase = phase
      self._last_current = payload["current"]
      self._last_total = payload["total"]

      is_terminal = status in ("completed", "failed")
      first_exc: Exception | None = None
      wrote_global = False
      wrote_step = False
      try:
        wrote_global = self._global_writer.write(payload, terminal=is_terminal)
      except Exception as exc:
        first_exc = exc
      if self._step_writer is not None:
        try:
          wrote_step = self._step_writer.write(payload, terminal=is_terminal)
        except Exception as exc:
          if first_exc is None:
            first_exc = exc
      if first_exc is not None:
        raise first_exc
      return payload if (wrote_global or wrote_step) else None

  def emit(self, event: dict[str, Any]) -> dict[str, Any] | None:
    """Callback adapter accepting progress event dicts from pipeline modules.

    Args:
      event: Progress event dictionary containing optional `phase`, `message`,
        `current`, `total`, `percent`, `current_item`, `status`, `detail`, and
        `error` keys.

    Returns:
      The written status payload if flushed immediately, or None if coalesced.
    """
    return self.update(
        phase=str(event.get("phase") or self._last_phase or "starting"),
        message=str(event.get("message") or ""),
        current=int(event.get("current", self._last_current) or 0),
        total=int(event.get("total", self._last_total) or 0),
        percent=event.get("percent"),
        current_item=event.get("current_item"),
        status=str(event.get("status") or "running"),
        detail=event.get("detail"),
        error=str(event.get("error") or ""),
    )

  def complete(
      self,
      message: str,
      detail: dict[str, Any] | None = None,
      current: int | None = None,
      total: int | None = None,
      batch_console_urls: list[dict[str, Any]] | None = None,
  ) -> dict[str, Any]:
    """Sleeps out any remaining throttle window and writes completed status."""
    final_total = self._last_total if total is None else max(0, int(total))
    final_current = final_total if current is None else max(0, int(current))
    payload = self.update(
        phase="completed",
        message=message,
        current=final_current,
        total=final_total,
        percent=100,
        current_item=None,
        status="completed",
        detail=detail,
        batch_console_urls=batch_console_urls,
    )
    return payload or {}

  def fail(self, error: str, message: str | None = None) -> dict[str, Any]:
    """Sleeps out any remaining throttle window and writes failed status."""
    short_err = (error or "Unknown error")[:400]
    payload = self.update(
        phase="failed",
        message=message or f"Task failed: {short_err[:160]}",
        current=self._last_current,
        total=self._last_total,
        percent=None,
        current_item=None,
        status="failed",
        error=short_err,
    )
    return payload or {}


def _load_catalog(store: GcsRunStore) -> list[CatalogItem]:
  raw = store.read_json("state/catalog.json", default=[]) or []
  if not raw:
    raise RuntimeError("Catalog not found in run state.")
  return [CatalogItem.from_dict(entry) for entry in raw]


def _load_cached_taxonomy(store: GcsRunStore) -> dict[str, str]:
  """Loads cached GPC taxonomy from root or run store, falling back to L1."""
  root = store.root_store()
  cached = root.read_json("cache/gpc_taxonomy.json", default=None)
  if isinstance(cached, dict) and cached:
    return {str(k): str(v) for k, v in cached.items()}
  if root is not store:
    run_cached = store.read_json("cache/gpc_taxonomy.json", default=None)
    if isinstance(run_cached, dict) and run_cached:
      return {str(k): str(v) for k, v in run_cached.items()}
  return dict(FALLBACK_L1_GPC_MAP)


def run_probe_job(
    store: GcsRunStore,
    items: list[CatalogItem],
    meta: dict[str, Any],
    reporter: ProgressReporter,
    check_dns: bool = True,
) -> dict[str, Any]:
  """Probes catalog source image dimensions and persists gap analysis."""
  target_w = int(meta.get("target_w", 1500))
  target_h = int(meta.get("target_h", 1500))
  existing_cache = (
      store.read_json("cache/url_dimensions_cache.json", default={}) or {}
  )
  urls = [it.image_link for it in items if it.image_link]
  dims_map = probe_urls_concurrent(
      urls,
      existing_cache=existing_cache,
      check_dns=check_dns,
      progress_cb=reporter.emit,
  )
  store.write_json("cache/url_dimensions_cache.json", dims_map)
  # Load latest global prompts AFTER probing finishes so any mid-probe prompt
  # edits or new custom categories are reflected in catalog routing and gaps.
  prompt_config = load_prompt_config(store)
  gpc_map = _load_cached_taxonomy(store)
  reroute_catalog_items(items, gpc_map, prompt_config)
  gaps = compute_catalog_gaps(
      items,
      dims_map,
      target_w=target_w,
      target_h=target_h,
      run_upscale=bool(meta.get("run_upscale", True)),
      run_generate=bool(meta.get("run_generate", True)),
      upscale_model=str(meta.get("upscale_model", MODEL_FLASH_LITE)),
      generation_model=str(meta.get("generation_model", MODEL_FLASH_LITE)),
      prompt_config=prompt_config,
  )
  store.write_json("state/catalog.json", [it.to_dict() for it in items])
  latest_meta = store.read_json("state/run_meta.json", default=meta) or meta
  latest_meta["gaps"] = gaps
  latest_meta["probed"] = True
  latest_meta["updated_at"] = utc_now_iso()
  store.write_json("state/run_meta.json", latest_meta)
  return {"gaps": gaps}


def run_pilot_upscale(
    store: GcsRunStore,
    items: list[CatalogItem],
    meta: dict[str, Any],
    params: dict[str, Any],
    vertex_client: Any,
    reporter: ProgressReporter,
    check_dns: bool = True,
) -> dict[str, Any]:
  """Runs Step 2A real-time main image upscaling pilot with live progress."""
  target_w = int(meta.get("target_w", 1500))
  target_h = int(meta.get("target_h", 1500))
  fit_mode = str(params.get("fit_mode") or meta.get("fit_mode", "pad"))
  model_name = str(
      params.get("model") or meta.get("upscale_model", MODEL_FLASH_LITE)
  )
  count = max(1, min(10, int(params.get("count", 10))))
  prompt_config = load_prompt_config(store)
  return run_upscale_pilot(
      items,
      store,
      vertex_client,
      model_name=model_name,
      target_w=target_w,
      target_h=target_h,
      fit_mode=fit_mode,
      pilot_count=count,
      check_dns=check_dns,
      progress_cb=reporter.emit,
      prompt_config=prompt_config,
  )


def run_pilot_generate(
    store: GcsRunStore,
    items: list[CatalogItem],
    meta: dict[str, Any],
    params: dict[str, Any],
    vertex_client: Any,
    reporter: ProgressReporter,
    check_dns: bool = True,
) -> dict[str, Any]:
  """Runs Step 3A real-time studio & lifestyle pilot with live progress."""
  target_w = int(meta.get("target_w", 1500))
  target_h = int(meta.get("target_h", 1500))
  fit_mode = str(params.get("fit_mode") or meta.get("fit_mode", "pad"))
  model_name = str(
      params.get("model") or meta.get("generation_model", MODEL_FLASH_LITE)
  )
  count = max(1, min(10, int(params.get("count", 10))))
  prompt_config = load_prompt_config(store)
  reroute_catalog_items(items, _load_cached_taxonomy(store), prompt_config)
  return run_generation_pilot(
      items,
      store,
      vertex_client,
      model_name=model_name,
      target_w=target_w,
      target_h=target_h,
      fit_mode=fit_mode,
      pilot_count=count,
      check_dns=check_dns,
      progress_cb=reporter.emit,
      prompt_config=prompt_config,
  )


def run_batch_upscale(
    store: GcsRunStore,
    items: list[CatalogItem],
    meta: dict[str, Any],
    params: dict[str, Any],
    vertex_client: Any,
    reporter: ProgressReporter,
    check_dns: bool = True,
    project_id: str = "",
) -> dict[str, Any]:
  """Runs Step 2B Lanczos or Gemini Platform Batch upscale submission."""
  target_w = int(meta.get("target_w", 1500))
  target_h = int(meta.get("target_h", 1500))
  fit_mode = str(params.get("fit_mode") or meta.get("fit_mode", "pad"))
  model_name = str(
      params.get("model") or meta.get("upscale_model", MODEL_FLASH_LITE)
  )
  scope = str(params.get("scope") or "all")
  max_items = int(params.get("max_items") or 0)
  retry_failed_only = bool(params.get("retry_failed_only", False))
  force_resubmit = bool(params.get("force_resubmit", False))
  prompt_config = load_prompt_config(store)
  specs = build_upscale_task_specs(
      items,
      target_w,
      target_h,
      scope=scope,
      max_items=max_items,
      prompt_config=prompt_config,
  )
  if model_name == MODEL_LANCZOS:
    return run_lanczos_batch(
        specs,
        store,
        target_w=target_w,
        target_h=target_h,
        fit_mode=fit_mode,
        force_resubmit=force_resubmit,
        retry_failed_only=retry_failed_only,
        check_dns=check_dns,
        progress_cb=reporter.emit,
    )
  return build_and_submit_vertex_batch(
      step_tag="step4_upscale",
      model_name=model_name,
      task_specs=specs,
      vertex_client=vertex_client,
      store=store,
      target_w=target_w,
      target_h=target_h,
      fit_mode=fit_mode,
      force_resubmit=force_resubmit,
      retry_failed_only=retry_failed_only,
      check_dns=check_dns,
      progress_cb=reporter.emit,
      project_id=project_id,
  )


def run_batch_generate(
    store: GcsRunStore,
    items: list[CatalogItem],
    meta: dict[str, Any],
    params: dict[str, Any],
    vertex_client: Any,
    reporter: ProgressReporter,
    check_dns: bool = True,
    project_id: str = "",
) -> dict[str, Any]:
  """Runs Step 3B Batch generation submission with live progress.

  Submits generation tasks to Gemini Platform Batch.
  """
  target_w = int(meta.get("target_w", 1500))
  target_h = int(meta.get("target_h", 1500))
  fit_mode = str(params.get("fit_mode") or meta.get("fit_mode", "pad"))
  model_name = str(
      params.get("model") or meta.get("generation_model", MODEL_FLASH_LITE)
  )
  gen_life = bool(params.get("generate_lifestyle", True))
  gen_add = bool(params.get("generate_additional", True))
  max_items = int(params.get("max_items") or 0)
  retry_failed_only = bool(params.get("retry_failed_only", False))
  force_resubmit = bool(params.get("force_resubmit", False))
  prompt_config = load_prompt_config(store)
  reroute_catalog_items(items, _load_cached_taxonomy(store), prompt_config)
  specs = build_generation_task_specs(
      items,
      target_w,
      target_h,
      generate_lifestyle=gen_life,
      generate_additional=gen_add,
      max_items=max_items,
      prompt_config=prompt_config,
  )
  return build_and_submit_vertex_batch(
      step_tag="step5_generate",
      model_name=model_name,
      task_specs=specs,
      vertex_client=vertex_client,
      store=store,
      target_w=target_w,
      target_h=target_h,
      fit_mode=fit_mode,
      force_resubmit=force_resubmit,
      retry_failed_only=retry_failed_only,
      check_dns=check_dns,
      progress_cb=reporter.emit,
      project_id=project_id,
  )


def run_export_job(
    store: GcsRunStore,
    items: list[CatalogItem],
    params: dict[str, Any],
    vertex_client: Any,
    reporter: ProgressReporter,
    project_id: str = "",
) -> dict[str, Any]:
  """Polls batch jobs, unpacks finished outputs, and exports ZIPs + CSV."""
  build_zips = bool(params.get("build_zips", True))
  return collect_status_and_export(
      store,
      vertex_client,
      items,
      build_zips=build_zips,
      progress_cb=reporter.emit,
      project_id=project_id,
  )


def _extract_batch_console_urls(
    result: dict[str, Any], project_id: str
) -> list[dict[str, Any]]:
  """Extracts [{shard, job_name, console_url}] from a batch submit result."""
  state = result.get("state")
  if not isinstance(state, dict):
    return []
  entries: list[dict[str, Any]] = []
  for job in state.get("jobs") or []:
    job_name = str(job.get("job_name") or "")
    url = str(job.get("console_url") or "") or build_vertex_batch_console_url(
        job_name, project_id=project_id
    )
    if url:
      raw_shard = job.get("shard")
      shard_num = int(raw_shard) if raw_shard is not None else len(entries) + 1
      entries.append({
          "shard": shard_num,
          "job_name": job_name,
          "console_url": url,
      })
  return entries


def execute_action(
    action: str,
    store: GcsRunStore,
    project: str,
    payload: dict[str, Any] | None = None,
    vertex_client: Any = None,
    check_dns: bool = True,
    initial_write_ts: float | None = None,
    throttle_sec: float = DEFAULT_PROGRESS_THROTTLE_SEC,
) -> dict[str, Any]:
  """Executes a pipeline stage for a run and persists updated state to GCS."""
  params = payload or {}
  step_path = BATCH_STEP_STATUS_PATHS.get(action)
  prior_status = (
      (store.read_json(step_path, default={}) or {})
      if step_path
      else (store.read_json("state/worker_status.json", default={}) or {})
  )
  inherited_console_url = ""
  if prior_status.get("step") == action and prior_status.get("status") in (
      "queued",
      "running",
  ):
    inherited_console_url = str(prior_status.get("console_url") or "")
  cloud_run_exec = os.environ.get("CLOUD_RUN_EXECUTION", "").strip()
  if cloud_run_exec and project:
    env_region = os.environ.get("GCP_REGION", "").strip()
    env_job = (
        os.environ.get("CLOUD_RUN_JOB", "").strip()
        or os.environ.get("CLOUD_RUN_JOB_NAME", "").strip()
    )
    if cloud_run_exec.startswith("projects/"):
      exec_resource = cloud_run_exec
    elif env_region and env_job:
      exec_resource = (
          f"projects/{project}/locations/{env_region}/jobs/{env_job}/"
          f"executions/{cloud_run_exec}"
      )
    else:
      exec_resource = ""
    env_console_url = build_cloud_run_console_url(
        project, env_region, env_job, exec_resource
    )
    if env_console_url:
      inherited_console_url = env_console_url
  inherited_started_at: str | None = None
  if (
      prior_status.get("step") == action
      and prior_status.get("status") == "queued"
  ):
    inherited_started_at = str(prior_status.get("started_at") or "") or None
  reporter = ProgressReporter(
      store=store,
      step=action,
      throttle_sec=throttle_sec,
      started_at=inherited_started_at or None,
      console_url=inherited_console_url,
      initial_write_ts=initial_write_ts,
  )
  batch_console_urls: list[dict[str, Any]] = []
  try:
    reporter.update(
        phase="starting",
        message=f"Starting {action.replace('_', ' ')}...",
        detail={"params": params},
    )
    meta = store.read_json("state/run_meta.json", default={}) or {}
    items = _load_catalog(store)

    def _get_vertex(model_name: str) -> Any:
      if model_name == MODEL_LANCZOS:
        return None
      return vertex_client or create_vertex_client(project)

    if action == "probe":
      result = run_probe_job(store, items, meta, reporter, check_dns=check_dns)
      done_msg = f"Probed {len(items)} catalog SKU(s) and computed gap sizing."

    elif action == "pilot_upscale":
      model_name = str(
          params.get("model") or meta.get("upscale_model", MODEL_FLASH_LITE)
      )
      result = run_pilot_upscale(
          store,
          items,
          meta,
          params,
          _get_vertex(model_name),
          reporter,
          check_dns=check_dns,
      )
      done_msg = (
          f"Upscale pilot finished ({result.get('ok_count', 0)}/"
          f"{result.get('count', 0)} succeeded)."
      )

    elif action == "pilot_generate":
      model_name = str(
          params.get("model") or meta.get("generation_model", MODEL_FLASH_LITE)
      )
      result = run_pilot_generate(
          store,
          items,
          meta,
          params,
          _get_vertex(model_name),
          reporter,
          check_dns=check_dns,
      )
      done_msg = (
          f"Generation pilot finished ({result.get('ok_assets', 0)} asset(s)"
          f" across {result.get('count', 0)} SKU(s))."
      )

    elif action == "submit_upscale":
      model_name = str(
          params.get("model") or meta.get("upscale_model", MODEL_FLASH_LITE)
      )
      result = run_batch_upscale(
          store,
          items,
          meta,
          params,
          _get_vertex(model_name),
          reporter,
          check_dns=check_dns,
          project_id=project,
      )
      batch_console_urls = _extract_batch_console_urls(result, project)
      if model_name == MODEL_LANCZOS:
        done_msg = (
            f"Pillow Lanczos upscaling complete ({result.get('ok_count', 0)}"
            f" succeeded, {result.get('reused_count', 0)} reused)."
        )
      elif result.get("already_submitted"):
        done_msg = "Main upscaling batch was already submitted."
      elif result.get("already_complete"):
        done_msg = (
            "All main upscale tasks already completed"
            f" ({result.get('reused_count', 0)} reused)."
        )
      else:
        done_msg = (
            f"Submitted {result.get('submitted_count', 0)} main upscale"
            " request(s) to Gemini Platform Batch."
        )

    elif action == "submit_generate":
      model_name = str(
          params.get("model") or meta.get("generation_model", MODEL_FLASH_LITE)
      )
      result = run_batch_generate(
          store,
          items,
          meta,
          params,
          _get_vertex(model_name),
          reporter,
          check_dns=check_dns,
          project_id=project,
      )
      batch_console_urls = _extract_batch_console_urls(result, project)
      if result.get("already_submitted"):
        done_msg = "Generation batch was already submitted."
      elif result.get("already_complete"):
        done_msg = (
            "All generation tasks already completed"
            f" ({result.get('reused_count', 0)} reused)."
        )
      else:
        done_msg = (
            f"Submitted {result.get('submitted_count', 0)} generation"
            " request(s) to Gemini Platform Batch."
        )

    elif action == "export":
      client = vertex_client or (
          create_vertex_client(project) if project else None
      )
      result = run_export_job(
          store, items, params, client, reporter, project_id=project
      )
      zips_count = (result.get("zips") or {}).get("zip_parts", 0)
      done_msg = f"Export complete ({zips_count} ZIP archive(s) ready)."

    else:
      raise ValueError(f"Unsupported worker action: '{action}'.")

    reporter.complete(
        done_msg,
        detail={"summary": result},
        batch_console_urls=batch_console_urls,
    )
    return result
  except Exception as exc:
    logger.exception("Worker action '%s' failed", action)
    try:
      reporter.fail(str(exc))
    except Exception:
      logger.exception("Failed persisting worker error state for '%s'", action)
    raise


class JobDispatcher:
  """Dispatches heavy tasks to Cloud Run Jobs or local background threads."""

  def __init__(
      self,
      project: str,
      region: str,
      cloud_run_job_name: str = "",
      enable_cloud_run_jobs: bool = False,
  ):
    self.project = project
    self.region = region
    self.cloud_run_job_name = cloud_run_job_name
    self.enable_cloud_run_jobs = bool(
        enable_cloud_run_jobs and cloud_run_job_name and project and region
    )

  def dispatch(
      self,
      action: str,
      run_id: str,
      store: GcsRunStore,
      payload: dict[str, Any] | None = None,
      sync: bool = False,
      vertex_client: Any = None,
      check_dns: bool = True,
  ) -> dict[str, Any]:
    """Executes an action synchronously, via Cloud Run Job, or local thread."""
    if sync:
      result = execute_action(
          action=action,
          store=store,
          project=self.project,
          payload=payload,
          vertex_client=vertex_client,
          check_dns=check_dns,
      )
      return {
          "mode": "sync",
          "status": "completed",
          "console_url": "",
          "result": result,
      }

    if self.enable_cloud_run_jobs:
      return self._dispatch_cloud_run_job(action, run_id, store, payload or {})

    _write_worker_status(
        store,
        action,
        "queued",
        {"mode": "local_thread", "params": payload},
        phase="starting",
        message=f"Queued background worker for {action.replace('_', ' ')}...",
        console_url="",
    )
    queued_write_ts = time.monotonic()

    def _bg() -> None:
      try:
        execute_action(
            action=action,
            store=store,
            project=self.project,
            payload=payload,
            vertex_client=vertex_client,
            check_dns=check_dns,
            initial_write_ts=queued_write_ts,
        )
      except Exception:
        logger.warning("Background thread action %s failed", action)

    thread = threading.Thread(target=_bg, daemon=True)
    thread.start()
    return {"mode": "local_thread", "status": "queued", "console_url": ""}

  def _dispatch_cloud_run_job(
      self,
      action: str,
      run_id: str,
      store: GcsRunStore,
      payload: dict[str, Any],
  ) -> dict[str, Any]:
    """Triggers a Cloud Run Job execution with per-run env overrides."""
    from google.cloud import run_v2

    client = run_v2.JobsClient()
    job_resource = (
        f"projects/{self.project}/locations/{self.region}/jobs/"
        f"{self.cloud_run_job_name}"
    )
    env_vars = [
        run_v2.EnvVar(name="JOB_ACTION", value=action),
        run_v2.EnvVar(name="RUN_ID", value=run_id),
        run_v2.EnvVar(name="JOB_PAYLOAD_JSON", value=json.dumps(payload or {})),
    ]
    req = run_v2.RunJobRequest(
        name=job_resource,
        overrides=run_v2.RunJobRequest.Overrides(
            container_overrides=[
                run_v2.RunJobRequest.Overrides.ContainerOverride(env=env_vars)
            ]
        ),
    )
    started_at = utc_now_iso()
    fallback_console_url = build_cloud_run_console_url(
        self.project, self.region, self.cloud_run_job_name
    )
    _write_worker_status(
        store,
        action,
        "queued",
        {
            "mode": "cloud_run_job",
            "job": job_resource,
            "execution": "",
        },
        phase="starting",
        message=(
            f"Queued Cloud Run Job worker for {action.replace('_', ' ')}..."
        ),
        started_at=started_at,
        console_url=fallback_console_url,
    )
    try:
      operation = client.run_job(request=req)
    except Exception as exc:
      # Roll back any still-queued status files before propagating the dispatch
      # failure (which may be a Cloud Run API, transport, or auth exception).
      _rollback_queued_cloud_run_status(
          store,
          action=action,
          started_at=started_at,
          job_resource=job_resource,
          console_url=fallback_console_url,
          error=str(exc) or type(exc).__name__,
      )
      raise
    exec_name = getattr(getattr(operation, "metadata", None), "name", "")
    console_url = (
        build_cloud_run_console_url(
            self.project, self.region, self.cloud_run_job_name, exec_name
        )
        or fallback_console_url
    )
    # Only enrich the queued record with the execution-specific console link if
    # the worker has not already started running or completed.
    if console_url != fallback_console_url:
      step_path = BATCH_STEP_STATUS_PATHS.get(action)
      check_path = step_path or "state/worker_status.json"
      current_state = store.read_json(check_path, default={}) or {}
      if (
          current_state.get("status") == "queued"
          and current_state.get("started_at") == started_at
      ):
        _write_worker_status(
            store,
            action,
            "queued",
            {
                "mode": "cloud_run_job",
                "job": job_resource,
                "execution": exec_name,
            },
            phase="starting",
            message=(
                f"Queued Cloud Run Job worker for {action.replace('_', ' ')}..."
            ),
            started_at=started_at,
            console_url=console_url,
        )
    return {
        "mode": "cloud_run_job",
        "status": "queued",
        "job": job_resource,
        "execution": exec_name,
        "console_url": console_url,
    }
