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
"""Static validation tests for GCP deployment and build supply-chain hygiene."""

import json
import pathlib
import re

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
DEPLOY_SCRIPT_PATH = REPO_ROOT / 'deploy.sh'
DOCKERFILE_PATH = REPO_ROOT / 'Dockerfile'
REQUIREMENTS_IN_PATH = REPO_ROOT / 'requirements.in'
REQUIREMENTS_TXT_PATH = REPO_ROOT / 'requirements.txt'
FRONTEND_PKG_PATH = REPO_ROOT / 'frontend' / 'package.json'
FRONTEND_LOCK_PATH = REPO_ROOT / 'frontend' / 'package-lock.json'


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


def test_dockerfile_enforces_npm_ci_and_pip_require_hashes():
  """Ensures Dockerfile installs only hash-verified npm and pip dependencies."""
  dockerfile = DOCKERFILE_PATH.read_text(encoding='utf-8')
  assert 'frontend/package-lock.json' in dockerfile
  assert 'npm ci --no-audit --no-fund' in dockerfile
  assert not re.search(r'\bnpm\s+(?:install|i)\b', dockerfile)

  pip_lines = [
      line.strip()
      for line in dockerfile.splitlines()
      if not line.strip().startswith('#')
      and re.search(r'\bpip[0-9.]*\s+(?:install|download)\b', line)
  ]
  assert pip_lines, 'Expected at least one pip install command in Dockerfile.'
  for line in pip_lines:
    assert (
        '--require-hashes' in line
    ), f'Unverified pip command missing --require-hashes: {line}'

  for script_path in (DOCKERFILE_PATH, DEPLOY_SCRIPT_PATH):
    text = script_path.read_text(encoding='utf-8')
    assert not re.search(r'\bcurl\b[^|\n]*\|\s*(?:ba|z|fi)?sh\b', text)


def test_requirements_txt_is_hash_locked_and_public_pypi_only():
  """Ensures requirements.txt has SHA-256 hashes and no internal index URLs."""
  assert REQUIREMENTS_IN_PATH.is_file()
  req_lines = [
      line.strip()
      for line in REQUIREMENTS_TXT_PATH.read_text(encoding='utf-8').splitlines()
      if line.strip() and not line.strip().startswith('#')
  ]
  assert any('--hash=sha256:' in line for line in req_lines)
  for line in req_lines:
    lower = line.lower()
    assert '--index-url' not in lower
    assert '--extra-index-url' not in lower
    assert '--trusted-host' not in lower
    assert 'corp.google' not in lower
    assert 'airlock' not in lower


def test_frontend_package_lock_matches_package_json_with_public_registry():
  """Ensures frontend/package-lock.json pins public npmjs tarballs + SRI."""
  pkg = json.loads(FRONTEND_PKG_PATH.read_text(encoding='utf-8'))
  lock = json.loads(FRONTEND_LOCK_PATH.read_text(encoding='utf-8'))
  assert lock['name'] == pkg['name']
  assert lock['lockfileVersion'] >= 3
  root_pkg = lock['packages']['']
  assert root_pkg['devDependencies'] == pkg['devDependencies']
  ts_entry = lock['packages']['node_modules/typescript']
  assert ts_entry['resolved'].startswith('https://registry.npmjs.org/')
  assert ts_entry['integrity'].startswith('sha512-')


def test_deploy_script_gcs_lifecycle_preserves_config_prefix():
  """Ensures GCS TTL lifecycle only deletes run/cache/build prefixes, not config/."""
  deploy_script = DEPLOY_SCRIPT_PATH.read_text(encoding='utf-8')
  match = re.search(
      r'cat > "\$\{TMP_LIFECYCLE\}" <<EOF\n(.*?)\nEOF',
      deploy_script,
      re.DOTALL,
  )
  assert match is not None, 'Lifecycle JSON block not found in deploy.sh'
  rendered_json = match.group(1).replace('${TTL_DAYS}', '14')
  lifecycle = json.loads(rendered_json)
  rules = lifecycle.get('rule') or []
  assert len(rules) == 1
  condition = rules[0]['condition']
  assert condition['age'] == 14
  prefixes = condition.get('matchesPrefix') or []
  assert prefixes == [
      'photosynthesis/runs/',
      'photosynthesis/runs_index.json',
      'photosynthesis/cache/',
      'cloudbuild-source/',
      'cloudbuild-logs/',
  ]
  config_object = 'photosynthesis/config/prompt_profiles.json'
  assert not any(config_object.startswith(prefix) for prefix in prefixes)
  assert any(
      'photosynthesis/runs_index.json'.startswith(prefix) for prefix in prefixes
  )
