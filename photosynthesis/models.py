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
import hashlib
import re
from typing import Any

# Supported execution models and standard Vertex AI list rates (USD / 1M tok).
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
  """Returns the closest Vertex AI supported aspect ratio label."""
  ratio = width / max(1, height)
  return min(ASPECT_RATIOS, key=lambda key: abs(ASPECT_RATIOS[key] - ratio))


def pick_vertex_image_size(
    target_w: int, target_h: int, model_name: str = ""
) -> str:
  """Selects a valid Vertex AI image_size enum ('1K', '2K', or '4K')."""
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
