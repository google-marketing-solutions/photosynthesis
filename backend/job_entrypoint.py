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
"""Container entrypoint for Cloud Run Job background executions."""

import json
import logging
import os
import sys

from backend.job_runner import execute_action
from photosynthesis.gcs_store import GcsRunStore

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


def main() -> int:
  """Executes the action requested via Cloud Run Job environment overrides."""
  action = os.environ.get("JOB_ACTION", "").strip()
  run_id = os.environ.get("RUN_ID", "").strip()
  project = os.environ.get("GCP_PROJECT_ID", "").strip()
  bucket_spec = os.environ.get("GCS_STAGING_BUCKET", "").strip()
  raw_payload = os.environ.get("JOB_PAYLOAD_JSON", "{}").strip() or "{}"

  if not action or not run_id or not bucket_spec:
    logger.error(
        "Missing required env vars (JOB_ACTION, RUN_ID, GCS_STAGING_BUCKET)."
    )
    return 1

  try:
    payload = json.loads(raw_payload)
    store = GcsRunStore.from_bucket_spec(
        bucket_spec, run_id=run_id, project=project or None
    )
    logger.info("Starting Cloud Run Job action=%s run_id=%s", action, run_id)
    result = execute_action(
        action=action, store=store, project=project, payload=payload
    )
    logger.info(
        "Completed Cloud Run Job action=%s run_id=%s keys=%s",
        action,
        run_id,
        list(result.keys()),
    )
    return 0
  except Exception:
    logger.exception(
        "Cloud Run Job failed for action=%s run_id=%s", action, run_id
    )
    return 1


if __name__ == "__main__":
  sys.exit(main())
