#!/usr/bin/env bash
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
#
# One-click idempotent GCP deployment script for Photosynthesis
# (Cloud Run Web App + Cloud Run Job Worker + GCS Staging Bucket + Least-Privilege IAM).

set -euo pipefail

PROJECT_ID="${GCP_PROJECT_ID:-}"
REGION="${GCP_REGION:-us-central1}"
BUCKET_NAME=""
TTL_DAYS="14"
SERVICE_NAME="photosynthesis"
JOB_NAME="photosynthesis-worker"
AR_REPO="photosynthesis"
AUTH_MODE="iam"

usage() {
  cat <<EOF
Usage: ./deploy.sh --project <GCP_PROJECT_ID> [options]

Options:
  --project <ID>      Target GCP Project ID (required)
  --region <REGION>   Cloud Run & GCS region (default: us-central1)
  --bucket <NAME>     GCS staging bucket name (default: <project>-photosynthesis-staging)
  --ttl-days <DAYS>   Automatic GCS lifecycle object deletion TTL in days (default: 14)
  --service <NAME>    Cloud Run service name (default: photosynthesis)
  --auth <iam|public> Cloud Run authentication mode (default: iam)
  -h, --help          Show this help message
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --project) PROJECT_ID="$2"; shift 2 ;;
    --project=*) PROJECT_ID="${1#*=}"; shift ;;
    --region) REGION="$2"; shift 2 ;;
    --region=*) REGION="${1#*=}"; shift ;;
    --bucket) BUCKET_NAME="$2"; shift 2 ;;
    --bucket=*) BUCKET_NAME="${1#*=}"; shift ;;
    --ttl-days) TTL_DAYS="$2"; shift 2 ;;
    --ttl-days=*) TTL_DAYS="${1#*=}"; shift ;;
    --service) SERVICE_NAME="$2"; shift 2 ;;
    --service=*) SERVICE_NAME="${1#*=}"; shift ;;
    --auth) AUTH_MODE="$2"; shift 2 ;;
    --auth=*) AUTH_MODE="${1#*=}"; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $1" >&2; usage; exit 1 ;;
  esac
done

if [[ -z "${PROJECT_ID}" ]]; then
  echo "Error: --project <GCP_PROJECT_ID> is required." >&2
  usage
  exit 1
fi

if [[ "${AUTH_MODE}" != "iam" && "${AUTH_MODE}" != "public" ]]; then
  echo "Error: --auth must be 'iam' or 'public'." >&2
  exit 1
fi

if [[ -z "${BUCKET_NAME}" ]]; then
  BUCKET_NAME="${PROJECT_ID}-photosynthesis-staging"
fi

SA_ID="photosynthesis-runner"
SA_EMAIL="${SA_ID}@${PROJECT_ID}.iam.gserviceaccount.com"
BUILD_SA_ID="photosynthesis-builder"
BUILD_SA_EMAIL="${BUILD_SA_ID}@${PROJECT_ID}.iam.gserviceaccount.com"
IMAGE_URI="${REGION}-docker.pkg.dev/${PROJECT_ID}/${AR_REPO}/app:latest"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

TMP_LIFECYCLE="$(mktemp)"
cleanup() { rm -f "${TMP_LIFECYCLE}"; }
trap cleanup EXIT

echo "==> [1/8] Resolving project metadata for '${PROJECT_ID}'..."
PROJECT_NUMBER="$(gcloud projects describe "${PROJECT_ID}" --format='value(projectNumber)')"
if [[ -z "${PROJECT_NUMBER}" ]]; then
  echo "Error: Could not resolve projectNumber for '${PROJECT_ID}'." >&2
  exit 1
fi
VERTEX_SA="service-${PROJECT_NUMBER}@gcp-sa-aiplatform.iam.gserviceaccount.com"
echo "    Project Number: ${PROJECT_NUMBER}"

echo "==> [2/8] Enabling required GCP APIs..."
gcloud services enable \
  aiplatform.googleapis.com \
  storage.googleapis.com \
  run.googleapis.com \
  cloudbuild.googleapis.com \
  artifactregistry.googleapis.com \
  logging.googleapis.com \
  sheets.googleapis.com \
  drive.googleapis.com \
  iamcredentials.googleapis.com \
  --project="${PROJECT_ID}" \
  --quiet

echo "==> [3/8] Ensuring Gemini Platform and Cloud Build Service Agent identities exist..."
for SERVICE_API in aiplatform.googleapis.com cloudbuild.googleapis.com; do
  gcloud beta services identity create \
    --service="${SERVICE_API}" \
    --project="${PROJECT_ID}" \
    --quiet >/dev/null 2>&1 || true
done

echo "==> [4/8] Ensuring Artifact Registry repository '${AR_REPO}' exists..."
if ! gcloud artifacts repositories describe "${AR_REPO}" \
  --location="${REGION}" --project="${PROJECT_ID}" >/dev/null 2>&1; then
  gcloud artifacts repositories create "${AR_REPO}" \
    --repository-format=docker \
    --location="${REGION}" \
    --description="Photosynthesis Cloud Run container images" \
    --project="${PROJECT_ID}" \
    --quiet
fi

echo "==> [5/8] Ensuring GCS staging bucket 'gs://${BUCKET_NAME}' with ${TTL_DAYS}-day TTL..."
if ! gcloud storage buckets describe "gs://${BUCKET_NAME}" --project="${PROJECT_ID}" >/dev/null 2>&1; then
  gcloud storage buckets create "gs://${BUCKET_NAME}" \
    --project="${PROJECT_ID}" \
    --location="${REGION}" \
    --uniform-bucket-level-access \
    --public-access-prevention \
    --quiet
fi

cat > "${TMP_LIFECYCLE}" <<EOF
{
  "rule": [
    {
      "action": {"type": "Delete"},
      "condition": {
        "age": ${TTL_DAYS},
        "matchesPrefix": [
          "photosynthesis/runs/",
          "photosynthesis/runs_index.json",
          "photosynthesis/cache/",
          "cloudbuild-source/",
          "cloudbuild-logs/"
        ]
      }
    }
  ]
}
EOF
gcloud storage buckets update "gs://${BUCKET_NAME}" \
  --lifecycle-file="${TMP_LIFECYCLE}" \
  --project="${PROJECT_ID}" \
  --quiet

echo "==> [6/8] Configuring least-privilege runtime & Cloud Build Service Accounts..."
if ! gcloud iam service-accounts describe "${SA_EMAIL}" --project="${PROJECT_ID}" >/dev/null 2>&1; then
  gcloud iam service-accounts create "${SA_ID}" \
    --display-name="Photosynthesis Cloud Run Runner" \
    --project="${PROJECT_ID}" \
    --quiet
  # Brief pause for newly created service account IAM propagation.
  sleep 8
fi

for ROLE in roles/aiplatform.user roles/run.developer; do
  gcloud projects add-iam-policy-binding "${PROJECT_ID}" \
    --member="serviceAccount:${SA_EMAIL}" \
    --role="${ROLE}" \
    --condition=None \
    --quiet >/dev/null
done

gcloud iam service-accounts add-iam-policy-binding "${SA_EMAIL}" \
  --member="serviceAccount:${SA_EMAIL}" \
  --role="roles/iam.serviceAccountUser" \
  --project="${PROJECT_ID}" \
  --quiet >/dev/null

gcloud storage buckets add-iam-policy-binding "gs://${BUCKET_NAME}" \
  --member="serviceAccount:${SA_EMAIL}" \
  --role="roles/storage.objectAdmin" \
  --project="${PROJECT_ID}" \
  --quiet >/dev/null

gcloud storage buckets add-iam-policy-binding "gs://${BUCKET_NAME}" \
  --member="serviceAccount:${VERTEX_SA}" \
  --role="roles/storage.objectUser" \
  --project="${PROJECT_ID}" \
  --quiet >/dev/null

BUILD_SA_CREATED=0
if ! gcloud iam service-accounts describe "${BUILD_SA_EMAIL}" --project="${PROJECT_ID}" >/dev/null 2>&1; then
  gcloud iam service-accounts create "${BUILD_SA_ID}" \
    --display-name="Photosynthesis Cloud Build Builder" \
    --project="${PROJECT_ID}" \
    --quiet
  BUILD_SA_CREATED=1
  sleep 8
fi

gcloud projects add-iam-policy-binding "${PROJECT_ID}" \
  --member="serviceAccount:${BUILD_SA_EMAIL}" \
  --role="roles/logging.logWriter" \
  --condition=None \
  --quiet >/dev/null

gcloud artifacts repositories add-iam-policy-binding "${AR_REPO}" \
  --location="${REGION}" \
  --project="${PROJECT_ID}" \
  --member="serviceAccount:${BUILD_SA_EMAIL}" \
  --role="roles/artifactregistry.writer" \
  --quiet >/dev/null

for BUILD_BUCKET_ROLE in roles/storage.objectUser roles/storage.legacyBucketReader; do
  gcloud storage buckets add-iam-policy-binding "gs://${BUCKET_NAME}" \
    --member="serviceAccount:${BUILD_SA_EMAIL}" \
    --role="${BUILD_BUCKET_ROLE}" \
    --project="${PROJECT_ID}" \
    --quiet >/dev/null
done

if [[ "${BUILD_SA_CREATED}" -eq 1 ]]; then
  echo "    Waiting 15s for newly created Cloud Build Service Account IAM propagation..."
  sleep 15
fi

echo "==> [7/8] Building container image '${IMAGE_URI}' via Cloud Build (${REGION})..."
gcloud builds submit "${SCRIPT_DIR}" \
  --tag="${IMAGE_URI}" \
  --region="${REGION}" \
  --service-account="projects/${PROJECT_ID}/serviceAccounts/${BUILD_SA_EMAIL}" \
  --gcs-source-staging-dir="gs://${BUCKET_NAME}/cloudbuild-source" \
  --gcs-log-dir="gs://${BUCKET_NAME}/cloudbuild-logs" \
  --project="${PROJECT_ID}" \
  --quiet

ENV_VARS="GCP_PROJECT_ID=${PROJECT_ID},GCP_PROJECT_NUMBER=${PROJECT_NUMBER},GCP_REGION=${REGION},GCS_STAGING_BUCKET=gs://${BUCKET_NAME}/photosynthesis,SERVICE_ACCOUNT_EMAIL=${SA_EMAIL},STORAGE_TTL_DAYS=${TTL_DAYS},CLOUD_RUN_JOB_NAME=${JOB_NAME},ENABLE_CLOUD_RUN_JOBS=true"

echo "==> [8/8] Deploying Cloud Run Job '${JOB_NAME}' and Service '${SERVICE_NAME}'..."
gcloud run jobs deploy "${JOB_NAME}" \
  --image="${IMAGE_URI}" \
  --region="${REGION}" \
  --project="${PROJECT_ID}" \
  --service-account="${SA_EMAIL}" \
  --command="python" \
  --args="-m,backend.job_entrypoint" \
  --memory="4Gi" \
  --cpu="2" \
  --task-timeout="3600s" \
  --max-retries="0" \
  --set-env-vars="${ENV_VARS}" \
  --quiet

AUTH_FLAG="--no-allow-unauthenticated"
if [[ "${AUTH_MODE}" == "public" ]]; then
  AUTH_FLAG="--allow-unauthenticated"
fi

gcloud run deploy "${SERVICE_NAME}" \
  --image="${IMAGE_URI}" \
  --region="${REGION}" \
  --project="${PROJECT_ID}" \
  --service-account="${SA_EMAIL}" \
  --memory="2Gi" \
  --cpu="2" \
  --timeout="300s" \
  --port="8080" \
  --set-env-vars="${ENV_VARS}" \
  "${AUTH_FLAG}" \
  --quiet

SERVICE_URL="$(gcloud run services describe "${SERVICE_NAME}" --region="${REGION}" --project="${PROJECT_ID}" --format='value(status.url)')"

cat <<EOF

========================================================================
Photosynthesis Deployment Complete!
========================================================================
  Cloud Run Service URL : ${SERVICE_URL}
  Cloud Run Job Worker  : ${JOB_NAME}
  GCS Staging Bucket    : gs://${BUCKET_NAME}/photosynthesis/ (${TTL_DAYS}-day TTL)
  Service Account Email : ${SA_EMAIL}
  Auth Mode             : ${AUTH_MODE}

Next Steps:
  1. If using Google Sheets input, share your Sheet (Viewer) with:
       ${SA_EMAIL}
  2. Open the Web UI securely via IAM proxy (recommended):
       gcloud run services proxy ${SERVICE_NAME} \\
         --project=${PROJECT_ID} --region=${REGION} --port=8080
     Then visit: http://127.0.0.1:8080
========================================================================
EOF
