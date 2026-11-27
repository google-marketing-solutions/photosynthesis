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

import datetime
import json
import logging
import threading
from typing import Any

from photosynthesis.exporter import collect_status_and_export
from photosynthesis.gcs_store import GcsRunStore
from photosynthesis.models import CatalogItem
from photosynthesis.models import MODEL_FLASH_IMAGE
from photosynthesis.models import MODEL_LANCZOS
from photosynthesis.prober import probe_urls_concurrent
from photosynthesis.vertex_runner import build_and_submit_vertex_batch
from photosynthesis.vertex_runner import build_generation_task_specs
from photosynthesis.vertex_runner import build_upscale_task_specs
from photosynthesis.vertex_runner import compute_catalog_gaps
from photosynthesis.vertex_runner import create_vertex_client
from photosynthesis.vertex_runner import run_generation_pilot
from photosynthesis.vertex_runner import run_lanczos_batch
from photosynthesis.vertex_runner import run_upscale_pilot

logger = logging.getLogger(__name__)


def _utc_now_iso() -> str:
  return datetime.datetime.now(datetime.timezone.utc).isoformat()


def _write_worker_status(
    store: GcsRunStore,
    action: str,
    status: str,
    detail: dict[str, Any] | None = None,
    error: str = "",
) -> dict[str, Any]:
  payload = {
      "action": action,
      "status": status,
      "updated_at": _utc_now_iso(),
      "detail": detail or {},
      "error": error,
  }
  store.write_json("state/worker_status.json", payload)
  return payload


def _load_catalog(store: GcsRunStore) -> list[CatalogItem]:
  raw = store.read_json("state/catalog.json", default=[]) or []
  if not raw:
    raise RuntimeError("Catalog not found in run state.")
  return [CatalogItem.from_dict(entry) for entry in raw]


def execute_action(
    action: str,
    store: GcsRunStore,
    project: str,
    payload: dict[str, Any] | None = None,
    vertex_client: Any = None,
    check_dns: bool = True,
) -> dict[str, Any]:
  """Executes a pipeline stage for a run and persists updated state to GCS."""
  params = payload or {}
  _write_worker_status(store, action, "running", {"params": params})
  try:
    meta = store.read_json("state/run_meta.json", default={}) or {}
    items = _load_catalog(store)
    target_w = int(meta.get("target_w", 1500))
    target_h = int(meta.get("target_h", 1500))
    fit_mode = str(params.get("fit_mode") or meta.get("fit_mode", "pad"))

    def _get_vertex(model_name: str) -> Any:
      if model_name == MODEL_LANCZOS:
        return None
      return vertex_client or create_vertex_client(project)

    if action == "probe":
      existing_cache = (
          store.read_json("cache/url_dimensions_cache.json", default={}) or {}
      )
      dims_map = probe_urls_concurrent(
          [it.image_link for it in items if it.image_link],
          existing_cache=existing_cache,
          check_dns=check_dns,
      )
      store.write_json("cache/url_dimensions_cache.json", dims_map)
      gaps = compute_catalog_gaps(
          items,
          dims_map,
          target_w=target_w,
          target_h=target_h,
          run_upscale=bool(meta.get("run_upscale", True)),
          run_generate=bool(meta.get("run_generate", True)),
          upscale_model=str(meta.get("upscale_model", MODEL_FLASH_IMAGE)),
          generation_model=str(meta.get("generation_model", MODEL_FLASH_IMAGE)),
      )
      store.write_json("state/catalog.json", [it.to_dict() for it in items])
      meta["gaps"] = gaps
      meta["probed"] = True
      meta["updated_at"] = _utc_now_iso()
      store.write_json("state/run_meta.json", meta)
      result = {"gaps": gaps}

    elif action == "pilot_upscale":
      model_name = str(
          params.get("model") or meta.get("upscale_model", MODEL_FLASH_IMAGE)
      )
      count = max(1, min(10, int(params.get("count", 10))))
      result = run_upscale_pilot(
          items,
          store,
          _get_vertex(model_name),
          model_name=model_name,
          target_w=target_w,
          target_h=target_h,
          fit_mode=fit_mode,
          pilot_count=count,
          check_dns=check_dns,
      )

    elif action == "pilot_generate":
      model_name = str(
          params.get("model") or meta.get("generation_model", MODEL_FLASH_IMAGE)
      )
      count = max(1, min(10, int(params.get("count", 10))))
      result = run_generation_pilot(
          items,
          store,
          _get_vertex(model_name),
          model_name=model_name,
          target_w=target_w,
          target_h=target_h,
          fit_mode=fit_mode,
          pilot_count=count,
          check_dns=check_dns,
      )

    elif action == "submit_upscale":
      model_name = str(
          params.get("model") or meta.get("upscale_model", MODEL_FLASH_IMAGE)
      )
      scope = str(params.get("scope") or "all")
      max_items = int(params.get("max_items") or 0)
      retry_failed_only = bool(params.get("retry_failed_only", False))
      force_resubmit = bool(params.get("force_resubmit", False))
      specs = build_upscale_task_specs(
          items, target_w, target_h, scope=scope, max_items=max_items
      )
      if model_name == MODEL_LANCZOS:
        result = run_lanczos_batch(
            specs,
            store,
            target_w=target_w,
            target_h=target_h,
            fit_mode=fit_mode,
            force_resubmit=force_resubmit,
            retry_failed_only=retry_failed_only,
            check_dns=check_dns,
        )
      else:
        result = build_and_submit_vertex_batch(
            step_tag="step4_upscale",
            model_name=model_name,
            task_specs=specs,
            vertex_client=_get_vertex(model_name),
            store=store,
            target_w=target_w,
            target_h=target_h,
            fit_mode=fit_mode,
            force_resubmit=force_resubmit,
            retry_failed_only=retry_failed_only,
            check_dns=check_dns,
        )

    elif action == "submit_generate":
      model_name = str(
          params.get("model") or meta.get("generation_model", MODEL_FLASH_IMAGE)
      )
      gen_life = bool(params.get("generate_lifestyle", True))
      gen_add = bool(params.get("generate_additional", True))
      max_items = int(params.get("max_items") or 0)
      retry_failed_only = bool(params.get("retry_failed_only", False))
      force_resubmit = bool(params.get("force_resubmit", False))
      specs = build_generation_task_specs(
          items,
          target_w,
          target_h,
          generate_lifestyle=gen_life,
          generate_additional=gen_add,
          max_items=max_items,
      )
      result = build_and_submit_vertex_batch(
          step_tag="step5_generate",
          model_name=model_name,
          task_specs=specs,
          vertex_client=_get_vertex(model_name),
          store=store,
          target_w=target_w,
          target_h=target_h,
          fit_mode=fit_mode,
          force_resubmit=force_resubmit,
          retry_failed_only=retry_failed_only,
          check_dns=check_dns,
      )

    elif action == "export":
      build_zips = bool(params.get("build_zips", True))
      client = vertex_client or (
          create_vertex_client(project) if project else None
      )
      result = collect_status_and_export(
          store, client, items, build_zips=build_zips
      )

    else:
      raise ValueError(f"Unsupported worker action: '{action}'.")

    _write_worker_status(store, action, "completed", {"summary": result})
    return result
  except Exception as exc:
    logger.exception("Worker action '%s' failed", action)
    _write_worker_status(store, action, "failed", error=str(exc)[:400])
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
      return {"mode": "sync", "status": "completed", "result": result}

    if self.enable_cloud_run_jobs:
      return self._dispatch_cloud_run_job(action, run_id, store, payload or {})

    _write_worker_status(
        store, action, "queued", {"mode": "local_thread", "params": payload}
    )

    def _bg() -> None:
      try:
        execute_action(
            action=action,
            store=store,
            project=self.project,
            payload=payload,
            vertex_client=vertex_client,
            check_dns=check_dns,
        )
      except Exception:
        logger.warning("Background thread action %s failed", action)

    thread = threading.Thread(target=_bg, daemon=True)
    thread.start()
    return {"mode": "local_thread", "status": "queued"}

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
    _write_worker_status(
        store, action, "queued", {"mode": "cloud_run_job", "job": job_resource}
    )
    operation = client.run_job(request=req)
    exec_name = getattr(getattr(operation, "metadata", None), "name", "")
    return {
        "mode": "cloud_run_job",
        "status": "queued",
        "job": job_resource,
        "execution": exec_name,
    }
