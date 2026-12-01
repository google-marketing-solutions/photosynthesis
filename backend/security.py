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
"""Security middleware, upload validation, path guards, and rate limiting."""

from collections import defaultdict
from collections import deque
import os
import re
import threading
import time
from typing import Any
import unicodedata

from fastapi import HTTPException
from fastapi import Request
from photosynthesis.gcs_store import validate_rel_path
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse
from starlette.responses import Response

MAX_CSV_UPLOAD_BYTES = 10 * 1024 * 1024  # 10 MB upload limit.
MAX_RUN_NAME_LENGTH = 100
ALLOWED_UPLOAD_EXTENSIONS = frozenset({".csv", ".tsv"})
RUN_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{4,64}$")
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")
ALLOWED_ARTIFACT_PREFIXES = (
    "inputs/",
    "pilot_qa/",
    "zips/",
    "deliverables/",
    "final_images/",
)

CSP_HEADER = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self'; "
    "img-src 'self' https: data: blob:; "
    "font-src 'self'; "
    "connect-src 'self'; "
    "object-src 'none'; "
    "frame-ancestors 'none'; "
    "base-uri 'self'; "
    "form-action 'self'"
)


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
  """Attaches strict defense-in-depth HTTP security headers to all responses."""

  async def dispatch(self, request: Request, call_next) -> Response:
    response = await call_next(request)
    response.headers["Content-Security-Policy"] = CSP_HEADER
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Permissions-Policy"] = (
        "camera=(), microphone=(), geolocation=()"
    )
    if request.url.path.startswith("/api/"):
      response.headers["Cache-Control"] = "no-store"
    else:
      response.headers["Cache-Control"] = "no-cache"
    return response


class SlidingWindowRateLimiter:
  """In-memory per-IP sliding-window rate limiter with bounded key eviction."""

  MAX_TRACKED_KEYS = 10_000

  def __init__(self, max_requests: int = 120, window_seconds: int = 60):
    """Initializes the rate limiter window and request cap."""
    self.max_requests = max_requests
    self.window_seconds = window_seconds
    self._lock = threading.Lock()
    self._buckets: dict[str, deque[float]] = defaultdict(deque)

  def allow(self, key: str) -> bool:
    """Returns True if the request is within the rate limit."""
    now = time.monotonic()
    cutoff = now - self.window_seconds
    with self._lock:
      if (
          len(self._buckets) >= self.MAX_TRACKED_KEYS
          and key not in self._buckets
      ):
        stale_keys = [
            k for k, dq in self._buckets.items() if not dq or dq[-1] < cutoff
        ]
        for stale in stale_keys:
          del self._buckets[stale]
        if len(self._buckets) >= self.MAX_TRACKED_KEYS:
          self._buckets.pop(next(iter(self._buckets)))

      bucket = self._buckets[key]
      while bucket and bucket[0] < cutoff:
        bucket.popleft()
      if len(bucket) >= self.max_requests:
        return False
      bucket.append(now)
      return True

  def reset(self) -> None:
    """Clears all rate-limit counters (useful in tests)."""
    with self._lock:
      self._buckets.clear()


class RateLimitMiddleware(BaseHTTPMiddleware):
  """Applies sliding-window rate limiting to /api/ routes."""

  def __init__(self, app: Any, limiter: SlidingWindowRateLimiter):
    """Binds middleware to the given rate limiter."""
    super().__init__(app)
    self.limiter = limiter

  async def dispatch(self, request: Request, call_next: Any) -> Response:
    if request.url.path.startswith("/api/") and (
        request.url.path != "/api/health"
    ):
      xff = request.headers.get("X-Forwarded-For", "").strip()
      # Use rightmost IP appended by Cloud Run / Google Front End, not leftmost
      # client-spoofable entry.
      client_ip = (
          xff.split(",")[-1].strip()
          if xff
          else (request.client.host if request.client else "unknown")
      )
      if not self.limiter.allow(client_ip):
        return JSONResponse(
            status_code=429,
            content={
                "detail": (
                    "Rate limit exceeded. Please pause briefly and try again."
                )
            },
        )
    return await call_next(request)


def validate_run_id(run_id: str) -> str:
  """Validates a run ID against the strict character and length allowlist."""
  cleaned = (run_id or "").strip()
  if not RUN_ID_RE.fullmatch(cleaned):
    raise HTTPException(
        status_code=400,
        detail=(
            "Invalid run_id. Expected 4-64 characters matching [a-zA-Z0-9_-]."
        ),
    )
  return cleaned


def validate_run_name(raw_name: str | None) -> str:
  """Validates an optional display run name (trimmed, 0-100 chars, no ctrls)."""
  if raw_name is None:
    return ""
  if not isinstance(raw_name, str):
    raise HTTPException(status_code=400, detail="run_name must be a string.")
  if _CONTROL_CHARS_RE.search(raw_name) or any(
      unicodedata.category(ch) in ("Cc", "Cf", "Zl", "Zp") for ch in raw_name
  ):
    raise HTTPException(
        status_code=400,
        detail="Run name must not contain control or formatting characters.",
    )
  cleaned = raw_name.strip()
  if len(cleaned) > MAX_RUN_NAME_LENGTH:
    raise HTTPException(
        status_code=400,
        detail=f"Run name must be {MAX_RUN_NAME_LENGTH} characters or fewer.",
    )
  return cleaned


def validate_csv_upload(
    filename: str,
    content: bytes,
    max_bytes: int = MAX_CSV_UPLOAD_BYTES,
) -> None:
  """Validates uploaded CSV/TSV extension, size cap, and UTF-8 encoding."""
  base = os.path.basename(filename or "").strip()
  _, ext = os.path.splitext(base.lower())
  if ext not in ALLOWED_UPLOAD_EXTENSIONS:
    raise HTTPException(
        status_code=400,
        detail=(
            f"Unsupported file type '{ext or 'none'}'. Upload a .csv or .tsv"
            " file."
        ),
    )
  if not content:
    raise HTTPException(status_code=400, detail="Uploaded CSV file is empty.")
  if len(content) > max_bytes:
    raise HTTPException(
        status_code=413,
        detail=(
            "Uploaded file exceeds maximum allowed size"
            f" ({max_bytes // (1024 * 1024)} MB)."
        ),
    )
  if b"\x00" in content:
    raise HTTPException(
        status_code=400,
        detail="Uploaded file contains null bytes and is not a valid CSV.",
    )
  try:
    content.decode("utf-8-sig")
  except UnicodeDecodeError as exc:
    raise HTTPException(
        status_code=400,
        detail="Uploaded CSV must be UTF-8 encoded.",
    ) from exc


def validate_artifact_download_path(rel_path: str) -> str:
  """Validates a downloadable artifact path against traversal and allowlist."""
  try:
    clean = validate_rel_path(rel_path)
  except ValueError as exc:
    raise HTTPException(
        status_code=400, detail=f"Invalid artifact path: {exc}"
    ) from exc
  if not clean.startswith(ALLOWED_ARTIFACT_PREFIXES):
    raise HTTPException(
        status_code=403,
        detail=(
            "Requested path is not an exportable artifact"
            f" (allowed prefixes: {', '.join(ALLOWED_ARTIFACT_PREFIXES)})."
        ),
    )
  return clean
