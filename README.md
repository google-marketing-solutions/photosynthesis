# Photosynthesis — GMC Partner Image Optimiser

Self-hosted **Cloud Run Web App**, **Cloud Run Job Worker**, and **Python CLI**
that helps retailers and delivery partners remediate Google Merchant Center
(GMC) product image gaps at scale inside their own Google Cloud project using
**Gemini Platform Serverless Batch Inference** (50% batch pricing) or **$0.00
Pillow Lanczos** resizing.

> **Disclaimer:** This is not an officially supported Google product. Copyright
> 2026 Google LLC. Licensed under the Apache License, Version 2.0.
>
> **Important Notice on Generated Assets:** You are solely responsible for
> reviewing all AI-generated and upscaled product images for factual accuracy,
> brand/trademark compliance, and adherence to Google Merchant Center policies
> before publishing them to your storefront or product feed.

--------------------------------------------------------------------------------

## Core Capabilities

1.  **Friendly Input Validation & Gap Sizing (Step 1)**
    -   Accepts **CSV/TSV upload** or a **Google Sheet URL/ID** (read via the
        Cloud Run Service Account).
    -   Validates `required`, `recommended`, and `optional` columns with
        automatic alias normalization, fuzzy typo suggestions, SSRF URL
        blocking, and row-level diagnostics (downloadable as CSV).
    -   Probes public product image dimensions concurrently to flag `<500x500px`
        GMC disapproval risks (effective 31 Jan 2027) and `<1500x1500px` Feed
        Health opportunities, and computes transparent Pilot + 50% Batch USD
        estimates.
2.  **Main Image Upscaling (Steps 2A & 2B)**
    -   Upscales under-sized main images (`image_link`) to `1500x1500px` (or
        configurable `WxH`) via `gemini-3.1-flash-image` (2K Pro),
        `gemini-3.1-flash-lite-image` (1K Lite), or `$0.00` local Pillow
        `lanczos`.
    -   Defaults to `fit_mode="pad"` so non-square products are never cropped.
3.  **Additional (`3+`) Studio & Lifestyle Image Generation (Steps 3A & 3B)**
    -   Routes each SKU across 6 anti-hallucination prompt profiles using the
        public Google Product Category (GPC) taxonomy (`packaged_cpg_beauty`,
        `media_books_print`, `apparel_accessories`, `furniture_home_garden`,
        `electronics_hardware`, `general_retail`).
    -   Reuses generated lifestyle assets toward the `3+` additional image
        target (max 2 studio + 1 lifestyle per SKU) and automatically skips
        items already completed during Visual Pilot QA.
    -   Supports `RETRY_FAILED_ONLY` to retry only failed/missing SKUs without
        re-billing previously succeeded items.
4.  **Chunked ZIP Deliverables & Cost Manifest (Step 4)**
    -   Unpacks Gemini Platform `predictions.jsonl` shards to Cloud Storage,
        packages `2,500`-image `ZIP_STORED` archives, and outputs a 14-column
        CSV manifest (`image_manifest_and_cost_report.csv`) with exact token and
        USD cost accounting.

--------------------------------------------------------------------------------

## Input Table Schema (Google Sheet or CSV)

Download a ready-to-use template directly from the Web UI (**Download Sample
CSV**) or `/api/sample-csv`.

| Column                    | Requirement  | Accepted Aliases          | Notes              |
| ------------------------- | ------------ | ------------------------- | ------------------ |
| `id`                      | **Required** | `offer_id`, `item_id`,    | Unique SKU ID      |
:                           :              : `product_id`,             : (1–128 chars).     :
:                           :              : `merchant_offer_id`,      : Duplicate IDs keep :
:                           :              : `sku`, `sku_id`           : the first row with :
:                           :              :                           : a warning.         :
| `image_link`              | **Required** | `main_image_url`,         | Public             |
:                           :              : `main_image_link`,        : `http(s)\://` URL. :
:                           :              : `image_url`               : Enter `exclude` to :
:                           :              :                           : skip all steps, or :
:                           :              :                           : `exclude,          :
:                           :              :                           : https\://...` to   :
:                           :              :                           : skip main          :
:                           :              :                           : upscaling while    :
:                           :              :                           : keeping the        :
:                           :              :                           : reference photo    :
:                           :              :                           : for Step 3         :
:                           :              :                           : generation.        :
| `title`                   | Recommended  | `product_title`, `name`   | Display name for   |
:                           :              :                           : Pilot QA and       :
:                           :              :                           : manifest CSV       :
:                           :              :                           : (falls back to     :
:                           :              :                           : `id`).             :
| `google_product_category` | Recommended  | `gpc`, `gpc_id`,          | Numeric GPC ID     |
:                           :              : `category`,               : (e.g. `469`) or    :
:                           :              : `product_type`            : breadcrumb path.   :
:                           :              :                           : Drives 6-vertical  :
:                           :              :                           : prompt routing     :
:                           :              :                           : (falls back to     :
:                           :              :                           : `general_retail`). :
| `additional_image_link`   | Optional     | `additional_image_links`, | Comma-,            |
:                           :              : `additional_image_url`,   : semicolon-, pipe-, :
:                           :              : `additional_images`       : or                 :
:                           :              :                           : newline-separated  :
:                           :              :                           : URLs. Supports     :
:                           :              :                           : `exclude`.         :
| `lifestyle_image_link`    | Optional     | `lifestyle_image_url`,    | Existing lifestyle |
:                           :              : `lifestyle_image`         : URL (non-empty     :
:                           :              :                           : skips generation)  :
:                           :              :                           : or `exclude`.      :

--------------------------------------------------------------------------------

## One-Click Deployment to Your GCP Project

Run from Google Cloud Shell or any workstation with `gcloud` authenticated to
your target GCP project:

```bash
chmod +x deploy.sh
./deploy.sh \
  --project YOUR_GCP_PROJECT_ID \
  --region us-central1 \
  --ttl-days 14 \
  --auth iam
```

What `deploy.sh` provisions automatically (idempotently):

1.  Enables required APIs (`aiplatform`, `storage`, `run`, `cloudbuild`,
    `artifactregistry`, `logging`, `sheets`, `drive`, `iamcredentials`).
2.  Creates a private staging Cloud Storage bucket with Uniform Bucket-Level
    Access, Public Access Prevention, and automatic `--ttl-days` lifecycle
    deletion.
3.  Creates dedicated least-privilege Service Accounts —
    `photosynthesis-runner@<PROJECT>.iam.gserviceaccount.com` for Cloud Run
    runtime and `photosynthesis-builder@<PROJECT>.iam.gserviceaccount.com` for
    regional Cloud Build (avoiding reliance on the default Compute Engine SA) —
    and grants `roles/storage.objectUser` on the bucket to the Gemini Platform
    Service Agent (`service-<NUM>@gcp-sa-aiplatform.iam.gserviceaccount.com`).
4.  Builds one multi-stage container image (compiling the
    zero-runtime-dependency TypeScript UI and packaging a slim Python runtime)
    and deploys both the **Cloud Run Web Service** (`photosynthesis`) and the
    **Cloud Run Job Worker** (`photosynthesis-worker`).

### Opening the Web App (IAM-Authenticated, Recommended)

```bash
gcloud run services proxy photosynthesis \
  --project=YOUR_GCP_PROJECT_ID \
  --region=us-central1 \
  --port=8080
```

Open `http://127.0.0.1:8080` in your browser. If using a Google Sheet input,
share the sheet (Viewer) with the `photosynthesis-runner@...` email displayed in
Step 1.

--------------------------------------------------------------------------------

## Headless Python CLI Usage

For CI/CD pipelines or automated batch schedules:

```bash
pip install -e .

# 1. Validate CSV schema locally (no GCP required)
photosynthesis validate --input catalog.csv

# 2. Audit catalog & probe image dimensions
photosynthesis audit --input catalog.csv \
  --project YOUR_PROJECT --bucket gs://YOUR_BUCKET/photosynthesis --run-id demo-01

# 3. Run real-time Visual Pilot QA
photosynthesis pilot --project YOUR_PROJECT --bucket gs://YOUR_BUCKET/photosynthesis \
  --run-id demo-01 --step upscale --model gemini-3.1-flash-image --count 5

# 4. Submit Serverless Gemini Platform Batch (supports --retry-failed-only)
photosynthesis submit-batch --project YOUR_PROJECT --bucket gs://YOUR_BUCKET/photosynthesis \
  --run-id demo-01 --step generate --model gemini-3.1-flash-image

# 5. Poll status & export chunked ZIPs + CSV manifest
photosynthesis export --project YOUR_PROJECT --bucket gs://YOUR_BUCKET/photosynthesis \
  --run-id demo-01 --download-dir ./deliverables
```

--------------------------------------------------------------------------------

## Running Unit Tests

```bash
pytest -v tests/
```

## Security & Vulnerability Reporting

Please report suspected security vulnerabilities in accordance with Google's
Open Source Vulnerability Reward Program at <https://bughunters.google.com/>.
