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
"""Google Cloud Storage persistence, source staging, and IAM preflight checks."""

from collections.abc import Callable
import concurrent.futures as cf
import datetime
import io
import json
import logging
import posixpath
import threading
import time
from typing import Any
from typing import Protocol

from google.api_core import exceptions as api_exceptions
import google.auth
from google.auth.transport import requests as auth_requests
from google.cloud import storage
from photosynthesis.models import short_sha
from photosynthesis.prober import download_pil_rgb
from photosynthesis.prober import make_http_session
import requests

logger = logging.getLogger(__name__)

ALLOWED_FINAL_IMAGE_PREFIXES = (
    "main_upscaled/",
    "additional/",
    "lifestyle/",
)


def parse_gcs_uri(
    spec: str, default_prefix: str = "photosynthesis"
) -> tuple[str, str]:
  """Parses a 'gs://bucket/prefix' or 'bucket/prefix' spec."""
  cleaned = (spec or "").strip()
  if cleaned.startswith("gs://"):
    cleaned = cleaned[5:]
  cleaned = cleaned.strip("/")
  if not cleaned:
    raise ValueError("GCS bucket specification cannot be empty.")
  if "/" in cleaned:
    bucket_name, prefix = cleaned.split("/", 1)
    prefix = prefix.strip("/")
  else:
    bucket_name, prefix = cleaned, default_prefix.strip("/")
  if not bucket_name:
    raise ValueError(f"Invalid GCS bucket specification: '{spec}'.")
  return bucket_name, prefix


def validate_rel_path(rel_path: str) -> str:
  """Validates a relative GCS object path to prevent traversal."""
  raw = (rel_path or "").strip()
  if not raw or "\x00" in raw or "\\" in raw or raw.startswith("/"):
    raise ValueError(f"Invalid relative GCS path: '{rel_path}'.")
  parts = raw.split("/")
  if any(p in ("", ".", "..") for p in parts):
    raise ValueError(f"Path traversal or empty segment rejected: '{rel_path}'.")
  normalized = posixpath.normpath(raw)
  if normalized.startswith(("..", "/")):
    raise ValueError(f"Normalized path escapes root: '{rel_path}'.")
  return normalized


def make_gcs_client(
    project: str | None = None,
    credentials: Any = None,
    pool_size: int = 64,
) -> storage.Client:
  """Creates a Cloud Storage client with an expanded HTTP connection pool."""
  client = storage.Client(project=project or None, credentials=credentials)
  http_sess = getattr(client, "_http", None)
  if http_sess is not None and hasattr(http_sess, "mount"):
    adapter = requests.adapters.HTTPAdapter(
        pool_connections=pool_size, pool_maxsize=pool_size
    )
    http_sess.mount("https://", adapter)
    http_sess.mount("http://", adapter)
  return client


class GcsRunStore:
  """Run-scoped persistence manager backed by a Cloud Storage bucket."""

  def __init__(
      self,
      bucket: Any,
      prefix: str,
      gcs_client: Any = None,
      credentials: Any = None,
      base_prefix: str | None = None,
  ):
    self.bucket = bucket
    self.bucket_name: str = bucket.name
    self.prefix: str = prefix.strip("/")
    self.gcs_client = gcs_client
    self.credentials = credentials
    self._base_prefix: str | None = (
        base_prefix.strip("/") if base_prefix is not None else None
    )

  @classmethod
  def from_bucket_spec(
      cls,
      bucket_spec: str,
      run_id: str = "",
      project: str | None = None,
      credentials: Any = None,
      gcs_client: Any = None,
  ) -> "GcsRunStore":
    """Constructs a verified GcsRunStore from a bucket spec and optional run."""
    bucket_name, base_prefix = parse_gcs_uri(bucket_spec)
    client = gcs_client or make_gcs_client(
        project=project, credentials=credentials
    )
    bucket = client.bucket(bucket_name)
    full_prefix = base_prefix
    if run_id:
      safe_run = validate_rel_path(run_id)
      full_prefix = (
          f"{base_prefix}/runs/{safe_run}"
          if base_prefix
          else f"runs/{safe_run}"
      )
    return cls(
        bucket=bucket,
        prefix=full_prefix,
        gcs_client=client,
        credentials=credentials,
        base_prefix=base_prefix,
    )

  def root_store(self) -> "GcsRunStore":
    """Returns a GcsRunStore pointing to the bucket root prefix above runs/."""
    if self._base_prefix is not None:
      if self.prefix == self._base_prefix:
        return self
      return GcsRunStore(
          bucket=self.bucket,
          prefix=self._base_prefix,
          gcs_client=self.gcs_client,
          credentials=self.credentials,
          base_prefix=self._base_prefix,
      )
    if "/runs/" in self.prefix:
      base_prefix = self.prefix.rpartition("/runs/")[0]
      return GcsRunStore(
          bucket=self.bucket,
          prefix=base_prefix,
          gcs_client=self.gcs_client,
          credentials=self.credentials,
          base_prefix=base_prefix,
      )
    if self.prefix.startswith("runs/"):
      return GcsRunStore(
          bucket=self.bucket,
          prefix="",
          gcs_client=self.gcs_client,
          credentials=self.credentials,
          base_prefix="",
      )
    return self

  def blob_path(self, rel_path: str) -> str:
    """Returns the full object key inside the bucket for a relative path."""
    clean_rel = validate_rel_path(rel_path)
    return f"{self.prefix}/{clean_rel}" if self.prefix else clean_rel

  def gcs_uri(self, rel_path: str) -> str:
    """Returns the full gs:// URI for a relative path."""
    return f"gs://{self.bucket_name}/{self.blob_path(rel_path)}"

  def exists(self, rel_path: str) -> bool:
    """Returns True if the relative object exists in GCS."""
    return bool(self.bucket.blob(self.blob_path(rel_path)).exists())

  def read_bytes(self, rel_path: str) -> bytes:
    """Downloads raw bytes from a run-scoped GCS object."""
    return self.bucket.blob(self.blob_path(rel_path)).download_as_bytes()

  def save_bytes(
      self,
      rel_path: str,
      data: bytes,
      content_type: str = "application/octet-stream",
  ) -> str:
    """Uploads raw bytes to a run-scoped GCS object and returns gs:// URI."""
    key = self.blob_path(rel_path)
    self.bucket.blob(key).upload_from_string(data, content_type=content_type)
    return f"gs://{self.bucket_name}/{key}"

  def read_json(self, rel_path: str, default: Any = None) -> Any:
    """Reads a JSON object from GCS or returns default if missing."""
    blob = self.bucket.blob(self.blob_path(rel_path))
    if not blob.exists():
      return default
    return json.loads(blob.download_as_text(encoding="utf-8"))

  def write_json(self, rel_path: str, payload: Any) -> str:
    """Serializes payload as pretty JSON and writes it to GCS."""
    key = self.blob_path(rel_path)
    self.bucket.blob(key).upload_from_string(
        json.dumps(payload, indent=2), content_type="application/json"
    )
    return f"gs://{self.bucket_name}/{key}"

  def read_json_with_generation(
      self, rel_path: str, default: Any = None
  ) -> tuple[Any, int | None]:
    """Reads a JSON object and its GCS generation, or (default, None).

    Uses a single media download so the returned payload and generation come
    from the same object revision without a separate existence check.

    Args:
      rel_path: Relative object path under this store's prefix.
      default: Value returned alongside None when the object does not exist.

    Returns:
      A `(payload, generation)` tuple where `generation` is the integer GCS
      object generation, or `(default, None)` if the object is missing. If the
      object exists but generation metadata is unavailable, returns
      `(payload, None)`.
    """
    key = self.blob_path(rel_path)
    blob = self.bucket.blob(key)
    try:
      text = blob.download_as_text(encoding="utf-8")
    except api_exceptions.NotFound:
      return default, None
    generation = blob.generation
    if generation is None:
      try:
        blob.reload()
        generation = blob.generation
        if generation is None:
          return json.loads(text), None
        text = self.bucket.blob(key).download_as_text(
            encoding="utf-8", if_generation_match=int(generation)
        )
      except api_exceptions.NotFound:
        return default, None
    return json.loads(text), int(generation)

  def write_json_if_generation_match(
      self, rel_path: str, payload: Any, generation: int
  ) -> bool:
    """Writes pretty JSON to GCS only if the object's generation matches.

    Args:
      rel_path: Relative object path under this store's prefix.
      payload: JSON-serializable object to persist.
      generation: Expected GCS object generation (0 requires object absence).

    Returns:
      True if the conditional write succeeded, or False if GCS rejected the
      precondition because another writer updated or deleted the object
      (HTTP 412 PreconditionFailed).
    """
    key = self.blob_path(rel_path)
    try:
      self.bucket.blob(key).upload_from_string(
          json.dumps(payload, indent=2),
          content_type="application/json",
          if_generation_match=generation,
      )
    except api_exceptions.PreconditionFailed:
      return False
    return True

  def read_jsonl(self, rel_path: str) -> list[dict[str, Any]]:
    """Reads all non-empty JSONL lines from a GCS object."""
    blob = self.bucket.blob(self.blob_path(rel_path))
    if not blob.exists():
      return []
    text = blob.download_as_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines() if line.strip()]

  def write_jsonl(self, rel_path: str, records: list[dict[str, Any]]) -> str:
    """Writes a list of dicts as JSONL to GCS."""
    key = self.blob_path(rel_path)
    body = "\n".join(json.dumps(r) for r in records) + ("\n" if records else "")
    self.bucket.blob(key).upload_from_string(
        body, content_type="application/jsonl"
    )
    return f"gs://{self.bucket_name}/{key}"

  def list_rel_paths(self, rel_prefix: str = "") -> list[str]:
    """Lists relative object paths under rel_prefix within this store."""
    if rel_prefix:
      clean_sub = validate_rel_path(rel_prefix.rstrip("/"))
      full_prefix = (
          f"{self.prefix}/{clean_sub}/" if self.prefix else f"{clean_sub}/"
      )
    else:
      full_prefix = f"{self.prefix}/" if self.prefix else ""

    strip_len = len(f"{self.prefix}/") if self.prefix else 0
    paths: list[str] = []
    for blob in self.bucket.list_blobs(prefix=full_prefix):
      rel = blob.name[strip_len:] if strip_len else blob.name
      if rel:
        paths.append(rel)
    return paths

  def save_final_jpeg(self, jpeg_bytes: bytes, rel_subpath: str) -> str:
    """Saves a finalized JPEG under final_images/<rel_subpath>."""
    clean_sub = validate_rel_path(rel_subpath)
    if not clean_sub.startswith(ALLOWED_FINAL_IMAGE_PREFIXES):
      raise ValueError(
          f"Final image path must start with {ALLOWED_FINAL_IMAGE_PREFIXES}:"
          f" '{rel_subpath}'."
      )
    return self.save_bytes(
        f"final_images/{clean_sub}", jpeg_bytes, content_type="image/jpeg"
    )

  def save_pilot_jpeg(self, jpeg_bytes: bytes, rel_subpath: str) -> str:
    """Saves a pilot QA image under pilot_qa/<rel_subpath>."""
    clean_sub = validate_rel_path(rel_subpath)
    return self.save_bytes(
        f"pilot_qa/{clean_sub}", jpeg_bytes, content_type="image/jpeg"
    )

  def upsert_results_jsonl(
      self, step_tag: str, new_records: list[dict[str, Any]]
  ) -> list[dict[str, Any]]:
    """Upserts result records by task_key into results/<step_tag>_results."""
    rel_path = f"results/{validate_rel_path(step_tag)}_results.jsonl"
    by_tkey: dict[str, dict[str, Any]] = {}
    for existing in self.read_jsonl(rel_path):
      tkey = existing.get("task_key")
      if tkey:
        by_tkey[str(tkey)] = existing
    for rec in new_records:
      tkey = rec.get("task_key")
      if tkey:
        by_tkey[str(tkey)] = rec
    merged = list(by_tkey.values())
    if new_records:
      self.write_jsonl(rel_path, merged)
    return merged

  def load_reusable_completed_task_keys(
      self,
      step_tag: str,
      model_name: str,
      target_w: int,
      target_h: int,
      fit_mode: str,
      expected_prompt_hashes: dict[str, str] | None = None,
      default_prompt_hashes: dict[str, str] | None = None,
  ) -> set[str]:
    """Returns task_keys already saved as ok with matching model/size/fit/prompt."""
    rel_path = f"results/{validate_rel_path(step_tag)}_results.jsonl"
    reusable: set[str] = set()
    for rec in self.read_jsonl(rel_path):
      if not (
          rec.get("status") == "ok"
          and rec.get("model") == model_name
          and int(rec.get("target_w") or 0) == int(target_w)
          and int(rec.get("target_h") or 0) == int(target_h)
          and rec.get("fit_mode") == fit_mode
          and str(rec.get("gcs_path") or "").startswith("gs://")
      ):
        continue
      tkey = str(rec["task_key"])
      if expected_prompt_hashes is not None and tkey in expected_prompt_hashes:
        expected_hash = expected_prompt_hashes[tkey]
        rec_hash = str(rec.get("prompt_hash") or "")
        if rec_hash:
          if rec_hash != expected_hash:
            continue
        elif default_prompt_hashes is None or (
            expected_hash != default_prompt_hashes.get(tkey, "")
        ):
          continue
      reusable.add(tkey)
    return reusable

  def count_uncached_sources(self, urls: list[str]) -> tuple[int, int]:
    """Returns (total_unique_urls, uncached_count) against src_images/."""
    unique_urls = sorted({u for u in urls if u})
    if not unique_urls:
      return 0, 0
    existing = set(self.list_rel_paths("src_images"))
    uncached = sum(
        1
        for u in unique_urls
        if f"src_images/{short_sha(u, 24)}.jpg" not in existing
    )
    return len(unique_urls), uncached

  def stage_unique_sources(
      self,
      urls: list[str],
      max_workers: int = 32,
      check_dns: bool = True,
      progress_cb: Callable[[dict[str, Any]], None] | None = None,
  ) -> tuple[dict[str, str], dict[str, str]]:
    """Downloads unique source URLs and stages them as JPEGs in GCS.

    Args:
      urls: Source image URLs to deduplicate and stage.
      max_workers: Maximum concurrent HTTP downloads and GCS uploads.
      check_dns: Whether to validate resolved public IP addresses (SSRF guard).
      progress_cb: Optional callback receiving progress event dicts (`phase`,
        `message`, `current`, `total`); passing None disables progress events.

    Returns:
      Tuple of `(url_to_gcs, failed)` dictionaries mapping staged URLs to GCS
      URIs and failed URLs to error strings.
    """
    unique_urls = sorted({u for u in urls if u})
    existing = set(self.list_rel_paths("src_images"))
    url_to_gcs: dict[str, str] = {}
    to_upload: list[tuple[str, str]] = []

    for url in unique_urls:
      rel = f"src_images/{short_sha(url, 24)}.jpg"
      url_to_gcs[url] = self.gcs_uri(rel)
      if rel not in existing:
        to_upload.append((url, rel))

    total_urls = len(unique_urls)
    already_staged = total_urls - len(to_upload)
    failed: dict[str, str] = {}
    if not to_upload:
      if progress_cb is not None and total_urls > 0:
        progress_cb({
            "phase": "staging_sources",
            "message": (
                f"Staging source images to GCS ({total_urls}/{total_urls})..."
            ),
            "current": total_urls,
            "total": total_urls,
            "force": True,
        })
      return url_to_gcs, failed

    if progress_cb is not None:
      progress_cb({
          "phase": "staging_sources",
          "message": (
              f"Staging source images to GCS ({already_staged}/{total_urls})..."
          ),
          "current": already_staged,
          "total": total_urls,
          "force": True,
      })

    sess = make_http_session(pool_size=max_workers + 8)
    lock = threading.Lock()
    cb_lock = threading.Lock()
    completed_count = already_staged

    def _upload_one(pair: tuple[str, str]) -> None:
      nonlocal completed_count
      src_url, rel_path = pair
      try:
        im = download_pil_rgb(src_url, sess, check_dns=check_dns)
        buf = io.BytesIO()
        im.save(buf, format="JPEG", quality=92)
        self.save_bytes(rel_path, buf.getvalue(), content_type="image/jpeg")
      except Exception as exc:
        logger.warning("Failed staging source %s: %s", src_url, exc)
        with lock:
          failed[src_url] = str(exc)[:200]
      with cb_lock:
        completed_count += 1
        current_now = completed_count
        if progress_cb is not None:
          progress_cb({
              "phase": "staging_sources",
              "message": (
                  "Staging source images to GCS"
                  f" ({current_now}/{total_urls})..."
              ),
              "current": current_now,
              "total": total_urls,
              "force": current_now == total_urls,
          })

    with cf.ThreadPoolExecutor(max_workers=max_workers) as executor:
      list(executor.map(_upload_one, to_upload))

    for bad_url in failed:
      url_to_gcs.pop(bad_url, None)
    return url_to_gcs, failed

  def check_vertex_service_agent_iam(
      self, project_number: str | None = None
  ) -> dict[str, Any]:
    """Checks Gemini Platform Service Agent bucket access."""
    if not project_number:
      return {
          "checked": False,
          "ok": True,
          "message": (
              "Project number not supplied; skipped Gemini Platform Service"
              " Agent bucket IAM check."
          ),
      }
    agent_member = (
        f"serviceAccount:service-{project_number}"
        "@gcp-sa-aiplatform.iam.gserviceaccount.com"
    )
    allowed_roles = {
        "roles/storage.objectUser",
        "roles/storage.objectAdmin",
        "roles/storage.admin",
    }
    try:
      policy = self.bucket.get_iam_policy(requested_policy_version=3)
      for binding in policy.bindings:
        if binding.get("role") in allowed_roles and agent_member in (
            binding.get("members") or []
        ):
          return {
              "checked": True,
              "ok": True,
              "member": agent_member,
              "role": binding.get("role"),
              "message": (
                  f"Gemini Platform Service Agent has {binding.get('role')} on"
                  f" gs://{self.bucket_name}."
              ),
          }
      remediation = (
          "gcloud storage buckets add-iam-policy-binding"
          f" gs://{self.bucket_name} --member={agent_member}"
          " --role=roles/storage.objectUser"
      )
      return {
          "checked": True,
          "ok": False,
          "member": agent_member,
          "message": (
              f"Gemini Platform Service Agent ({agent_member}) is missing"
              f" roles/storage.objectUser on gs://{self.bucket_name}."
          ),
          "remediation": remediation,
      }
    except Exception as exc:
      return {
          "checked": False,
          "ok": True,
          "member": agent_member,
          "message": (
              f"Could not inspect bucket IAM policy ({str(exc)[:140]}); ensure"
              f" {agent_member} has roles/storage.objectUser."
          ),
      }

  def create_signed_url(
      self,
      rel_path: str,
      expiration_minutes: int = 60,
      response_disposition: str | None = None,
  ) -> str | None:
    """Attempts to create a V4 GCS signed URL, returning None if unavailable."""
    blob = self.bucket.blob(self.blob_path(rel_path))
    expires = datetime.timedelta(minutes=expiration_minutes)
    kwargs: dict[str, Any] = {
        "version": "v4",
        "expiration": expires,
        "method": "GET",
    }
    if response_disposition:
      kwargs["response_disposition"] = response_disposition

    creds = self.credentials
    if creds is None:
      try:
        creds, _ = google.auth.default()
      except Exception:
        return None

    try:
      if hasattr(creds, "sign_bytes"):
        return blob.generate_signed_url(credentials=creds, **kwargs)
      sa_email = getattr(creds, "service_account_email", None)
      if sa_email and sa_email != "default":
        if not getattr(creds, "valid", False):
          creds.refresh(auth_requests.Request())
        return blob.generate_signed_url(
            service_account_email=sa_email,
            access_token=creds.token,
            **kwargs,
        )
    except Exception as exc:
      logger.debug(
          "Signed URL generation unavailable for %s: %s", rel_path, exc
      )
    return None


def _is_retryable_gcs_error(exc: Exception) -> bool:
  """Returns True when an exception indicates a transient GCS 429/503 error."""
  code = getattr(exc, "code", None)
  if code in (429, 503):
    return True
  if type(exc).__name__ in ("TooManyRequests", "ServiceUnavailable"):
    return True
  return isinstance(
      exc, (api_exceptions.TooManyRequests, api_exceptions.ServiceUnavailable)
  )


class CancellableTimer(Protocol):
  """Protocol for cancellable trailing-edge flush timers."""

  def cancel(self) -> None:
    """Cancels the scheduled timer callback if it has not yet fired."""


def _default_daemon_timer(
    delay: float, callback: Callable[[], None]
) -> CancellableTimer:
  """Starts and returns a daemon threading.Timer."""
  timer = threading.Timer(delay, callback)
  timer.daemon = True
  timer.start()
  return timer


class ThrottledJsonWriter:
  """Thread-safe GCS JSON writer with trailing-edge flush and min interval.

  Attributes:
    store: Backing GCS run store receiving JSON writes.
    rel_path: Relative object path under the run prefix.
    min_interval_sec: Minimum spacing in seconds between writes to `rel_path`.
  """

  def __init__(
      self,
      store: GcsRunStore,
      rel_path: str,
      min_interval_sec: float = 1.2,
      clock: Callable[[], float] | None = None,
      sleep_fn: Callable[[float], None] | None = None,
      timer_factory: (
          Callable[[float, Callable[[], None]], CancellableTimer] | None
      ) = None,
      initial_write_ts: float | None = None,
      terminal_backoff_sec: tuple[float, ...] = (1.0, 2.0),
  ):
    """Initializes a rate-limited writer targeting a single GCS JSON object.

    Args:
      store: Backing GCS run store.
      rel_path: Relative object path under the run prefix.
      min_interval_sec: Minimum spacing in seconds between consecutive writes.
      clock: Optional monotonic clock callable; defaults to `time.monotonic`.
      sleep_fn: Optional sleep callable; defaults to `time.sleep`.
      timer_factory: Optional factory returning a `CancellableTimer` for
        trailing-edge flushes; defaults to a daemon `threading.Timer`.
      initial_write_ts: Optional timestamp of an external prior write to seed
        the throttle window; passing None allows an immediate first write.
      terminal_backoff_sec: Retry backoff durations (seconds) for transient
        terminal write failures.
    """
    self.store = store
    self.rel_path = rel_path
    self.min_interval_sec = max(0.0, float(min_interval_sec))
    self._clock = clock or time.monotonic
    self._sleep = sleep_fn or time.sleep
    self._timer_factory = timer_factory or _default_daemon_timer
    self._lock = threading.Lock()
    self._last_write_ts: float | None = initial_write_ts
    self._pending: Any = None
    self._timer: CancellableTimer | None = None
    self._terminal_backoff = terminal_backoff_sec

  def _cancel_timer_locked(self) -> None:
    if self._timer is not None:
      self._timer.cancel()
      self._timer = None

  def _write_non_terminal_locked(self, payload: Any) -> bool:
    """Writes a non-terminal JSON snapshot while suppressing transient errors."""
    try:
      self.store.write_json(self.rel_path, payload)
    except Exception as exc:
      logger.warning(
          "Non-fatal throttled JSON write error for %s: %s",
          self.rel_path,
          exc,
      )
      self._last_write_ts = self._clock()
      return False
    self._last_write_ts = self._clock()
    return True

  def flush_pending(self) -> bool:
    """Flushes any coalesced pending non-terminal snapshot if window elapsed."""
    with self._lock:
      self._timer = None
      if self._pending is None:
        return False
      now = self._clock()
      if self._last_write_ts is not None and self.min_interval_sec > 0:
        elapsed = now - self._last_write_ts
        if elapsed + 1e-6 < self.min_interval_sec:
          remaining = max(0.0, self.min_interval_sec - elapsed)
          self._timer = self._timer_factory(remaining, self.flush_pending)
          return False
      payload = self._pending
      self._pending = None
      return self._write_non_terminal_locked(payload)

  def write(self, payload: Any, *, terminal: bool = False) -> bool:
    """Writes payload while honoring min_interval_sec for all object writes.

    Non-terminal writes inside the throttle window are coalesced into a single
    pending snapshot (latest wins) and flushed automatically on the trailing
    edge via a single daemon timer. Non-terminal write errors never raise.
    Terminal writes cancel any pending timer, sleep out any remaining throttle
    window, and retry transient 429/503 failures with backoff before raising.

    Args:
      payload: JSON-serializable object to persist.
      terminal: Whether this write is the final state transition.

    Returns:
      True if the payload was written immediately, or False if coalesced or a
      non-terminal write failed.
    """
    with self._lock:
      now = self._clock()
      if not terminal:
        if self._last_write_ts is not None and self.min_interval_sec > 0:
          elapsed = now - self._last_write_ts
          if elapsed + 1e-6 < self.min_interval_sec:
            self._pending = payload
            if self._timer is None:
              remaining = max(0.0, self.min_interval_sec - elapsed)
              self._timer = self._timer_factory(remaining, self.flush_pending)
            return False
        self._cancel_timer_locked()
        self._pending = None
        return self._write_non_terminal_locked(payload)

      self._cancel_timer_locked()
      self._pending = None
      if self._last_write_ts is not None and self.min_interval_sec > 0:
        remaining = self.min_interval_sec - (now - self._last_write_ts)
        if remaining > 1e-6:
          self._sleep(remaining)

      max_attempts = len(self._terminal_backoff) + 1
      for attempt in range(max_attempts):
        try:
          self.store.write_json(self.rel_path, payload)
          self._last_write_ts = self._clock()
          return True
        except Exception as exc:
          if attempt < len(self._terminal_backoff) and _is_retryable_gcs_error(
              exc
          ):
            self._sleep(self._terminal_backoff[attempt])
            continue
          raise
      return False
