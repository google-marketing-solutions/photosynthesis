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
"""FastAPI Backend-for-Frontend serving the Photosynthesis Web App & API."""

from collections.abc import Callable
import csv
from dataclasses import dataclass
import datetime
import hashlib
import io
import logging
import mimetypes
import os
from pathlib import Path
from typing import Any
import uuid

from backend.job_runner import JobDispatcher
from backend.security import MAX_CSV_UPLOAD_BYTES
from backend.security import RateLimitMiddleware
from backend.security import SecurityHeadersMiddleware
from backend.security import SlidingWindowRateLimiter
from backend.security import validate_artifact_download_path
from backend.security import validate_csv_upload
from backend.security import validate_run_id
from backend.security import validate_run_name
from backend.sheets_client import read_google_sheet
from backend.sheets_client import SHEET_ID_RE
from backend.sheets_client import SheetsAccessError
from fastapi import FastAPI
from fastapi import File
from fastapi import Form
from fastapi import HTTPException
from fastapi import Query
from fastapi import UploadFile
from fastapi.responses import FileResponse
from fastapi.responses import JSONResponse
from fastapi.responses import Response
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles
from photosynthesis import __version__
from photosynthesis.exporter import collect_status_and_export
from photosynthesis.exporter import summarize_persisted_batch_state
from photosynthesis.gcs_store import GcsRunStore
from photosynthesis.models import CatalogItem
from photosynthesis.models import MODEL_FLASH_LITE
from photosynthesis.models import MODEL_LANCZOS
from photosynthesis.models import parse_iso_utc
from photosynthesis.models import parse_target_size
from photosynthesis.models import sanitize_csv_cell
from photosynthesis.models import VALID_FIT_MODES
from photosynthesis.models import VALID_GENERATION_MODELS
from photosynthesis.models import VALID_UPSCALE_MODELS
from photosynthesis.prompts import get_default_prompt_config
from photosynthesis.prompts import load_prompt_config
from photosynthesis.prompts import reroute_catalog_items
from photosynthesis.prompts import reset_prompt_config
from photosynthesis.prompts import save_prompt_config
from photosynthesis.schema import build_sample_csv
from photosynthesis.schema import parse_csv_bytes
from photosynthesis.schema import SCHEMA_SPEC
from photosynthesis.schema import validate_and_normalize_rows
from photosynthesis.taxonomy import load_public_gpc_taxonomy
from photosynthesis.vertex_runner import compute_catalog_gaps
from photosynthesis.vertex_runner import create_vertex_client
from photosynthesis.vertex_runner import preflight_check_models
from pydantic import BaseModel
from pydantic import Field
import requests

logger = logging.getLogger(__name__)

FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"
SYNC_PROBE_ROW_THRESHOLD = 250
STALE_WORKER_SECONDS = 15 * 60
_UNSET = object()


def _annotate_stale_worker(
    worker_status: dict[str, Any] | None,
    stale_after_sec: int = STALE_WORKER_SECONDS,
) -> dict[str, Any] | None:
  """Annotates an active worker status with `is_stale` and `stale_minutes`.

  Args:
    worker_status: Persisted worker status dictionary from GCS, or None.
    stale_after_sec: Age threshold in seconds after which a `queued` or
      `running` worker without updates is considered stale.

  Returns:
    Copy of `worker_status` with `is_stale` and `stale_minutes` fields, or None
    when `worker_status` is not a dictionary.
  """
  if not isinstance(worker_status, dict):
    return None
  enriched = dict(worker_status)
  if enriched.get("status") not in ("queued", "running"):
    enriched["is_stale"] = False
    enriched["stale_minutes"] = 0
    return enriched
  raw_ts = str(
      enriched.get("updated_at") or enriched.get("started_at") or ""
  ).strip()
  ts = parse_iso_utc(raw_ts)
  if ts is None:
    enriched["is_stale"] = False
    enriched["stale_minutes"] = 0
    return enriched
  age_sec = max(
      0,
      int((datetime.datetime.now(datetime.timezone.utc) - ts).total_seconds()),
  )
  enriched["is_stale"] = age_sec >= stale_after_sec
  enriched["stale_minutes"] = age_sec // 60
  return enriched


def _read_batch_workers(store: GcsRunStore) -> dict[str, Any]:
  """Reads and annotates persisted per-step batch worker status documents."""
  return {
      "upscale": _annotate_stale_worker(
          store.read_json("state/batch_status_upscale.json")
      ),
      "generate": _annotate_stale_worker(
          store.read_json("state/batch_status_generate.json")
      ),
  }


def _fetch_metadata_value(path: str) -> str:
  """Reads an optional GCE/Cloud Run metadata value with a tight timeout."""
  try:
    resp = requests.get(
        f"http://metadata.google.internal/computeMetadata/v1/{path}",
        headers={"Metadata-Flavor": "Google"},
        timeout=1.0,
    )
    if resp.status_code == 200:
      return resp.text.strip()
  except requests.RequestException:
    pass
  return ""


@dataclass
class AppConfig:
  """Runtime configuration loaded from environment variables."""

  project_id: str = ""
  project_number: str = ""
  region: str = "us-central1"
  staging_bucket: str = ""
  cloud_run_job_name: str = ""
  enable_cloud_run_jobs: bool = False
  service_account_email: str = ""
  storage_ttl_days: int = 14
  check_dns: bool = True

  @classmethod
  def from_env(cls) -> "AppConfig":
    """Loads AppConfig from environment variables with metadata fallback."""
    project_id = os.environ.get("GCP_PROJECT_ID", "").strip()
    project_number = os.environ.get("GCP_PROJECT_NUMBER", "").strip()
    sa_email = os.environ.get("SERVICE_ACCOUNT_EMAIL", "").strip()
    if os.environ.get("K_SERVICE"):
      project_id = project_id or _fetch_metadata_value("project/project-id")
      project_number = project_number or _fetch_metadata_value(
          "project/numeric-project-id"
      )
      sa_email = sa_email or _fetch_metadata_value(
          "instance/service-accounts/default/email"
      )
    return cls(
        project_id=project_id,
        project_number=project_number,
        region=os.environ.get("GCP_REGION", "us-central1").strip(),
        staging_bucket=os.environ.get("GCS_STAGING_BUCKET", "").strip(),
        cloud_run_job_name=os.environ.get("CLOUD_RUN_JOB_NAME", "").strip(),
        enable_cloud_run_jobs=os.environ.get(
            "ENABLE_CLOUD_RUN_JOBS", "true"
        ).lower()
        == "true",
        service_account_email=sa_email,
        storage_ttl_days=int(os.environ.get("STORAGE_TTL_DAYS", "14")),
        check_dns=os.environ.get("CHECK_DNS_SSRF", "true").lower() == "true",
    )


class PilotRequest(BaseModel):
  """Request body for running a Step 2A or Step 3A real-time visual pilot."""

  step: str = Field(..., pattern="^(upscale|generate)$")
  model: str | None = None
  fit_mode: str | None = Field(default=None, pattern="^(pad|crop)$")
  count: int = Field(default=10, ge=1, le=10)
  async_job: bool = False


class BatchSubmitRequest(BaseModel):
  """Request body for Step 2B or Step 3B Gemini Platform Batch / Lanczos run."""

  step: str = Field(..., pattern="^(upscale|generate)$")
  confirm: bool = False
  model: str | None = None
  fit_mode: str | None = Field(default=None, pattern="^(pad|crop)$")
  scope: str = Field(default="all", pattern="^(all|at_risk_500)$")
  max_items: int = Field(default=0, ge=0, le=500000)
  generate_lifestyle: bool = True
  generate_additional: bool = True
  retry_failed_only: bool = False
  force_resubmit: bool = False
  async_job: bool = True


class ExportRequest(BaseModel):
  """Request body for triggering Step 4 status unpack & ZIP/CSV export."""

  build_zips: bool = True
  async_job: bool = False


class RunConfigUpdateRequest(BaseModel):
  """Request body for updating Step 1 configuration bound to an existing run.

  Attributes:
    target_size: Target output canvas dimensions formatted as `"WxH"` (e.g.,
      `"1500x1500"`).
    fit_mode: Aspect-ratio handling strategy (`"pad"` or `"crop"`).
    upscale_model: Model identifier used for Step 2/3 image upscaling.
    generation_model: Model identifier used for Step 2/3 lifestyle generation.
    run_name: Optional updated display name for the run.
  """

  target_size: str = Field(..., min_length=3, max_length=32)
  fit_mode: str = Field(..., pattern="^(pad|crop)$")
  upscale_model: str = Field(..., min_length=1, max_length=128)
  generation_model: str = Field(..., min_length=1, max_length=128)
  run_name: str | None = None


class RunNameUpdateRequest(BaseModel):
  """Request body for renaming an existing run's mutable display name."""

  run_name: str = Field(default="", max_length=200)


class PromptCategoryInput(BaseModel):
  """Single prompt category profile submitted to POST /api/prompts."""

  key: str = Field(default="", max_length=64)
  label: str = Field(..., min_length=1, max_length=80)
  keywords: list[str] = Field(default_factory=list, max_length=100)
  lifestyle: str = Field(..., min_length=1, max_length=4000)
  additional: list[str] = Field(..., min_length=1, max_length=3)


class PromptConfigUpdateRequest(BaseModel):
  """Request body for saving global prompt templates and category routing."""

  upscale_prompt: str = Field(..., min_length=1, max_length=4000)
  categories: list[PromptCategoryInput] = Field(
      ..., min_length=1, max_length=30
  )
  active_run_id: str | None = Field(default=None, max_length=64)


class PromptConfigResetRequest(BaseModel):
  """Request body for resetting built-in prompt templates to defaults."""

  target: str = Field(default="all", min_length=1, max_length=64)
  active_run_id: str | None = Field(default=None, max_length=64)


@dataclass(frozen=True)
class _LoadedCatalogInput:
  """Validated catalog rows and source metadata loaded from CSV or Sheets."""

  rows: list[dict[str, str]]
  source_label: str
  source_meta: dict[str, Any]
  raw_upload_bytes: bytes | None = None
  raw_upload_ext: str = ""


def _canonical_sheet_url(sheet_id: str) -> str:
  """Returns a validated canonical Google Sheets URL for a spreadsheet ID."""
  clean_id = (sheet_id or "").strip()
  if not clean_id or not SHEET_ID_RE.fullmatch(clean_id):
    return ""
  return f"https://docs.google.com/spreadsheets/d/{clean_id}/edit"


class AppContext:
  """Dependency container supporting live GCP services and hermetic tests."""

  def __init__(
      self,
      config: AppConfig,
      store_factory: Callable[[str], GcsRunStore] | None = None,
      vertex_client_factory: Callable[[], Any] | None = None,
      sheets_reader: (
          Callable[..., tuple[list[dict[str, str]], dict[str, Any]]] | None
      ) = None,
      taxonomy_loader: Callable[[GcsRunStore], dict[str, str]] | None = None,
      dispatcher: JobDispatcher | None = None,
      rate_limiter: SlidingWindowRateLimiter | None = None,
  ):
    self.config = config
    self._store_factory = store_factory
    self._vertex_client_factory = vertex_client_factory
    self.sheets_reader = sheets_reader or read_google_sheet
    self._taxonomy_loader = taxonomy_loader
    self.dispatcher = dispatcher or JobDispatcher(
        project=config.project_id,
        region=config.region,
        cloud_run_job_name=config.cloud_run_job_name,
        enable_cloud_run_jobs=config.enable_cloud_run_jobs,
    )
    self.rate_limiter = rate_limiter or SlidingWindowRateLimiter(
        max_requests=180, window_seconds=60
    )

  def has_store_configured(self) -> bool:
    """Returns True when a GCS bucket or test store factory is configured."""
    return self._store_factory is not None or bool(self.config.staging_bucket)

  def get_store(self, run_id: str = "") -> GcsRunStore:
    """Returns a GcsRunStore for the root bucket or a specific run_id."""
    if self._store_factory is not None:
      return self._store_factory(run_id)
    if not self.config.staging_bucket:
      raise HTTPException(
          status_code=500,
          detail="GCS_STAGING_BUCKET is not configured on the server.",
      )
    return GcsRunStore.from_bucket_spec(
        self.config.staging_bucket,
        run_id=run_id,
        project=self.config.project_id or None,
    )

  def get_vertex_client(self) -> Any:
    """Returns a Gemini Platform client instance."""
    if self._vertex_client_factory is not None:
      return self._vertex_client_factory()
    if not self.config.project_id:
      raise HTTPException(
          status_code=500,
          detail="GCP_PROJECT_ID is not configured on the server.",
      )
    return create_vertex_client(self.config.project_id)

  def load_taxonomy(self, root_store: GcsRunStore) -> dict[str, str]:
    """Loads GPC taxonomy using root bucket cache."""
    if self._taxonomy_loader is not None:
      return self._taxonomy_loader(root_store)
    return load_public_gpc_taxonomy(
        cache_reader=lambda: root_store.read_json("cache/gpc_taxonomy.json"),
        cache_writer=lambda data: root_store.write_json(
            "cache/gpc_taxonomy.json", data
        ),
    )


def _utc_now_iso() -> str:
  return datetime.datetime.now(datetime.timezone.utc).isoformat()


def _record_run_in_index(
    root_store: GcsRunStore,
    entry: dict[str, Any],
    *,
    preserve_order: bool = False,
) -> None:
  """Prepends or updates a run entry in runs_index.json (keeps last 50)."""
  index = root_store.read_json("runs_index.json", default=[]) or []
  if preserve_order:
    updated: list[dict[str, Any]] = []
    replaced = False
    for existing in index:
      if existing.get("run_id") == entry["run_id"]:
        updated.append(entry)
        replaced = True
      else:
        updated.append(existing)
    if not replaced:
      updated.insert(0, entry)
    root_store.write_json("runs_index.json", updated[:50])
    return
  filtered = [r for r in index if r.get("run_id") != entry["run_id"]]
  filtered.insert(0, entry)
  root_store.write_json("runs_index.json", filtered[:50])


def _validate_run_config(
    target_size: str,
    fit_mode: str,
    upscale_model: str,
    generation_model: str,
) -> tuple[int, int]:
  """Validates Step 1 run config params and returns (target_w, target_h)."""
  try:
    target_w, target_h = parse_target_size(target_size)
  except ValueError as exc:
    raise HTTPException(status_code=400, detail=str(exc)) from exc
  if fit_mode not in VALID_FIT_MODES:
    raise HTTPException(
        status_code=400,
        detail=f"fit_mode must be one of {VALID_FIT_MODES}.",
    )
  if upscale_model not in VALID_UPSCALE_MODELS:
    raise HTTPException(
        status_code=400,
        detail=f"upscale_model must be one of {VALID_UPSCALE_MODELS}.",
    )
  if generation_model not in VALID_GENERATION_MODELS:
    raise HTTPException(
        status_code=400,
        detail=f"generation_model must be one of {VALID_GENERATION_MODELS}.",
    )
  return target_w, target_h


def _build_run_index_entry(run_meta: dict[str, Any]) -> dict[str, Any]:
  """Builds a summary dictionary for runs_index.json from persisted run_meta."""
  val = run_meta.get("validation") or {}
  source_meta = run_meta.get("source_meta") or {}
  raw_valid_rows = val.get("valid_rows")
  if raw_valid_rows is None:
    raw_valid_rows = (run_meta.get("gaps") or {}).get("total_skus") or 0
  return {
      "run_id": run_meta["run_id"],
      "run_name": str(run_meta.get("run_name") or ""),
      "created_at": (
          run_meta.get("created_at") or run_meta.get("updated_at", "")
      ),
      "source_label": run_meta.get("source_label") or "",
      "source_type": source_meta.get("type", ""),
      "valid_rows": int(raw_valid_rows),
      "target_size": f"{run_meta['target_w']}x{run_meta['target_h']}",
      "fit_mode": run_meta["fit_mode"],
      "upscale_model": run_meta["upscale_model"],
      "generation_model": run_meta["generation_model"],
  }


def _recompute_probed_gaps(
    store: GcsRunStore,
    meta: dict[str, Any],
    prompt_config: dict[str, Any] | None = None,
) -> None:
  """Recomputes gap counts and cost estimates using cached source dimensions."""
  if not meta.get("probed"):
    return
  raw_cat = store.read_json("state/catalog.json", default=[]) or []
  if not raw_cat:
    return
  items = [CatalogItem.from_dict(c) for c in raw_cat]
  cached_dims = (
      store.read_json("cache/url_dimensions_cache.json", default={}) or {}
  )
  dims_map: dict[str, list[int] | None] = dict(cached_dims)
  for item in items:
    if item.image_link and item.image_link not in dims_map and item.src_dims:
      dims_map[item.image_link] = list(item.src_dims)
  active_prompts = (
      prompt_config if prompt_config is not None else load_prompt_config(store)
  )
  meta["gaps"] = compute_catalog_gaps(
      items,
      dims_map,
      target_w=int(meta["target_w"]),
      target_h=int(meta["target_h"]),
      run_upscale=bool(meta.get("run_upscale", True)),
      run_generate=bool(meta.get("run_generate", True)),
      upscale_model=str(meta["upscale_model"]),
      generation_model=str(meta["generation_model"]),
      prompt_config=active_prompts,
  )
  store.write_json("state/catalog.json", [it.to_dict() for it in items])


def create_app(
    config: AppConfig | None = None,
    ctx: AppContext | None = None,
) -> FastAPI:
  """Creates and configures the FastAPI application."""
  app_ctx = ctx or AppContext(config or AppConfig.from_env())
  app = FastAPI(
      title="Photosynthesis — GMC Partner Image Optimiser",
      version=__version__,
      docs_url=None,
      redoc_url=None,
  )
  app.state.ctx = app_ctx
  app.add_middleware(SecurityHeadersMiddleware)
  app.add_middleware(RateLimitMiddleware, limiter=app_ctx.rate_limiter)

  @app.get("/api/health")
  def health() -> dict[str, str]:
    return {"status": "ok", "version": __version__}

  @app.get("/favicon.ico", include_in_schema=False)
  def favicon() -> Response:
    return Response(status_code=204)

  @app.get("/api/config")
  def get_config() -> dict[str, Any]:
    cfg = app_ctx.config
    iam_status: dict[str, Any] = {"checked": False, "ok": True}
    if cfg.staging_bucket:
      try:
        root_store = app_ctx.get_store("")
        iam_status = root_store.check_vertex_service_agent_iam(
            project_number=cfg.project_number or None
        )
      except Exception as exc:
        iam_status = {"checked": False, "ok": False, "message": str(exc)[:180]}
    return {
        "version": __version__,
        "project_id": cfg.project_id,
        "project_number": cfg.project_number,
        "region": cfg.region,
        "staging_bucket": cfg.staging_bucket,
        "service_account_email": cfg.service_account_email,
        "storage_ttl_days": cfg.storage_ttl_days,
        "cloud_run_jobs_enabled": app_ctx.dispatcher.enable_cloud_run_jobs,
        "valid_upscale_models": list(VALID_UPSCALE_MODELS),
        "valid_generation_models": list(VALID_GENERATION_MODELS),
        "valid_fit_modes": list(VALID_FIT_MODES),
        "default_fit_mode": "pad",
        "default_upscale_model": MODEL_FLASH_LITE,
        "default_generation_model": MODEL_FLASH_LITE,
        "vertex_service_agent_iam": iam_status,
    }

  def _load_active_prompts() -> dict[str, Any]:
    if app_ctx.has_store_configured():
      return load_prompt_config(app_ctx.get_store(""))
    return get_default_prompt_config()

  def _reroute_and_refresh_active_run(
      active_run_id: str | None,
      prompt_config: dict[str, Any],
  ) -> tuple[dict[str, Any] | None, str | None]:
    if not active_run_id or not active_run_id.strip():
      return None, None
    clean_id = validate_run_id(active_run_id)
    run_store = app_ctx.get_store(clean_id)
    meta = run_store.read_json("state/run_meta.json")
    if not meta:
      return None, None
    worker_status = _annotate_stale_worker(
        run_store.read_json("state/worker_status.json")
    )
    if (
        worker_status is not None
        and worker_status.get("step") == "probe"
        and worker_status.get("status") in ("queued", "running")
        and not worker_status.get("is_stale")
    ):
      return None, "probing"

    raw_cat = run_store.read_json("state/catalog.json", default=[]) or []
    if raw_cat:
      root_store = app_ctx.get_store("")
      gpc_map = app_ctx.load_taxonomy(root_store)
      items = [CatalogItem.from_dict(c) for c in raw_cat]
      reroute_catalog_items(items, gpc_map, prompt_config)
      run_store.write_json("state/catalog.json", [it.to_dict() for it in items])
      if meta.get("probed"):
        _recompute_probed_gaps(run_store, meta, prompt_config=prompt_config)
        meta["updated_at"] = _utc_now_iso()
        run_store.write_json("state/run_meta.json", meta)
    return meta, None

  @app.get("/api/schema")
  def get_schema() -> dict[str, Any]:
    active_prompts = _load_active_prompts()
    return {
        "columns": SCHEMA_SPEC,
        "max_csv_upload_mb": MAX_CSV_UPLOAD_BYTES // (1024 * 1024),
        "prompt_profiles": [
            {"key": str(c["key"]), "label": str(c["label"])}
            for c in active_prompts.get("categories") or []
        ],
    }

  @app.get("/api/prompts")
  def get_prompts() -> dict[str, Any]:
    return {
        "prompts": _load_active_prompts(),
        "defaults": get_default_prompt_config(),
    }

  @app.post("/api/prompts")
  def update_prompts(body: PromptConfigUpdateRequest) -> dict[str, Any]:
    root_store = app_ctx.get_store("")
    raw_payload = {
        "upscale_prompt": body.upscale_prompt,
        "categories": [c.model_dump() for c in body.categories],
    }
    try:
      saved = save_prompt_config(root_store, raw_payload)
    except ValueError as exc:
      raise HTTPException(status_code=400, detail=str(exc)) from exc
    refreshed_run, skipped_reason = _reroute_and_refresh_active_run(
        body.active_run_id, saved
    )
    return {
        "prompts": saved,
        "defaults": get_default_prompt_config(),
        "run": refreshed_run,
        "run_refresh_skipped": skipped_reason,
    }

  @app.post("/api/prompts/reset")
  def reset_prompts(body: PromptConfigResetRequest) -> dict[str, Any]:
    root_store = app_ctx.get_store("")
    try:
      saved = reset_prompt_config(root_store, target=body.target)
    except ValueError as exc:
      raise HTTPException(status_code=400, detail=str(exc)) from exc
    refreshed_run, skipped_reason = _reroute_and_refresh_active_run(
        body.active_run_id, saved
    )
    return {
        "prompts": saved,
        "defaults": get_default_prompt_config(),
        "run": refreshed_run,
        "run_refresh_skipped": skipped_reason,
    }

  @app.get("/api/sample-csv")
  def download_sample_csv() -> Response:
    csv_text = build_sample_csv()
    return Response(
        content=csv_text.encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": (
                'attachment; filename="photosynthesis_sample_input.csv"'
            ),
        },
    )

  @app.get("/api/runs")
  def list_runs() -> dict[str, Any]:
    root_store = app_ctx.get_store("")
    runs = root_store.read_json("runs_index.json", default=[]) or []
    return {"runs": runs}

  def _load_input_rows(
      file: UploadFile | None,
      sheet_url: str,
      sheet_tab: str,
  ) -> _LoadedCatalogInput:
    if file is not None and file.filename:
      chunks: list[bytes] = []
      total_read = 0
      while True:
        chunk = file.file.read(65536)
        if not chunk:
          break
        total_read += len(chunk)
        if total_read > MAX_CSV_UPLOAD_BYTES:
          raise HTTPException(
              status_code=413,
              detail=(
                  "Uploaded file exceeds maximum allowed size"
                  f" ({MAX_CSV_UPLOAD_BYTES // (1024 * 1024)} MB)."
              ),
          )
        chunks.append(chunk)
      content = b"".join(chunks)
      validate_csv_upload(file.filename, content)
      try:
        rows = parse_csv_bytes(content, filename=file.filename)
      except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
      safe_filename = os.path.basename(file.filename.replace("\\", "/")).strip()
      _, ext = os.path.splitext(safe_filename.lower())
      return _LoadedCatalogInput(
          rows=rows,
          source_label=f"CSV Upload: {safe_filename}",
          source_meta={
              "type": "csv",
              "filename": safe_filename,
              "size_bytes": len(content),
              "row_count": len(rows),
          },
          raw_upload_bytes=content,
          raw_upload_ext=ext,
      )

    if sheet_url.strip():
      raw_sheet_url = sheet_url.strip()
      requested_tab = sheet_tab.strip()
      try:
        rows, sheet_meta = app_ctx.sheets_reader(
            raw_sheet_url,
            tab_name=requested_tab,
            service_account_email=app_ctx.config.service_account_email,
        )
      except SheetsAccessError as exc:
        raise HTTPException(
            status_code=400,
            detail=exc.to_dict(),
        ) from exc
      sheet_id = str(sheet_meta.get("sheet_id") or "").strip()
      canonical_url = _canonical_sheet_url(sheet_id)
      resolved_tab = str(sheet_meta.get("tab_name") or requested_tab).strip()
      label = (
          f"Google Sheet: {sheet_meta.get('spreadsheet_title', '')} ->"
          f" {resolved_tab}"
      )
      meta_out: dict[str, Any] = {
          "type": "google_sheet",
          **sheet_meta,
          "tab_name": resolved_tab,
          "requested_tab": requested_tab,
          "row_count": len(rows),
      }
      if canonical_url:
        meta_out["sheet_url"] = canonical_url
      return _LoadedCatalogInput(
          rows=rows,
          source_label=label,
          source_meta=meta_out,
      )

    raise HTTPException(
        status_code=400,
        detail="Provide either a CSV/TSV upload or a Google Sheet URL/ID.",
    )

  @app.post("/api/validate")
  def validate_input(
      file: UploadFile | None = File(default=None),
      sheet_url: str = Form(default=""),
      sheet_tab: str = Form(default=""),
  ) -> dict[str, Any]:
    loaded = _load_input_rows(file, sheet_url, sheet_tab)
    root_store = app_ctx.get_store("")
    gpc_map = app_ctx.load_taxonomy(root_store)
    prompt_config = load_prompt_config(root_store)
    report = validate_and_normalize_rows(
        loaded.rows, gpc_map=gpc_map, prompt_config=prompt_config
    )
    return {
        "source_label": loaded.source_label,
        "source_meta": loaded.source_meta,
        "validation": report.to_summary_dict(),
    }

  @app.post("/api/runs")
  def create_run(
      file: UploadFile | None = File(default=None),
      sheet_url: str = Form(default=""),
      sheet_tab: str = Form(default=""),
      run_name: str = Form(default=""),
      target_size: str = Form(default="1500x1500"),
      fit_mode: str = Form(default="pad"),
      upscale_model: str = Form(default=MODEL_FLASH_LITE),
      generation_model: str = Form(default=MODEL_FLASH_LITE),
      run_upscale: bool = Form(default=True),
      run_generate: bool = Form(default=True),
      auto_probe: bool = Form(default=True),
  ) -> JSONResponse:
    clean_run_name = validate_run_name(run_name)
    target_w, target_h = _validate_run_config(
        target_size, fit_mode, upscale_model, generation_model
    )

    loaded = _load_input_rows(file, sheet_url, sheet_tab)
    root_store = app_ctx.get_store("")
    gpc_map = app_ctx.load_taxonomy(root_store)
    prompt_config = load_prompt_config(root_store)
    report = validate_and_normalize_rows(
        loaded.rows, gpc_map=gpc_map, prompt_config=prompt_config
    )
    val_summary = report.to_summary_dict()
    if not report.valid:
      return JSONResponse(
          status_code=422,
          content={
              "detail": (
                  "Input validation failed. Fix the blocking errors below and"
                  " retry."
              ),
              "source_label": loaded.source_label,
              "validation": val_summary,
          },
      )

    run_id = (
        f"run-{datetime.datetime.now(datetime.timezone.utc):%Y%m%d-%H%M%S}-"
        f"{uuid.uuid4().hex[:6]}"
    )
    run_store = app_ctx.get_store(run_id)
    source_meta = dict(loaded.source_meta)
    if loaded.raw_upload_bytes is not None:
      ext = (
          loaded.raw_upload_ext
          if loaded.raw_upload_ext in (".csv", ".tsv")
          else ".csv"
      )
      digest = hashlib.sha256(loaded.raw_upload_bytes).hexdigest()[:12]
      input_rel_path = f"inputs/catalog_{digest}{ext}"
      content_type = (
          "text/tab-separated-values; charset=utf-8"
          if ext == ".tsv"
          else "text/csv; charset=utf-8"
      )
      run_store.save_bytes(
          input_rel_path,
          loaded.raw_upload_bytes,
          content_type=content_type,
      )
      source_meta["input_artifact_path"] = input_rel_path

    run_store.write_json(
        "state/catalog.json", [it.to_dict() for it in report.items]
    )
    created_at = _utc_now_iso()
    run_meta = {
        "run_id": run_id,
        "run_name": clean_run_name,
        "created_at": created_at,
        "updated_at": created_at,
        "source_label": loaded.source_label,
        "source_meta": source_meta,
        "target_w": target_w,
        "target_h": target_h,
        "fit_mode": fit_mode,
        "upscale_model": upscale_model,
        "generation_model": generation_model,
        "run_upscale": run_upscale,
        "run_generate": run_generate,
        "probed": False,
        "validation": val_summary,
        "gaps": None,
    }
    run_store.write_json("state/run_meta.json", run_meta)
    _record_run_in_index(root_store, _build_run_index_entry(run_meta))

    probe_dispatch: dict[str, Any] | None = None
    if auto_probe:
      sync_probe = len(report.items) <= SYNC_PROBE_ROW_THRESHOLD
      probe_dispatch = app_ctx.dispatcher.dispatch(
          action="probe",
          run_id=run_id,
          store=run_store,
          sync=sync_probe,
          check_dns=app_ctx.config.check_dns,
      )
      if sync_probe:
        run_meta = run_store.read_json("state/run_meta.json", default=run_meta)

    return JSONResponse(
        status_code=201,
        content={
            "run": run_meta,
            "probe_dispatch": probe_dispatch,
        },
    )

  def _read_persisted_batch_jobs(
      store: GcsRunStore,
      step_tag: str,
      legacy_fallback_rel: str,
      preloaded_state: Any = _UNSET,
  ) -> dict[str, Any] | None:
    if preloaded_state is _UNSET:
      primary = store.read_json(f"state/{step_tag}_batch_state.json")
    else:
      primary = preloaded_state
    raw = primary or store.read_json(legacy_fallback_rel)
    return summarize_persisted_batch_state(
        raw, project_id=app_ctx.config.project_id
    )

  @app.get("/api/runs/{run_id}")
  def get_run(
      run_id: str,
      offset: int = Query(default=0, ge=0),
      limit: int = Query(default=50, ge=1, le=200),
  ) -> dict[str, Any]:
    clean_id = validate_run_id(run_id)
    store = app_ctx.get_store(clean_id)
    meta = store.read_json("state/run_meta.json")
    if not meta:
      raise HTTPException(
          status_code=404, detail=f"Run '{clean_id}' not found."
      )
    catalog = store.read_json("state/catalog.json", default=[]) or []
    upscale_state = store.read_json("state/step4_upscale_batch_state.json")
    generate_state = store.read_json("state/step5_generate_batch_state.json")
    return {
        "run": meta,
        "pilot_upscale": store.read_json("state/pilot_upscale.json"),
        "pilot_generate": store.read_json("state/pilot_generate.json"),
        "upscale_batch_state": upscale_state,
        "generate_batch_state": generate_state,
        "upscale_batch_jobs": _read_persisted_batch_jobs(
            store,
            "step4_upscale",
            "state/upscale_batch_jobs.json",
            preloaded_state=upscale_state,
        ),
        "generate_batch_jobs": _read_persisted_batch_jobs(
            store,
            "step5_generate",
            "state/generate_batch_jobs.json",
            preloaded_state=generate_state,
        ),
        "worker_status": _annotate_stale_worker(
            store.read_json("state/worker_status.json")
        ),
        "batch_workers": _read_batch_workers(store),
        "export_summary": store.read_json("state/export_summary.json"),
        "catalog_total": len(catalog),
        "catalog_preview": catalog[offset : offset + limit],
    }

  @app.post("/api/runs/{run_id}/config")
  def update_run_config(
      run_id: str,
      body: RunConfigUpdateRequest,
  ) -> dict[str, Any]:
    clean_id = validate_run_id(run_id)
    target_w, target_h = _validate_run_config(
        body.target_size,
        body.fit_mode,
        body.upscale_model,
        body.generation_model,
    )

    store = app_ctx.get_store(clean_id)
    meta = store.read_json("state/run_meta.json")
    if not meta:
      raise HTTPException(
          status_code=404, detail=f"Run '{clean_id}' not found."
      )

    worker_status = _annotate_stale_worker(
        store.read_json("state/worker_status.json")
    )
    if (
        worker_status is not None
        and worker_status.get("step") == "probe"
        and worker_status.get("status") in ("queued", "running")
        and not worker_status.get("is_stale")
    ):
      raise HTTPException(
          status_code=409,
          detail=(
              "Cannot update run configuration while catalog probing is in"
              " progress. Wait for probing to finish and retry."
          ),
      )

    meta["target_w"] = target_w
    meta["target_h"] = target_h
    meta["fit_mode"] = body.fit_mode
    meta["upscale_model"] = body.upscale_model
    meta["generation_model"] = body.generation_model
    if body.run_name is not None:
      meta["run_name"] = validate_run_name(body.run_name)
    meta["updated_at"] = _utc_now_iso()

    _recompute_probed_gaps(store, meta, prompt_config=_load_active_prompts())
    store.write_json("state/run_meta.json", meta)
    _record_run_in_index(
        app_ctx.get_store(""),
        _build_run_index_entry(meta),
        preserve_order=True,
    )
    return {"run": meta}

  @app.post("/api/runs/{run_id}/name")
  def update_run_name(
      run_id: str,
      body: RunNameUpdateRequest,
  ) -> dict[str, Any]:
    clean_id = validate_run_id(run_id)
    clean_name = validate_run_name(body.run_name)
    store = app_ctx.get_store(clean_id)
    meta = store.read_json("state/run_meta.json")
    if not meta:
      raise HTTPException(
          status_code=404, detail=f"Run '{clean_id}' not found."
      )
    meta["run_name"] = clean_name
    meta["updated_at"] = _utc_now_iso()
    store.write_json("state/run_meta.json", meta)
    _record_run_in_index(
        app_ctx.get_store(""),
        _build_run_index_entry(meta),
        preserve_order=True,
    )
    return {"run": meta}

  @app.post("/api/runs/{run_id}/probe")
  def probe_run(run_id: str, async_job: bool = False) -> dict[str, Any]:
    clean_id = validate_run_id(run_id)
    store = app_ctx.get_store(clean_id)
    if not store.exists("state/run_meta.json"):
      raise HTTPException(
          status_code=404, detail=f"Run '{clean_id}' not found."
      )
    return app_ctx.dispatcher.dispatch(
        action="probe",
        run_id=clean_id,
        store=store,
        sync=not async_job,
        check_dns=app_ctx.config.check_dns,
    )

  @app.post("/api/runs/{run_id}/preflight")
  def preflight_run(run_id: str) -> dict[str, Any]:
    clean_id = validate_run_id(run_id)
    store = app_ctx.get_store(clean_id)
    meta = store.read_json("state/run_meta.json")
    if not meta:
      raise HTTPException(
          status_code=404, detail=f"Run '{clean_id}' not found."
      )
    models_to_check: list[str] = []
    if meta.get("run_upscale", True):
      models_to_check.append(str(meta.get("upscale_model", MODEL_FLASH_LITE)))
    if meta.get("run_generate", True):
      models_to_check.append(
          str(meta.get("generation_model", MODEL_FLASH_LITE))
      )
    needs_vertex = any(m != MODEL_LANCZOS for m in models_to_check)
    vertex_client = app_ctx.get_vertex_client() if needs_vertex else None
    model_checks = preflight_check_models(vertex_client, models_to_check)
    iam_check = store.check_vertex_service_agent_iam(
        project_number=app_ctx.config.project_number or None
    )
    all_ok = all(v["ok"] for v in model_checks.values()) and bool(
        iam_check.get("ok", True)
    )
    return {
        "ok": all_ok,
        "models": model_checks,
        "vertex_service_agent_iam": iam_check,
    }

  @app.post("/api/runs/{run_id}/pilot")
  def run_pilot(run_id: str, body: PilotRequest) -> dict[str, Any]:
    clean_id = validate_run_id(run_id)
    store = app_ctx.get_store(clean_id)
    meta = store.read_json("state/run_meta.json")
    if not meta:
      raise HTTPException(
          status_code=404, detail=f"Run '{clean_id}' not found."
      )
    if body.model:
      allowed = (
          VALID_UPSCALE_MODELS
          if body.step == "upscale"
          else VALID_GENERATION_MODELS
      )
      if body.model not in allowed:
        raise HTTPException(
            status_code=400, detail=f"Model must be one of {allowed}."
        )
    action = "pilot_upscale" if body.step == "upscale" else "pilot_generate"
    model_name = body.model or (
        meta.get("upscale_model", MODEL_FLASH_LITE)
        if body.step == "upscale"
        else meta.get("generation_model", MODEL_FLASH_LITE)
    )
    vertex_client = (
        None if model_name == MODEL_LANCZOS else app_ctx.get_vertex_client()
    )
    return app_ctx.dispatcher.dispatch(
        action=action,
        run_id=clean_id,
        store=store,
        payload={
            "model": model_name,
            "fit_mode": body.fit_mode or meta.get("fit_mode", "pad"),
            "count": body.count,
        },
        sync=not body.async_job,
        vertex_client=vertex_client,
        check_dns=app_ctx.config.check_dns,
    )

  @app.post("/api/runs/{run_id}/batch")
  def submit_batch(run_id: str, body: BatchSubmitRequest) -> dict[str, Any]:
    clean_id = validate_run_id(run_id)
    if not body.confirm:
      raise HTTPException(
          status_code=400,
          detail=(
              "Explicit confirmation (confirm=true) is required before"
              " submitting a batch job."
          ),
      )
    store = app_ctx.get_store(clean_id)
    meta = store.read_json("state/run_meta.json")
    if not meta:
      raise HTTPException(
          status_code=404, detail=f"Run '{clean_id}' not found."
      )
    if body.model:
      allowed = (
          VALID_UPSCALE_MODELS
          if body.step == "upscale"
          else VALID_GENERATION_MODELS
      )
      if body.model not in allowed:
        raise HTTPException(
            status_code=400, detail=f"Model must be one of {allowed}."
        )
    action = "submit_upscale" if body.step == "upscale" else "submit_generate"
    model_name = body.model or (
        meta.get("upscale_model", MODEL_FLASH_LITE)
        if body.step == "upscale"
        else meta.get("generation_model", MODEL_FLASH_LITE)
    )
    vertex_client = (
        None if model_name == MODEL_LANCZOS else app_ctx.get_vertex_client()
    )
    return app_ctx.dispatcher.dispatch(
        action=action,
        run_id=clean_id,
        store=store,
        payload={
            "model": model_name,
            "fit_mode": body.fit_mode or meta.get("fit_mode", "pad"),
            "scope": body.scope,
            "max_items": body.max_items,
            "generate_lifestyle": body.generate_lifestyle,
            "generate_additional": body.generate_additional,
            "retry_failed_only": body.retry_failed_only,
            "force_resubmit": body.force_resubmit,
        },
        sync=not body.async_job,
        vertex_client=vertex_client,
        check_dns=app_ctx.config.check_dns,
    )

  @app.get("/api/runs/{run_id}/progress")
  def get_run_progress(
      run_id: str,
      include_pilot: int = Query(default=0, ge=0, le=1),
  ) -> JSONResponse:
    clean_id = validate_run_id(run_id)
    store = app_ctx.get_store(clean_id)
    meta = store.read_json("state/run_meta.json")
    if not meta:
      raise HTTPException(
          status_code=404, detail=f"Run '{clean_id}' not found."
      )
    payload: dict[str, Any] = {
        "run_id": clean_id,
        "probed": bool(meta.get("probed", False)),
        "worker_status": _annotate_stale_worker(
            store.read_json("state/worker_status.json")
        ),
        "batch_workers": _read_batch_workers(store),
        "upscale_batch_jobs": _read_persisted_batch_jobs(
            store, "step4_upscale", "state/upscale_batch_jobs.json"
        ),
        "generate_batch_jobs": _read_persisted_batch_jobs(
            store, "step5_generate", "state/generate_batch_jobs.json"
        ),
    }
    if include_pilot:
      payload["pilot_upscale"] = store.read_json("state/pilot_upscale.json")
      payload["pilot_generate"] = store.read_json("state/pilot_generate.json")
    return JSONResponse(
        content=payload,
        headers={"Cache-Control": "no-store"},
    )

  @app.get("/api/runs/{run_id}/status")
  def get_run_status(run_id: str) -> JSONResponse:
    clean_id = validate_run_id(run_id)
    store = app_ctx.get_store(clean_id)
    if not store.exists("state/run_meta.json"):
      raise HTTPException(
          status_code=404, detail=f"Run '{clean_id}' not found."
      )
    raw_cat = store.read_json("state/catalog.json", default=[]) or []
    items = [CatalogItem.from_dict(c) for c in raw_cat]
    has_vertex_jobs = store.exists(
        "state/step4_upscale_batch_state.json"
    ) or store.exists("state/step5_generate_batch_state.json")
    vertex_client = app_ctx.get_vertex_client() if has_vertex_jobs else None
    summary = collect_status_and_export(
        store,
        vertex_client,
        items,
        build_zips=False,
        unpack_outputs=False,
        project_id=app_ctx.config.project_id,
    )
    return JSONResponse(
        content={
            "summary": summary,
            "worker_status": _annotate_stale_worker(
                store.read_json("state/worker_status.json")
            ),
            "batch_workers": _read_batch_workers(store),
        },
        headers={"Cache-Control": "no-store"},
    )

  @app.post("/api/runs/{run_id}/export")
  def trigger_export(
      run_id: str, body: ExportRequest | None = None
  ) -> dict[str, Any]:
    clean_id = validate_run_id(run_id)
    req = body or ExportRequest()
    store = app_ctx.get_store(clean_id)
    if not store.exists("state/run_meta.json"):
      raise HTTPException(
          status_code=404, detail=f"Run '{clean_id}' not found."
      )
    has_vertex_jobs = store.exists(
        "state/step4_upscale_batch_state.json"
    ) or store.exists("state/step5_generate_batch_state.json")
    vertex_client = app_ctx.get_vertex_client() if has_vertex_jobs else None
    return app_ctx.dispatcher.dispatch(
        action="export",
        run_id=clean_id,
        store=store,
        payload={"build_zips": req.build_zips},
        sync=not req.async_job,
        vertex_client=vertex_client,
        check_dns=app_ctx.config.check_dns,
    )

  @app.get("/api/runs/{run_id}/errors-csv")
  def download_validation_errors_csv(run_id: str) -> Response:
    clean_id = validate_run_id(run_id)
    store = app_ctx.get_store(clean_id)
    meta = store.read_json("state/run_meta.json")
    if not meta:
      raise HTTPException(
          status_code=404, detail=f"Run '{clean_id}' not found."
      )
    val = meta.get("validation") or {}
    issues = list(val.get("errors") or []) + list(val.get("warnings") or [])
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        "severity",
        "code",
        "row_number",
        "column",
        "sku_id",
        "message",
        "suggestion",
    ])
    for issue in issues:
      writer.writerow([
          sanitize_csv_cell(issue.get("severity", "")),
          sanitize_csv_cell(issue.get("code", "")),
          issue.get("row_number") or "",
          sanitize_csv_cell(issue.get("column") or ""),
          sanitize_csv_cell(issue.get("sku_id") or ""),
          sanitize_csv_cell(issue.get("message", "")),
          sanitize_csv_cell(issue.get("suggestion") or ""),
      ])
    return Response(
        content=buf.getvalue().encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": (
                f'attachment; filename="{clean_id}_validation_diagnostics.csv"'
            )
        },
    )

  @app.get("/api/runs/{run_id}/artifact/{rel_path:path}")
  def get_artifact(run_id: str, rel_path: str) -> Response:
    clean_id = validate_run_id(run_id)
    clean_rel = validate_artifact_download_path(rel_path)
    store = app_ctx.get_store(clean_id)
    if not store.exists(clean_rel):
      raise HTTPException(status_code=404, detail="Artifact not found.")
    filename = os.path.basename(clean_rel)
    lower_name = filename.lower()
    if lower_name.endswith(".csv"):
      mime_type = "text/csv; charset=utf-8"
    elif lower_name.endswith(".tsv"):
      mime_type = "text/tab-separated-values; charset=utf-8"
    else:
      guessed, _ = mimetypes.guess_type(filename)
      mime_type = guessed or "application/octet-stream"
    is_download = lower_name.endswith((".zip", ".csv", ".tsv"))
    disposition = (
        f'attachment; filename="{filename}"'
        if is_download
        else f'inline; filename="{filename}"'
    )
    blob = store.bucket.blob(store.blob_path(clean_rel))
    if hasattr(blob, "open"):

      def _iter_blob():
        with blob.open("rb") as fh:
          while True:
            chunk = fh.read(256 * 1024)
            if not chunk:
              break
            yield chunk

      return StreamingResponse(
          _iter_blob(),
          media_type=mime_type,
          headers={"Content-Disposition": disposition},
      )
    data = store.read_bytes(clean_rel)
    return Response(
        content=data,
        media_type=mime_type,
        headers={"Content-Disposition": disposition},
    )

  if FRONTEND_DIR.is_dir():
    app.mount(
        "/static",
        StaticFiles(directory=str(FRONTEND_DIR)),
        name="static",
    )

    @app.get("/")
    def serve_index() -> FileResponse:
      return FileResponse(str(FRONTEND_DIR / "index.html"))

  return app


app = create_app()
