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

import concurrent.futures as cf
import datetime
import io
import json
import logging
import posixpath
import threading
from typing import Any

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
  ):
    self.bucket = bucket
    self.bucket_name: str = bucket.name
    self.prefix: str = prefix.strip("/")
    self.gcs_client = gcs_client
    self.credentials = credentials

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
    )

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
  ) -> set[str]:
    """Returns task_keys already saved as ok with matching model/size/fit."""
    rel_path = f"results/{validate_rel_path(step_tag)}_results.jsonl"
    reusable: set[str] = set()
    for rec in self.read_jsonl(rel_path):
      if (
          rec.get("status") == "ok"
          and rec.get("model") == model_name
          and int(rec.get("target_w") or 0) == int(target_w)
          and int(rec.get("target_h") or 0) == int(target_h)
          and rec.get("fit_mode") == fit_mode
          and str(rec.get("gcs_path") or "").startswith("gs://")
      ):
        reusable.add(str(rec["task_key"]))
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
  ) -> tuple[dict[str, str], dict[str, str]]:
    """Downloads unique source URLs and stages them as JPEGs in GCS."""
    unique_urls = sorted({u for u in urls if u})
    existing = set(self.list_rel_paths("src_images"))
    url_to_gcs: dict[str, str] = {}
    to_upload: list[tuple[str, str]] = []

    for url in unique_urls:
      rel = f"src_images/{short_sha(url, 24)}.jpg"
      url_to_gcs[url] = self.gcs_uri(rel)
      if rel not in existing:
        to_upload.append((url, rel))

    failed: dict[str, str] = {}
    if not to_upload:
      return url_to_gcs, failed

    sess = make_http_session(pool_size=max_workers + 8)
    lock = threading.Lock()

    def _upload_one(pair: tuple[str, str]) -> None:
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

    with cf.ThreadPoolExecutor(max_workers=max_workers) as executor:
      list(executor.map(_upload_one, to_upload))

    for bad_url in failed:
      url_to_gcs.pop(bad_url, None)
    return url_to_gcs, failed

  def check_vertex_service_agent_iam(
      self, project_number: str | None = None
  ) -> dict[str, Any]:
    """Checks whether the Vertex AI Service Agent can access this bucket."""
    if not project_number:
      return {
          "checked": False,
          "ok": True,
          "message": (
              "Project number not supplied; skipped Vertex AI Service Agent"
              " bucket IAM check."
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
                  f"Vertex AI Service Agent has {binding.get('role')} on"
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
              f"Vertex AI Service Agent ({agent_member}) is missing"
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
