# Photosynthesis — Architecture & Technical Design

## Overview

Photosynthesis is a self-hosted, single-container Google Cloud application
designed to remediate Google Merchant Center (GMC) product imagery at scale
(from 100-SKU pilots to 100,000+ SKU enterprise catalogs) with zero external
vendor lock-in and zero internal Google dependencies.

## System Architecture

```mermaid
flowchart LR
  User["Operator Browser / CLI"] -->|"IAM Auth / Proxy"| CRSvc["Cloud Run Service (FastAPI + Vanilla UI)"]
  CRSvc -->|"Validate & Read"| Sheets["Google Sheets / CSV Upload"]
  CRSvc -->|"State, Cache, Pilot QA"| GCS["GCS Staging Bucket (Auto-TTL)"]
  CRSvc -->|"Real-Time Pilot (<=10 SKUs)"| VertexOnline["Gemini Platform (global)"]
  CRSvc -->|"Dispatch Heavy Work"| CRJob["Cloud Run Job Worker"]
  CRJob -->|"Stage JPEGs & JSONL (<=150k)"| GCS
  CRJob -->|"50% Batch Inference"| VertexBatch["Gemini Platform Batch Prediction"]
  VertexBatch -->|"predictions.jsonl"| GCS
  CRJob -->|"Unpack, Pad 1500x1500, Chunked ZIPs + CSV"| GCS
  GCS -->|"Authenticated Download / gcloud storage cp"| User
```

## Module Layout

| Path                              | Responsibility                           |
| --------------------------------- | ---------------------------------------- |
| `photosynthesis/models.py`        | Domain dataclasses (`CatalogItem`,       |
:                                   : `ValidationReport`), pricing tables,     :
:                                   : `1K`/`2K`/`4K` selection, CSV injection  :
:                                   : sanitizer.                               :
| `photosynthesis/schema.py`        | `SCHEMA_SPEC`, header alias & fuzzy      |
:                                   : matching, SSRF static URL validation,    :
:                                   : `exclude` parser, sample CSV generator.  :
| `photosynthesis/taxonomy.py`      | Public Google Product Taxonomy loader &  |
:                                   : 6-vertical prompt router.                :
| `photosynthesis/prompts.py`       | Anti-hallucination upscale, studio       |
:                                   : additional (3 differentiated camera      :
:                                   : elevations), and lifestyle prompt        :
:                                   : templates.                               :
| `photosynthesis/prober.py`        | DNS+HTTP SSRF-guarded header dimension   |
:                                   : prober, 25 MB byte-capped downloader,    :
:                                   : `fit_to_target` (`pad` default /         :
:                                   : `crop`).                                 :
| `photosynthesis/gcs_store.py`     | Run-scoped GCS persistence               |
:                                   : (`runs/<run_id>/...`), source staging    :
:                                   : cache, Signed URL helper, Gemini         :
:                                   : Platform Service Agent IAM check.        :
| `photosynthesis/vertex_runner.py` | Actual-selected-model preflight,         |
:                                   : real-time Pilot QA, 32-thread `$0`       :
:                                   : Lanczos worker, JSONL sharding           :
:                                   : (`<=150k`), and `RETRY_FAILED_ONLY`.     :
| `photosynthesis/exporter.py`      | Streaming `predictions.jsonl` unpacker,  |
:                                   : ZIP-Slip validated 2,500-image           :
:                                   : `ZIP_STORED` packager, and 14-column CSV :
:                                   : manifest writer.                         :
| `photosynthesis/cli.py`           | Headless CLI (`validate`, `audit`,       |
:                                   : `pilot`, `submit-batch`, `status`,       :
:                                   : `export`).                               :
| `backend/`                        | FastAPI BFF, strict security headers &   |
:                                   : rate-limiting middleware, Google Sheets  :
:                                   : reader, and Cloud Run Job                :
:                                   : dispatcher/entrypoint.                   :
| `frontend/`                       | Strict TypeScript + HTML/CSS 4-step      |
:                                   : wizard UI (zero runtime JS deps,         :
:                                   : compiled in Docker Stage 1) using        :
:                                   : strictly `createElement` + `textContent` :
:                                   : (zero `innerHTML` or inline JS).         :

## Security Controls

-   **Authentication**: Deployed with `--no-allow-unauthenticated` by default;
    users access via `gcloud run services proxy` or IAP.
-   **SSRF Protection**: Both static URL validation and runtime DNS resolution
    block private, loopback, link-local, metadata (`169.254.169.254`), and
    non-HTTP(S) targets across redirects.
-   **XSS & CSP Hardening**: `Content-Security-Policy: default-src 'self';
    script-src 'self'; style-src 'self'; frame-ancestors 'none'`,
    `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, and zero unsafe
    DOM sinks.
-   **Upload & Export Hygiene**: `.csv`/`.tsv` allowlist (`<=10 MB`), ZIP-Slip
    path traversal checks, CSV formula injection neutralization (`=`, `+`, `-`,
    `@`), and automatic GCS object lifecycle TTL cleanup.
