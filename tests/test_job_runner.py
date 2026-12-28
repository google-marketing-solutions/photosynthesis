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
"""Unit tests for ProgressReporter throttling, retries, and dispatch races."""

from collections.abc import Callable
import logging
import sys
import types
from typing import Any
from unittest import mock

from backend import job_runner
from backend.job_runner import _extract_batch_console_urls
from backend.job_runner import execute_action
from backend.job_runner import JobDispatcher
from backend.job_runner import ProgressReporter
from photosynthesis.gcs_store import GcsRunStore
from photosynthesis.models import CatalogItem
from photosynthesis.models import MODEL_FLASH_LITE
from photosynthesis.prompts import get_default_prompt_config
from photosynthesis.prompts import save_prompt_config
from PIL import Image
import pytest
from tests.test_vertex_runner import FakeBucket
from tests.test_vertex_runner import FakeVertexClient


def test_progress_reporter_throttling_and_immediate_flushes():
  """Verifies ProgressReporter throttles bursts and flushes trailing edges."""
  bucket = FakeBucket("test-stage-bucket")
  store = GcsRunStore(bucket=bucket, prefix="photosynthesis/runs/run-throttle")
  write_times: list[float] = []
  orig_write = store.write_json
  now_val = [100.0]
  sleeps: list[float] = []
  scheduled_timers: list[tuple[float, Callable[[], None], list[bool]]] = []

  def _fake_sleep(sec: float) -> None:
    sleeps.append(sec)
    now_val[0] += sec

  def _fake_timer(delay: float, callback: Callable[[], None]) -> Any:
    cancelled = [False]
    scheduled_timers.append((delay, callback, cancelled))

    class _FakeTimer:

      def cancel(self) -> None:
        cancelled[0] = True

    return _FakeTimer()

  def _counting_write(rel_path: str, payload: Any) -> str:
    write_times.append(now_val[0])
    return orig_write(rel_path, payload)

  store.write_json = _counting_write  # type: ignore[method-assign]

  reporter = ProgressReporter(
      store=store,
      step="probe",
      throttle_sec=1.2,
      clock=lambda: now_val[0],
      sleep_fn=_fake_sleep,
      timer_factory=_fake_timer,
  )

  # First update flushes immediately.
  first = reporter.update("probing", "Probing (1/10)...", current=1, total=10)
  assert first is not None
  assert len(write_times) == 1
  started_at = first["started_at"]
  assert first["job_type"] == "probe"
  assert first["action"] == "probe"
  assert first["step"] == "probe"
  assert first["percent"] == 10

  # Burst of 9 forced and cross-phase updates within <1.2s produces ZERO extra
  # immediate writes and schedules exactly ONE trailing-edge timer.
  for i in range(2, 11):
    now_val[0] += 0.05
    skipped = reporter.emit({
        "phase": "staging_sources" if i == 5 else "probing",
        "message": f"Probing ({i}/10)...",
        "current": i,
        "total": 10,
        "force": True,
    })
    assert skipped is None
  assert len(write_times) == 1
  assert len(scheduled_timers) == 1
  timer_delay, timer_cb, timer_cancelled = scheduled_timers[0]
  assert not timer_cancelled[0]
  assert abs(timer_delay - 1.15) < 1e-6

  # Silence follows until the trailing timer fires at t=101.2s: latest pending
  # snapshot ("Probing (10/10)...") is flushed automatically with <=1 write/win.
  now_val[0] = 101.2
  timer_cb()
  assert len(write_times) == 2
  flushed_disk = store.read_json("state/worker_status.json")
  assert flushed_disk["message"] == "Probing (10/10)..."
  assert flushed_disk["current"] == 10
  assert flushed_disk["started_at"] == started_at

  # Terminal complete() inside the throttle window cancels pending timer,
  # sleeps out the remainder, then writes.
  now_val[0] += 0.2
  done = reporter.complete("Finished all tasks.")
  assert done["status"] == "completed"
  assert done["phase"] == "completed"
  assert done["percent"] == 100
  assert done["started_at"] == started_at
  assert len(write_times) == 3
  assert len(sleeps) == 1
  assert abs(sleeps[0] - 1.0) < 1e-6


def test_progress_reporter_non_terminal_errors_swallowed_and_terminal_retries():
  """Verifies non-terminal write errors log only and terminal writes retry."""

  class _FakeTooManyRequestsError(Exception):
    code = 429

  bucket = FakeBucket("test-stage-bucket")
  store = GcsRunStore(bucket=bucket, prefix="photosynthesis/runs/run-retry")
  now_val = [50.0]
  sleeps: list[float] = []

  def _fake_sleep(sec: float) -> None:
    sleeps.append(sec)
    now_val[0] += sec

  attempts = [0]
  orig_write = store.write_json

  def _flaky_write(rel_path: str, payload: Any) -> str:
    attempts[0] += 1
    # Fail first non-terminal write and first two terminal writes with HTTP 429.
    if attempts[0] in (1, 2, 3):
      raise _FakeTooManyRequestsError("rate limit exceeded")
    return orig_write(rel_path, payload)

  store.write_json = _flaky_write  # type: ignore[method-assign]

  reporter = ProgressReporter(
      store=store,
      step="pilot_upscale",
      throttle_sec=1.2,
      clock=lambda: now_val[0],
      sleep_fn=_fake_sleep,
  )

  # Non-terminal 429 must NOT raise.
  res = reporter.update("pilot_upscale", "Upscaling 1/5...", current=1, total=5)
  assert res is None
  assert attempts[0] == 1

  # Terminal complete() retries transient 429s with backoff (1.0s, 2.0s) and
  # succeeds on attempt 3.
  now_val[0] += 1.5
  done = reporter.complete("Pilot finished.")
  assert done["status"] == "completed"
  assert attempts[0] == 4
  assert sleeps == [1.0, 2.0]

  # Non-retryable error containing "503" in object path text is NOT retried.
  sleeps.clear()
  non_retry_attempts = [0]

  def _non_retryable(rel_path: str, payload: Any) -> str:
    del rel_path, payload
    non_retry_attempts[0] += 1
    raise ValueError("Invalid object name item_503.json")

  store.write_json = _non_retryable  # type: ignore[method-assign]
  now_val[0] += 2.0
  with pytest.raises(ValueError, match="Invalid object name"):
    reporter.fail("boom")
  assert non_retry_attempts[0] == 1
  assert not sleeps


def test_progress_reporter_writes_step_status_even_if_global_write_fails():
  """Verifies terminal step writer still flushes if global writer raises."""
  bucket = FakeBucket("test-stage-bucket")
  store = GcsRunStore(bucket=bucket, prefix="photosynthesis/runs/run-dual")
  orig_write = store.write_json

  def _fail_global(rel_path: str, payload: Any) -> str:
    if rel_path == "state/worker_status.json":
      raise RuntimeError("global write error")
    return orig_write(rel_path, payload)

  store.write_json = _fail_global  # type: ignore[method-assign]
  reporter = ProgressReporter(
      store=store, step="submit_upscale", throttle_sec=0.0
  )
  with pytest.raises(RuntimeError, match="global write error"):
    reporter.complete("Batch submitted.")
  step_state = store.read_json("state/batch_status_upscale.json")
  assert step_state is not None
  assert step_state["status"] == "completed"


def test_cloud_run_dispatch_writes_queued_before_run_job_and_no_clobber(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
  """Verifies Cloud Run dispatch never overwrites an already-completed worker."""
  bucket = FakeBucket("test-stage-bucket")
  store = GcsRunStore(bucket=bucket, prefix="photosynthesis/runs/run-crj")
  seen_pre_status: list[str] = []

  class _FakeRunV2:
    """Minimal stand-in for google.cloud.run_v2."""

    class EnvVar:
      """Fake Cloud Run EnvVar container."""

      def __init__(self, name: str, value: str):
        self.name = name
        self.value = value

    class RunJobRequest:
      """Fake Cloud Run RunJobRequest."""

      class Overrides:
        """Fake RunJobRequest overrides container."""

        class ContainerOverride:
          """Fake container env override."""

          def __init__(self, env: Any):
            self.env = env

        def __init__(self, container_overrides: Any):
          self.container_overrides = container_overrides

      def __init__(self, name: str, overrides: Any):
        self.name = name
        self.overrides = overrides

    class JobsClient:
      """Fake Cloud Run JobsClient."""

      def run_job(self, request: Any) -> Any:
        """Records pre-RPC queued state and simulates a fast completion."""
        del request
        # Initial queued state must already exist before run_job starts.
        pre = store.read_json("state/batch_status_upscale.json")
        seen_pre_status.append(str((pre or {}).get("status") or ""))
        # Simulate a fast container finishing before run_job RPC returns.
        store.write_json(
            "state/batch_status_upscale.json",
            {
                "step": "submit_upscale",
                "status": "completed",
                "phase": "completed",
            },
        )
        return types.SimpleNamespace(
            metadata=types.SimpleNamespace(
                name=(
                    "projects/test-proj/locations/us-central1/jobs/"
                    "photosynthesis-worker/executions/exec-fast-1"
                )
            )
        )

  fake_cloud = types.ModuleType("google.cloud")
  fake_cloud.run_v2 = _FakeRunV2  # type: ignore[attr-defined]
  monkeypatch.setitem(sys.modules, "google.cloud.run_v2", _FakeRunV2)
  monkeypatch.setattr(
      sys.modules.get("google.cloud", fake_cloud),
      "run_v2",
      _FakeRunV2,
      raising=False,
  )

  dispatcher = JobDispatcher(
      project="test-proj",
      region="us-central1",
      cloud_run_job_name="photosynthesis-worker",
      enable_cloud_run_jobs=True,
  )
  res = dispatcher.dispatch(
      action="submit_upscale",
      run_id="run-crj",
      store=store,
      payload={},
      sync=False,
  )
  assert seen_pre_status == ["queued"]
  assert "exec-fast-1" in res["console_url"]
  # Post-RPC update must NOT overwrite the worker's "completed" status back to
  # "queued".
  final_step = store.read_json("state/batch_status_upscale.json")
  assert final_step["status"] == "completed"


def _install_fake_run_v2(
    monkeypatch: pytest.MonkeyPatch,
    run_job_fn: Callable[[Any], Any],
) -> None:
  """Installs a fake google.cloud.run_v2 module delegating run_job calls."""

  class _FakeRunV2:
    """Minimal stand-in for google.cloud.run_v2."""

    class EnvVar:
      """Fake Cloud Run EnvVar container."""

      def __init__(self, name: str, value: str):
        self.name = name
        self.value = value

    class RunJobRequest:
      """Fake Cloud Run RunJobRequest."""

      class Overrides:
        """Fake RunJobRequest overrides container."""

        class ContainerOverride:
          """Fake container env override."""

          def __init__(self, env: Any):
            self.env = env

        def __init__(self, container_overrides: Any):
          self.container_overrides = container_overrides

      def __init__(self, name: str, overrides: Any):
        self.name = name
        self.overrides = overrides

    class JobsClient:
      """Fake Cloud Run JobsClient."""

      def run_job(self, request: Any) -> Any:
        return run_job_fn(request)

  if "google.cloud" not in sys.modules:
    monkeypatch.setitem(
        sys.modules, "google.cloud", types.ModuleType("google.cloud")
    )
  monkeypatch.setitem(sys.modules, "google.cloud.run_v2", _FakeRunV2)
  monkeypatch.setattr(
      sys.modules["google.cloud"], "run_v2", _FakeRunV2, raising=False
  )


@pytest.mark.parametrize(
    ("action", "expected_paths", "absent_paths"),
    [
        (
            "probe",
            ("state/worker_status.json",),
            (
                "state/batch_status_upscale.json",
                "state/batch_status_generate.json",
            ),
        ),
        (
            "submit_upscale",
            ("state/worker_status.json", "state/batch_status_upscale.json"),
            ("state/batch_status_generate.json",),
        ),
    ],
)
def test_cloud_run_dispatch_exception_rolls_back_queued_status(
    monkeypatch: pytest.MonkeyPatch,
    action: str,
    expected_paths: tuple[str, ...],
    absent_paths: tuple[str, ...],
) -> None:
  """Verifies dispatch failures roll back matching queued files to failed."""
  bucket = FakeBucket("test-stage-bucket")
  store = GcsRunStore(bucket=bucket, prefix="photosynthesis/runs/run-crj-fail")
  pre_started_at: dict[str, str] = {}
  long_error = f"Cloud Run dispatch failed: {'x' * 350}"

  def _failing_run_job(request: Any) -> Any:
    del request
    for path in expected_paths:
      pre = store.read_json(path)
      assert pre is not None
      assert pre["status"] == "queued"
      pre_started_at[path] = str(pre["started_at"])
    raise RuntimeError(long_error)

  _install_fake_run_v2(monkeypatch, _failing_run_job)
  dispatcher = JobDispatcher(
      project="test-proj",
      region="us-central1",
      cloud_run_job_name="photosynthesis-worker",
      enable_cloud_run_jobs=True,
  )

  with pytest.raises(RuntimeError, match="Cloud Run dispatch failed:"):
    dispatcher.dispatch(
        action=action,
        run_id="run-crj-fail",
        store=store,
        payload={},
        sync=False,
    )

  expected_console_url = (
      "https://console.cloud.google.com/run/jobs/details/"
      "us-central1/photosynthesis-worker/executions?project=test-proj"
  )
  expected_job = (
      "projects/test-proj/locations/us-central1/jobs/photosynthesis-worker"
  )
  for path in expected_paths:
    saved = store.read_json(path)
    assert saved is not None
    assert saved["action"] == action
    assert saved["job_type"] == action
    assert saved["step"] == action
    assert saved["status"] == "failed"
    assert saved["phase"] == "failed"
    assert saved["message"] == "Failed to dispatch Cloud Run Job."
    assert saved["error"] == long_error[:300]
    assert len(saved["error"]) == 300
    assert saved["started_at"] == pre_started_at[path]
    assert saved["updated_at"]
    assert saved["console_url"] == expected_console_url
    assert saved["detail"] == {
        "mode": "cloud_run_job",
        "job": expected_job,
        "execution": "",
    }
    assert saved["current"] == 0
    assert saved["total"] == 0
    assert saved["percent"] is None
    assert saved["current_item"] is None
    assert isinstance(saved["batch_console_urls"], list)
    assert not saved["batch_console_urls"]

  for absent_path in absent_paths:
    assert not store.exists(absent_path)


@pytest.mark.parametrize("progressed_status", ["running", "completed"])
def test_cloud_run_dispatch_exception_no_clobber_progressed_worker(
    monkeypatch: pytest.MonkeyPatch,
    progressed_status: str,
) -> None:
  """Verifies rollback does not overwrite running or completed worker state."""
  bucket = FakeBucket("test-stage-bucket")
  store = GcsRunStore(bucket=bucket, prefix="photosynthesis/runs/run-crj-fast")
  status_paths = (
      "state/worker_status.json",
      "state/batch_status_upscale.json",
  )

  def _timeout_after_worker_progress(request: Any) -> Any:
    del request
    pre = store.read_json("state/worker_status.json")
    assert pre is not None
    progressed_payload = {
        "step": "submit_upscale",
        "status": progressed_status,
        "phase": progressed_status,
        "started_at": pre["started_at"],
        "message": f"Worker already {progressed_status}.",
    }
    for path in status_paths:
      store.write_json(path, progressed_payload)
    raise TimeoutError("client RPC deadline exceeded")

  _install_fake_run_v2(monkeypatch, _timeout_after_worker_progress)
  dispatcher = JobDispatcher(
      project="test-proj",
      region="us-central1",
      cloud_run_job_name="photosynthesis-worker",
      enable_cloud_run_jobs=True,
  )

  with pytest.raises(TimeoutError, match="client RPC deadline exceeded"):
    dispatcher.dispatch(
        action="submit_upscale",
        run_id="run-crj-fast",
        store=store,
        payload={},
        sync=False,
    )

  for path in status_paths:
    saved = store.read_json(path)
    assert saved is not None
    assert saved["status"] == progressed_status
    assert saved["phase"] == progressed_status
    assert saved["message"] == f"Worker already {progressed_status}."


def test_cloud_run_dispatch_rollback_preserves_sibling_global_status(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
  """Verifies failed batch step rollback never clobbers a sibling step."""
  bucket = FakeBucket("test-stage-bucket")
  store = GcsRunStore(
      bucket=bucket, prefix="photosynthesis/runs/run-crj-sibling"
  )
  sibling_payload: dict[str, Any] = {}
  upscale_started_at: list[str] = []

  def _sibling_takes_global_then_fail(request: Any) -> Any:
    del request
    pre = store.read_json("state/batch_status_upscale.json")
    assert pre is not None
    upscale_started_at.append(str(pre["started_at"]))
    # Even if started_at collides, step ownership differs on worker_status.json.
    sibling_payload.update({
        "action": "submit_generate",
        "job_type": "submit_generate",
        "step": "submit_generate",
        "status": "queued",
        "phase": "starting",
        "started_at": pre["started_at"],
        "message": "Queued Cloud Run Job worker for submit generate...",
    })
    store.write_json("state/worker_status.json", sibling_payload)
    raise RuntimeError("upscale job quota exceeded")

  _install_fake_run_v2(monkeypatch, _sibling_takes_global_then_fail)
  dispatcher = JobDispatcher(
      project="test-proj",
      region="us-central1",
      cloud_run_job_name="photosynthesis-worker",
      enable_cloud_run_jobs=True,
  )

  with pytest.raises(RuntimeError, match="upscale job quota exceeded"):
    dispatcher.dispatch(
        action="submit_upscale",
        run_id="run-crj-sibling",
        store=store,
        payload={},
        sync=False,
    )

  assert store.read_json("state/worker_status.json") == sibling_payload
  step_saved = store.read_json("state/batch_status_upscale.json")
  assert step_saved is not None
  assert step_saved["step"] == "submit_upscale"
  assert step_saved["status"] == "failed"
  assert step_saved["phase"] == "failed"
  assert step_saved["error"] == "upscale job quota exceeded"
  assert step_saved["started_at"] == upscale_started_at[0]


def test_cloud_run_dispatch_rollback_skips_newer_queued_dispatch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
  """Verifies rollback skips a newer queued dispatch for the same step."""
  bucket = FakeBucket("test-stage-bucket")
  store = GcsRunStore(bucket=bucket, prefix="photosynthesis/runs/run-crj-newer")
  newer_payload = {
      "action": "probe",
      "job_type": "probe",
      "step": "probe",
      "status": "queued",
      "phase": "starting",
      "started_at": "2099-01-01T00:00:00+00:00",
      "message": "Newer queued probe dispatch.",
  }

  def _newer_dispatch_replaces_status_then_fail(request: Any) -> Any:
    del request
    store.write_json("state/worker_status.json", newer_payload)
    raise RuntimeError("stale dispatch RPC timed out")

  _install_fake_run_v2(monkeypatch, _newer_dispatch_replaces_status_then_fail)
  dispatcher = JobDispatcher(
      project="test-proj",
      region="us-central1",
      cloud_run_job_name="photosynthesis-worker",
      enable_cloud_run_jobs=True,
  )

  with pytest.raises(RuntimeError, match="stale dispatch RPC timed out"):
    dispatcher.dispatch(
        action="probe",
        run_id="run-crj-newer",
        store=store,
        payload={},
        sync=False,
    )

  assert store.read_json("state/worker_status.json") == newer_payload


def test_cloud_run_dispatch_rollback_gcs_error_logged_without_masking(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
  """Verifies secondary GCS rollback failure logs warning and keeps origin."""
  bucket = FakeBucket("test-stage-bucket")
  store = GcsRunStore(
      bucket=bucket, prefix="photosynthesis/runs/run-crj-gcs-err"
  )
  orig_write = store.write_json_if_generation_match

  def _fail_global_rollback_then_raise(request: Any) -> Any:
    del request

    def _flaky_write(rel_path: str, payload: Any, generation: int) -> bool:
      if rel_path == "state/worker_status.json":
        raise OSError("secondary GCS 503 during rollback")
      return orig_write(rel_path, payload, generation=generation)

    monkeypatch.setattr(store, "write_json_if_generation_match", _flaky_write)
    raise RuntimeError("primary run_job failure")

  _install_fake_run_v2(monkeypatch, _fail_global_rollback_then_raise)
  dispatcher = JobDispatcher(
      project="test-proj",
      region="us-central1",
      cloud_run_job_name="photosynthesis-worker",
      enable_cloud_run_jobs=True,
  )

  with caplog.at_level(logging.WARNING, logger=job_runner.logger.name):
    with pytest.raises(RuntimeError, match="primary run_job failure"):
      dispatcher.dispatch(
          action="submit_upscale",
          run_id="run-crj-gcs-err",
          store=store,
          payload={},
          sync=False,
      )

  assert any(
      "state/worker_status.json" in record.getMessage()
      and "submit_upscale" in record.getMessage()
      for record in caplog.records
  )
  # The global write failure did not block rolling back the per-step file.
  step_saved = store.read_json("state/batch_status_upscale.json")
  assert step_saved is not None
  assert step_saved["status"] == "failed"
  assert step_saved["error"] == "primary run_job failure"


def test_cloud_run_dispatch_rollback_skips_clobber_on_concurrent_update(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
  """Verifies TOCTOU update between rollback read and write is preserved."""
  bucket = FakeBucket("test-stage-bucket")
  store = GcsRunStore(
      bucket=bucket, prefix="photosynthesis/runs/run-crj-toctou"
  )
  orig_read = store.read_json_with_generation
  concurrent_worker_payload: dict[str, Any] = {}

  def _timeout_with_concurrent_progress_during_rollback(request: Any) -> Any:
    del request

    def _racy_read(
        rel_path: str, default: Any = None
    ) -> tuple[Any, int | None]:
      state, generation = orig_read(rel_path, default=default)
      if rel_path == "state/worker_status.json" and isinstance(state, dict):
        # Simulate worker advancing state after rollback read but before write.
        concurrent_worker_payload.update({
            "action": "submit_upscale",
            "job_type": "submit_upscale",
            "step": "submit_upscale",
            "status": "running",
            "phase": "staging_sources",
            "started_at": state["started_at"],
            "message": "Worker started concurrently.",
        })
        store.write_json(rel_path, concurrent_worker_payload)
      return state, generation

    monkeypatch.setattr(store, "read_json_with_generation", _racy_read)
    raise TimeoutError("client RPC deadline exceeded")

  _install_fake_run_v2(
      monkeypatch, _timeout_with_concurrent_progress_during_rollback
  )
  dispatcher = JobDispatcher(
      project="test-proj",
      region="us-central1",
      cloud_run_job_name="photosynthesis-worker",
      enable_cloud_run_jobs=True,
  )

  with caplog.at_level(logging.WARNING, logger=job_runner.logger.name):
    with pytest.raises(TimeoutError, match="client RPC deadline exceeded"):
      dispatcher.dispatch(
          action="submit_upscale",
          run_id="run-crj-toctou",
          store=store,
          payload={},
          sync=False,
      )

  # Global status advanced concurrently and must not be clobbered or warn.
  assert store.read_json("state/worker_status.json") == (
      concurrent_worker_payload
  )
  assert not caplog.records
  # Unmodified per-step file is still rolled back to failed.
  step_saved = store.read_json("state/batch_status_upscale.json")
  assert step_saved is not None
  assert step_saved["status"] == "failed"
  assert step_saved["error"] == "client RPC deadline exceeded"


def test_extract_batch_console_urls_preserves_shard_zero_and_builds_links():
  """Verifies _extract_batch_console_urls handles shard 0 and URL fallbacks."""
  assert not _extract_batch_console_urls({}, "proj-x")
  result = {
      "state": {
          "jobs": [
              {
                  "shard": 0,
                  "job_name": (
                      "projects/111/locations/global/batchPredictionJobs/500"
                  ),
              },
              {
                  "job_name": (
                      "projects/111/locations/us-central1/"
                      "batchPredictionJobs/501"
                  ),
                  "console_url": (
                      "https://console.cloud.google.com/vertex-ai/locations/"
                      "us-central1/batch-predictions/501?project=proj-x"
                  ),
              },
          ]
      }
  }
  entries = _extract_batch_console_urls(result, "proj-x")
  assert len(entries) == 2
  assert entries[0]["shard"] == 0
  assert entries[0]["console_url"] == (
      "https://console.cloud.google.com/vertex-ai/locations/global/"
      "batch-predictions/500?project=proj-x"
  )
  assert entries[1]["shard"] == 2
  assert entries[1]["console_url"].endswith(
      "batch-predictions/501?project=proj-x"
  )


def test_execute_action_inherits_prior_status_and_cloud_run_execution_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
  """Verifies execute_action inherits started_at and CLOUD_RUN_EXECUTION URL."""
  bucket = FakeBucket("test-stage-bucket")
  store = GcsRunStore(bucket=bucket, prefix="photosynthesis/runs/run-inherit")
  store.write_json("state/run_meta.json", {"target_w": 1500, "target_h": 1500})
  store.write_json(
      "state/catalog.json",
      [
          CatalogItem(
              id="SKU1", title="Item", image_link="https://ex.com/1.jpg"
          ).to_dict()
      ],
  )
  queued_started_at = "2026-11-28T01:00:00+00:00"
  store.write_json(
      "state/worker_status.json",
      {
          "step": "probe",
          "status": "queued",
          "started_at": queued_started_at,
          "console_url": (
              "https://console.cloud.google.com/run/jobs/details/"
              "us-central1/photosynthesis-worker/executions?project=test-proj"
          ),
      },
  )
  monkeypatch.setenv("CLOUD_RUN_EXECUTION", "photosynthesis-worker-xyz99")
  monkeypatch.setenv("GCP_REGION", "us-central1")
  monkeypatch.setenv("CLOUD_RUN_JOB", "photosynthesis-worker")
  with mock.patch.object(
      job_runner,
      "probe_urls_concurrent",
      autospec=True,
      side_effect=lambda urls, existing_cache=None, check_dns=True, progress_cb=None: {
          u: [1000, 1000] for u in urls
      },
  ):
    execute_action(
        action="probe",
        store=store,
        project="test-proj",
        check_dns=False,
        throttle_sec=0.0,
    )
  saved = store.read_json("state/worker_status.json")
  assert saved is not None
  assert saved["status"] == "completed"
  assert saved["started_at"] == queued_started_at
  assert saved["console_url"] == (
      "https://console.cloud.google.com/run/jobs/executions/details/"
      "us-central1/photosynthesis-worker-xyz99/tasks?project=test-proj"
  )


def test_execute_action_loads_global_prompt_config_from_root_store(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
  """Verifies Cloud Run Job workers read root config/prompt_profiles.json."""
  bucket = FakeBucket("test-stage-bucket")
  root_store = GcsRunStore(bucket=bucket, prefix="photosynthesis")
  run_store = GcsRunStore(
      bucket=bucket, prefix="photosynthesis/runs/run-global-prompts"
  )

  # Save a global custom upscale prompt + custom category at root GCS.
  cfg = get_default_prompt_config()
  cfg["upscale_prompt"] = "GLOBAL_WORKER_UPSCALE_PROMPT_V9"
  save_prompt_config(root_store, cfg)

  run_store.write_json(
      "state/run_meta.json",
      {
          "target_w": 1500,
          "target_h": 1500,
          "fit_mode": "pad",
          "upscale_model": MODEL_FLASH_LITE,
          "generation_model": MODEL_FLASH_LITE,
      },
  )
  run_store.write_json(
      "state/catalog.json",
      [
          CatalogItem(
              id="SKU-CRJ",
              title="Test Mug",
              image_link="https://cdn.example.com/mug.jpg",
              src_dims=[500, 500],
              needs_upscale=True,
          ).to_dict()
      ],
  )

  seen_prompts: list[str] = []
  vertex = FakeVertexClient()
  orig_gen = vertex.models.generate_content

  def _spy_gen(model: str, contents, config=None):
    if isinstance(contents, list) and len(contents) >= 2:
      seen_prompts.append(str(contents[1]))
    return orig_gen(model, contents, config)

  vertex.models.generate_content = _spy_gen
  dummy_img = Image.new("RGB", (500, 500), (240, 240, 240))
  monkeypatch.setattr(
      "photosynthesis.vertex_runner.download_pil_rgb",
      lambda url, sess, check_dns=True: dummy_img,
  )

  execute_action(
      action="pilot_upscale",
      store=run_store,
      project="test-proj",
      payload={"count": 1},
      vertex_client=vertex,
      check_dns=False,
      throttle_sec=0.0,
  )
  assert seen_prompts == ["GLOBAL_WORKER_UPSCALE_PROMPT_V9"]


def test_probe_and_generation_workers_reroute_against_latest_global_prompts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
  """Verifies mid-probe and cross-run global custom categories are applied."""
  bucket = FakeBucket("test-stage-bucket")
  root_store = GcsRunStore(bucket=bucket, prefix="photosynthesis")
  root_store.write_json(
      "cache/gpc_taxonomy.json",
      {
          "499676": (
              "Food, Beverages & Tobacco > Beverages > Alcoholic Beverages >"
              " Wine"
          )
      },
  )
  run_store = GcsRunStore(
      bucket=bucket, prefix="photosynthesis/runs/run-mid-probe"
  )
  run_store.write_json(
      "state/run_meta.json",
      {
          "target_w": 1500,
          "target_h": 1500,
          "fit_mode": "pad",
          "upscale_model": MODEL_FLASH_LITE,
          "generation_model": MODEL_FLASH_LITE,
      },
  )
  # Item originally routed to packaged_cpg_beauty before custom rule existed.
  run_store.write_json(
      "state/catalog.json",
      [
          CatalogItem(
              id="SKU-WINE",
              title="Cabernet Sauvignon",
              image_link="https://cdn.example.com/wine.jpg",
              gpc_raw="499676",
              gpc_resolved=(
                  "Food, Beverages & Tobacco > Beverages > Alcoholic Beverages"
                  " > Wine"
              ),
              prompt_profile="packaged_cpg_beauty",
          ).to_dict()
      ],
  )

  # Simulate a user adding a custom "Wine" category WHILE probing is running.
  def _probe_and_edit_prompts(
      urls, existing_cache=None, check_dns=True, progress_cb=None
  ):
    del existing_cache, check_dns, progress_cb
    cfg = get_default_prompt_config()
    cfg["categories"].insert(
        0,
        {
            "key": "wine_bottles",
            "label": "Wine Bottles",
            "keywords": ["499676"],
            "lifestyle": "MID_PROBE_WINE_LIFESTYLE {category_context}",
            "additional": ["MID_PROBE_WINE_STUDIO {category_context}"],
        },
    )
    save_prompt_config(root_store, cfg)
    return {u: [800, 800] for u in urls}

  with mock.patch.object(
      job_runner,
      "probe_urls_concurrent",
      autospec=True,
      side_effect=_probe_and_edit_prompts,
  ):
    execute_action(
        action="probe",
        store=run_store,
        project="test-proj",
        check_dns=False,
        throttle_sec=0.0,
    )

  # Probe picked up the mid-probe custom category in both catalog.json and gaps.
  saved_meta = run_store.read_json("state/run_meta.json")
  assert saved_meta["gaps"]["profile_distribution"] == [
      {"profile": "wine_bottles", "label": "Wine Bottles", "count": 1}
  ]
  saved_cat = run_store.read_json("state/catalog.json")
  assert saved_cat[0]["prompt_profile"] == "wine_bottles"

  # Now add an even newer custom category AFTER probing without calling
  # POST /api/prompts with this run_id, and verify pilot_generate re-routes!
  cfg2 = get_default_prompt_config()
  cfg2["categories"].insert(
      0,
      {
          "key": "fine_wine",
          "label": "Fine Wine",
          "keywords": ["499676"],
          "lifestyle": "CROSS_RUN_FINE_WINE_LIFESTYLE {category_context}",
          "additional": ["CROSS_RUN_FINE_WINE_STUDIO {category_context}"],
      },
  )
  save_prompt_config(root_store, cfg2)

  seen_prompts: list[str] = []
  vertex = FakeVertexClient()
  orig_gen = vertex.models.generate_content

  def _spy_gen(model: str, contents, config=None):
    if isinstance(contents, list) and len(contents) >= 2:
      seen_prompts.append(str(contents[1]))
    return orig_gen(model, contents, config)

  vertex.models.generate_content = _spy_gen
  dummy_img = Image.new("RGB", (800, 800), (240, 240, 240))
  monkeypatch.setattr(
      "photosynthesis.vertex_runner.download_pil_rgb",
      lambda url, sess, check_dns=True: dummy_img,
  )

  execute_action(
      action="pilot_generate",
      store=run_store,
      project="test-proj",
      payload={"count": 1},
      vertex_client=vertex,
      check_dns=False,
      throttle_sec=0.0,
  )
  assert any("CROSS_RUN_FINE_WINE_LIFESTYLE" in p for p in seen_prompts)
  assert any("CROSS_RUN_FINE_WINE_STUDIO" in p for p in seen_prompts)
