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
"""Domain models, pricing constants, and shared helpers for Photosynthesis."""

from dataclasses import dataclass
from dataclasses import field
import datetime
import hashlib
import re
from typing import Any
import urllib.parse

# Supported execution models and standard Gemini Platform list rates
# (USD / 1M tok).
MODEL_LANCZOS = "lanczos"
MODEL_FLASH_LITE = "gemini-3.1-flash-lite-image"
MODEL_FLASH_IMAGE = "gemini-3.1-flash-image"

VALID_UPSCALE_MODELS = (MODEL_LANCZOS, MODEL_FLASH_LITE, MODEL_FLASH_IMAGE)
VALID_GENERATION_MODELS = (MODEL_FLASH_LITE, MODEL_FLASH_IMAGE)
VALID_FIT_MODES = ("pad", "crop")

PRICING_ONLINE_USD_PER_1M: dict[str, dict[str, float]] = {
    MODEL_LANCZOS: {"in": 0.0, "txt": 0.0, "img": 0.0},
    MODEL_FLASH_LITE: {"in": 0.25, "txt": 1.50, "img": 30.0},
    MODEL_FLASH_IMAGE: {"in": 0.50, "txt": 3.00, "img": 60.0},
}

PRICING_BATCH_USD_PER_1M: dict[str, dict[str, float]] = {
    MODEL_LANCZOS: {"in": 0.0, "txt": 0.0, "img": 0.0},
    MODEL_FLASH_LITE: {"in": 0.125, "txt": 0.75, "img": 15.0},
    MODEL_FLASH_IMAGE: {"in": 0.25, "txt": 1.50, "img": 30.0},
}

DEFAULT_MODEL_API_SEC: dict[str, float] = {
    MODEL_LANCZOS: 0.35,
    MODEL_FLASH_LITE: 3.8,
    MODEL_FLASH_IMAGE: 6.2,
}

ASPECT_RATIOS: dict[str, float] = {
    "1:1": 1.0,
    "2:3": 2.0 / 3.0,
    "3:2": 1.5,
    "3:4": 0.75,
    "4:3": 4.0 / 3.0,
    "9:16": 9.0 / 16.0,
    "16:9": 16.0 / 9.0,
    "21:9": 21.0 / 9.0,
}

MAX_REQUESTS_PER_BATCH_SHARD = 150_000
DEFAULT_IMAGES_PER_ZIP = 2_500


@dataclass(frozen=True)
class ValidationIssue:
  """Single schema or row-level validation diagnostic."""

  severity: str  # "error" or "warning"
  code: str
  message: str
  row_number: int | None = None
  column: str | None = None
  sku_id: str | None = None
  suggestion: str | None = None

  def to_dict(self) -> dict[str, Any]:
    """Serializes the issue to a JSON-compatible dictionary."""
    return {
        "severity": self.severity,
        "code": self.code,
        "message": self.message,
        "row_number": self.row_number,
        "column": self.column,
        "sku_id": self.sku_id,
        "suggestion": self.suggestion,
    }


@dataclass
class CatalogItem:
  """Normalized product catalog entry after schema validation."""

  id: str
  title: str
  image_link: str
  gpc_raw: str = ""
  gpc_resolved: str = "general merchandise"
  prompt_profile: str = "general_retail"
  additional_image_urls: list[str] = field(default_factory=list)
  lifestyle_image_link: str = ""
  exclude_main: bool = False
  exclude_additional: bool = False
  exclude_lifestyle: bool = False
  src_dims: list[int] | None = None
  missing_add_count: int = 0
  needs_upscale: bool = False
  at_risk_500: bool = False
  needs_lifestyle: bool = False

  def to_dict(self) -> dict[str, Any]:
    """Serializes the catalog item to a JSON-compatible dictionary."""
    return {
        "id": self.id,
        "title": self.title,
        "image_link": self.image_link,
        "gpc_raw": self.gpc_raw,
        "gpc_resolved": self.gpc_resolved,
        "prompt_profile": self.prompt_profile,
        "additional_image_urls": list(self.additional_image_urls),
        "lifestyle_image_link": self.lifestyle_image_link,
        "exclude_main": self.exclude_main,
        "exclude_additional": self.exclude_additional,
        "exclude_lifestyle": self.exclude_lifestyle,
        "src_dims": list(self.src_dims) if self.src_dims else None,
        "missing_add_count": self.missing_add_count,
        "needs_upscale": self.needs_upscale,
        "at_risk_500": self.at_risk_500,
        "needs_lifestyle": self.needs_lifestyle,
    }

  @classmethod
  def from_dict(cls, data: dict[str, Any]) -> "CatalogItem":
    """Reconstructs a CatalogItem from a serialized dictionary."""
    return cls(
        id=str(data.get("id", "")),
        title=str(data.get("title", "")),
        image_link=str(data.get("image_link", "")),
        gpc_raw=str(data.get("gpc_raw", "")),
        gpc_resolved=str(data.get("gpc_resolved", "general merchandise")),
        prompt_profile=str(data.get("prompt_profile", "general_retail")),
        additional_image_urls=list(data.get("additional_image_urls") or []),
        lifestyle_image_link=str(data.get("lifestyle_image_link", "")),
        exclude_main=bool(data.get("exclude_main", False)),
        exclude_additional=bool(data.get("exclude_additional", False)),
        exclude_lifestyle=bool(data.get("exclude_lifestyle", False)),
        src_dims=list(data["src_dims"]) if data.get("src_dims") else None,
        missing_add_count=int(data.get("missing_add_count", 0)),
        needs_upscale=bool(data.get("needs_upscale", False)),
        at_risk_500=bool(data.get("at_risk_500", False)),
        needs_lifestyle=bool(data.get("needs_lifestyle", False)),
    )


@dataclass
class ValidationReport:
  """Result of validating an input Google Sheet or CSV catalog."""

  valid: bool
  total_rows: int
  valid_rows: int
  skipped_rows: int
  matched_columns: dict[str, str]
  extra_columns: list[str]
  errors: list[ValidationIssue] = field(default_factory=list)
  warnings: list[ValidationIssue] = field(default_factory=list)
  items: list[CatalogItem] = field(default_factory=list)

  def to_summary_dict(self) -> dict[str, Any]:
    """Serializes the report summary (without full items payload)."""
    return {
        "valid": self.valid,
        "total_rows": self.total_rows,
        "valid_rows": self.valid_rows,
        "skipped_rows": self.skipped_rows,
        "matched_columns": dict(self.matched_columns),
        "extra_columns": list(self.extra_columns),
        "error_count": len(self.errors),
        "warning_count": len(self.warnings),
        "errors": [e.to_dict() for e in self.errors],
        "warnings": [w.to_dict() for w in self.warnings],
    }


def parse_target_size(size_str: str) -> tuple[int, int]:
  """Parses a 'WxH' target dimension string into validated (width, height)."""
  match = re.fullmatch(r"(\d+)[xX](\d+)", (size_str or "").strip())
  if not match:
    raise ValueError(
        f"Invalid target image size '{size_str}'. Expected WxH (e.g."
        " 1500x1500)."
    )
  width, height = int(match.group(1)), int(match.group(2))
  if not (64 <= width <= 4096 and 64 <= height <= 4096):
    raise ValueError(
        f"Target image size {width}x{height} out of allowed bounds (64-4096px)."
    )
  return width, height


def closest_aspect_ratio(width: int, height: int) -> str:
  """Returns the closest Gemini Platform supported aspect ratio label."""
  ratio = width / max(1, height)
  return min(ASPECT_RATIOS, key=lambda key: abs(ASPECT_RATIOS[key] - ratio))


def pick_vertex_image_size(
    target_w: int, target_h: int, model_name: str = ""
) -> str:
  """Selects a valid Gemini Platform image_size enum ('1K', '2K', or '4K')."""
  # gemini-3.1-flash-lite-image only supports 1K (2K/4K return 400).
  if "flash-lite" in (model_name or ""):
    return "1K"
  longest = max(target_w, target_h)
  if longest <= 900:
    return "1K"
  if longest <= 1900:
    return "2K"
  return "4K"


def estimate_cost_per_image(
    model_name: str, target_w: int, target_h: int, is_batch: bool = True
) -> float:
  """Estimates per-image USD cost for the given model and output size."""
  if model_name == MODEL_LANCZOS:
    return 0.0
  img_sz = pick_vertex_image_size(target_w, target_h, model_name)
  out_tok = 1120 if img_sz == "1K" else (1680 if img_sz == "2K" else 2520)
  table = PRICING_BATCH_USD_PER_1M if is_batch else PRICING_ONLINE_USD_PER_1M
  rates = table.get(model_name, table[MODEL_FLASH_IMAGE])
  return (1200 * rates["in"] + out_tok * rates["img"]) / 1_000_000.0


def compute_usage_cost(
    usage: Any,
    model_name: str,
    target_w: int,
    target_h: int,
    is_batch: bool = True,
) -> tuple[int, int, float]:
  """Computes (input_tokens, image_output_tokens, cost_usd) from usage."""
  if model_name == MODEL_LANCZOS:
    return 0, 0, 0.0
  table = PRICING_BATCH_USD_PER_1M if is_batch else PRICING_ONLINE_USD_PER_1M
  rates = table.get(model_name, table[MODEL_FLASH_IMAGE])
  if not usage:
    est = estimate_cost_per_image(
        model_name, target_w, target_h, is_batch=is_batch
    )
    img_sz = pick_vertex_image_size(target_w, target_h, model_name)
    out_tok = 1120 if img_sz == "1K" else (1680 if img_sz == "2K" else 2520)
    return 1200, out_tok, est

  def _get(obj: Any, *keys: str) -> Any:
    for key in keys:
      val = obj.get(key) if isinstance(obj, dict) else getattr(obj, key, None)
      if val is not None:
        return val
    return None

  in_tok = int(_get(usage, "prompt_token_count", "promptTokenCount") or 1200)
  img_out = 0
  txt_out = 0
  details = (
      _get(usage, "candidates_tokens_details", "candidatesTokensDetails") or []
  )
  if details:
    for item in details:
      modality = str(_get(item, "modality") or "")
      count = int(_get(item, "token_count", "tokenCount") or 0)
      if "IMAGE" in modality:
        img_out += count
      else:
        txt_out += count
    txt_out += int(
        _get(usage, "thoughts_token_count", "thoughtsTokenCount") or 0
    )
  else:
    img_out = int(
        _get(usage, "candidates_token_count", "candidatesTokenCount") or 1680
    )
  cost_usd = (
      in_tok * rates["in"] + txt_out * rates["txt"] + img_out * rates["img"]
  ) / 1_000_000.0
  return in_tok, img_out, cost_usd


def safe_filename_id(raw_id: str) -> str:
  """Sanitizes a SKU ID into a traversal-free filename prefix."""
  cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", str(raw_id).strip())
  # Collapse consecutive dots so '..' can never appear in filenames.
  cleaned = re.sub(r"\.{2,}", "_", cleaned).strip("._-")
  return cleaned[:110] or "item"


def short_sha(text: str, length: int = 20) -> str:
  """Returns a deterministic truncated SHA-256 hex digest."""
  return hashlib.sha256(text.encode("utf-8")).hexdigest()[:length]


_FILENAME_ID_MAX_LEN = 110
_FILENAME_HASH_LEN = 20
_FILENAME_HASH_SUFFIX_RE = re.compile(rf"_[0-9a-fA-F]{{{_FILENAME_HASH_LEN}}}$")


def unique_filename_id(raw_id: str) -> str:
  """Returns a traversal-free filename prefix that disambiguates lossy SKU IDs.

  Clean ASCII SKU IDs that pass through `safe_filename_id` losslessly
  (`str(raw_id) == safe_filename_id(raw_id)`) and do not end with the reserved
  `_<20-hex>` suffix pattern are returned unchanged so existing filenames remain
  stable. When sanitization alters, strips, collapses, or truncates `raw_id`
  (such as punctuation like `'SKU/100'`, `'SKU:100'`, non-ASCII/CJK characters,
  or IDs longer than 110 characters), or when a clean ID ends with a
  `_<20-hex>` suffix, a deterministic 20-hex-character SHA-256 suffix of the
  original `raw_id` is appended while keeping the total length within 110
  characters so clean and hashed output namespaces stay disjoint.

  Args:
    raw_id: Raw catalog SKU identifier.

  Returns:
    Path-safe filename prefix (1-110 characters from `[A-Za-z0-9._-]`, never
    containing `..` or leading/trailing `._-`).
  """
  raw = str(raw_id)
  base = safe_filename_id(raw)
  if raw == base and not _FILENAME_HASH_SUFFIX_RE.search(raw):
    return base
  max_prefix_len = _FILENAME_ID_MAX_LEN - _FILENAME_HASH_LEN - 1
  prefix = base[:max_prefix_len].rstrip("._-") or "item"
  digest = short_sha(raw, _FILENAME_HASH_LEN)
  return f"{prefix}_{digest}"


def compute_net_additional_angles(
    item: CatalogItem, generating_lifestyle: bool = True
) -> int:
  """Computes net studio additional images needed (max 2 with lifestyle)."""
  if item.exclude_additional or not item.image_link:
    return 0
  raw_missing = max(0, 3 - len(item.additional_image_urls))
  if raw_missing == 0:
    return 0
  will_have_new_lifestyle = (
      generating_lifestyle
      and not item.lifestyle_image_link
      and not item.exclude_lifestyle
  )
  if will_have_new_lifestyle:
    return max(0, raw_missing - 1)
  return raw_missing


def sanitize_csv_cell(value: Any) -> str:
  """Neutralizes CSV formula injection prefixes (=, +, -, @, tab, CR)."""
  text = "" if value is None else str(value)
  if text and text[0] in ("=", "+", "-", "@", "\t", "\r"):
    return f"'{text}"
  return text


_SAFE_GCP_ID_RE = re.compile(r"^[a-zA-Z0-9._:-]{1,128}$")
_SAFE_PATH_SEGMENT_RE = re.compile(r"^[a-zA-Z0-9_-]{1,128}$")
_CLOUD_RUN_EXEC_RE = re.compile(
    r"^projects/([^/]+)/locations/([^/]+)/jobs/([^/]+)/executions/([^/]+)$"
)
_VERTEX_BATCH_JOB_RE = re.compile(
    r"^projects/([^/]+)/locations/([^/]+)/batchPredictionJobs/([^/]+)$"
)


def _is_valid_gcp_project(value: str) -> bool:
  """Returns True when value is a safe GCP project ID without dot-segments."""
  if not value or value in (".", "..") or ".." in value:
    return False
  return bool(_SAFE_GCP_ID_RE.fullmatch(value))


def _is_valid_path_segment(value: str) -> bool:
  """Returns True when value is a safe Cloud Console URL path segment."""
  return bool(value and _SAFE_PATH_SEGMENT_RE.fullmatch(value))


def build_cloud_run_console_url(
    project_id: str,
    region: str = "",
    job_name: str = "",
    execution_name: str = "",
) -> str:
  """Builds a validated Google Cloud Console URL for a Cloud Run Job run."""
  proj = (project_id or "").strip()
  if not _is_valid_gcp_project(proj):
    return ""
  q_proj = urllib.parse.quote(proj, safe="")

  exec_match = _CLOUD_RUN_EXEC_RE.fullmatch((execution_name or "").strip())
  if exec_match:
    exec_proj, exec_region, exec_job, exec_id = exec_match.groups()
    if (
        _is_valid_gcp_project(exec_proj)
        and _is_valid_path_segment(exec_region)
        and _is_valid_path_segment(exec_job)
        and _is_valid_path_segment(exec_id)
    ):
      q_reg = urllib.parse.quote(exec_region, safe="")
      q_exec = urllib.parse.quote(exec_id, safe="")
      return (
          "https://console.cloud.google.com/run/jobs/executions/details/"
          f"{q_reg}/{q_exec}/tasks?project={q_proj}"
      )

  reg = (region or "").strip()
  jname = (job_name or "").strip()
  if _is_valid_path_segment(reg) and _is_valid_path_segment(jname):
    q_reg = urllib.parse.quote(reg, safe="")
    q_job = urllib.parse.quote(jname, safe="")
    return (
        "https://console.cloud.google.com/run/jobs/details/"
        f"{q_reg}/{q_job}/executions?project={q_proj}"
    )
  return ""


def build_vertex_batch_console_url(
    job_name: str,
    project_id: str = "",
) -> str:
  """Builds a validated Cloud Console URL for a Gemini Platform Batch job."""
  match = _VERTEX_BATCH_JOB_RE.fullmatch((job_name or "").strip())
  if not match:
    return ""
  parsed_proj, location, job_id = match.groups()
  eff_proj = (project_id or "").strip() or parsed_proj.strip()
  if not (
      _is_valid_gcp_project(parsed_proj.strip())
      and _is_valid_gcp_project(eff_proj)
      and _is_valid_path_segment(location)
      and _is_valid_path_segment(job_id)
  ):
    return ""
  q_loc = urllib.parse.quote(location, safe="")
  q_job = urllib.parse.quote(job_id, safe="")
  q_proj = urllib.parse.quote(eff_proj, safe="")
  return (
      "https://console.cloud.google.com/vertex-ai/locations/"
      f"{q_loc}/batch-predictions/{q_job}?project={q_proj}"
  )


def build_vertex_batch_list_console_url(project_id: str) -> str:
  """Builds a validated Cloud Console URL for the batch job list.

  Targets the Gemini Platform Batch job list.
  """
  proj = (project_id or "").strip()
  if not _is_valid_gcp_project(proj):
    return ""
  return (
      "https://console.cloud.google.com/vertex-ai/batch-predictions"
      f"?project={urllib.parse.quote(proj, safe='')}"
  )


def utc_now_iso() -> str:
  """Returns the current UTC timestamp as an ISO-8601 string."""
  return datetime.datetime.now(datetime.timezone.utc).isoformat()


def to_iso_utc(value: Any) -> str | None:
  """Normalizes a datetime or ISO string into an ISO-8601 UTC string.

  Args:
    value: A datetime instance, ISO-8601 string, or None.

  Returns:
    Normalized UTC ISO-8601 string, or None when `value` is None, blank,
    invalid, or of an unsupported type.
  """
  if value is None:
    return None
  if isinstance(value, datetime.datetime):
    if value.tzinfo is None:
      dt = value.replace(tzinfo=datetime.timezone.utc)
    else:
      dt = value.astimezone(datetime.timezone.utc)
    return dt.isoformat()
  if isinstance(value, str):
    dt = parse_iso_utc(value)
    return dt.isoformat() if dt is not None else None
  return None


def parse_iso_utc(raw: str | None) -> datetime.datetime | None:
  """Parses an ISO-8601 timestamp string into a UTC-aware datetime.

  Args:
    raw: ISO-8601 timestamp string (naive, offset-aware, or trailing `Z`), or
      None.

  Returns:
    UTC-aware datetime on success, or None if `raw` is empty or invalid.
  """
  if not raw:
    return None
  try:
    dt = datetime.datetime.fromisoformat(raw.strip())
  except ValueError:
    return None
  if dt.tzinfo is None:
    return dt.replace(tzinfo=datetime.timezone.utc)
  return dt.astimezone(datetime.timezone.utc)
