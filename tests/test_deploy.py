# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
"""Static validation tests for the GCP deployment script."""

import pathlib

DEPLOY_SCRIPT_PATH = (
    pathlib.Path(__file__).resolve().parent.parent / 'deploy.sh'
)


def test_deploy_script_uses_dedicated_regional_cloud_build_sa():
  """Ensures deploy.sh uses a dedicated regional Cloud Build service account."""
  deploy_script = DEPLOY_SCRIPT_PATH.read_text(encoding='utf-8')
  assert 'BUILD_SA_ID="photosynthesis-builder"' in deploy_script
  assert (
      '--service-account="projects/${PROJECT_ID}/serviceAccounts/${BUILD_SA_EMAIL}"'
      in deploy_script
  )
  assert '--region="${REGION}"' in deploy_script
  assert (
      '--gcs-source-staging-dir="gs://${BUCKET_NAME}/cloudbuild-source"'
      in deploy_script
  )
  assert '--gcs-log-dir="gs://${BUCKET_NAME}/cloudbuild-logs"' in deploy_script
  assert '--role="roles/artifactregistry.writer"' in deploy_script
  assert 'roles/storage.legacyBucketReader' in deploy_script
