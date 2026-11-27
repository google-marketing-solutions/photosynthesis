/**
 * Copyright 2026 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *     http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */

import * as assert from 'node:assert/strict';
import {describe, it} from 'node:test';

import {TEST_ONLY} from './app.ts';

describe('toFieldMap', () => {
  it('converts plain objects into key-value field maps', () => {
    const result = TEST_ONLY.toFieldMap({run_id: 'run-01', valid_rows: 100});

    assert.equal(result.get('run_id'), 'run-01');
    assert.equal(result.get('valid_rows'), 100);
    assert.equal(result.size, 2);
  });

  it('returns an empty map for non-object or array values', () => {
    assert.equal(TEST_ONLY.toFieldMap(null).size, 0);
    assert.equal(TEST_ONLY.toFieldMap(['a', 'b']).size, 0);
    assert.equal(TEST_ONLY.toFieldMap('raw-string').size, 0);
  });
});

describe('parsePositiveInt', () => {
  it('parses valid positive integer strings with surrounding whitespace', () => {
    assert.equal(TEST_ONLY.parsePositiveInt(' 5 ', 1), 5);
    assert.equal(TEST_ONLY.parsePositiveInt('42', 1), 42);
  });

  it('returns the fallback for blank, non-positive, float, or trailing-text inputs', () => {
    assert.equal(TEST_ONLY.parsePositiveInt('', 5), 5);
    assert.equal(TEST_ONLY.parsePositiveInt('0', 5), 5);
    assert.equal(TEST_ONLY.parsePositiveInt('-3', 5), 5);
    assert.equal(TEST_ONLY.parsePositiveInt('3.5', 5), 5);
    assert.equal(TEST_ONLY.parsePositiveInt('12px', 5), 5);
  });
});

describe('formatBytes', () => {
  it('formats zero, bytes, kilobytes, and megabytes cleanly', () => {
    assert.equal(TEST_ONLY.formatBytes(0), '0 B');
    assert.equal(TEST_ONLY.formatBytes(512), '512 B');
    assert.equal(TEST_ONLY.formatBytes(2048), '2.0 KB');
    assert.equal(TEST_ONLY.formatBytes(2 * 1024 * 1024), '2.0 MB');
  });
});

describe('batchCodeToPillClass', () => {
  it('maps each batch status code to its semantic pill style', () => {
    assert.equal(TEST_ONLY.batchCodeToPillClass('ready'), 'pill pill-ok');
    assert.equal(
      TEST_ONLY.batchCodeToPillClass('still_running'),
      'pill pill-info',
    );
    assert.equal(TEST_ONLY.batchCodeToPillClass('failed'), 'pill pill-error');
    assert.equal(
      TEST_ONLY.batchCodeToPillClass('not_submitted'),
      'pill pill-neutral',
    );
  });
});

describe('readErrorMessage', () => {
  it('returns the message from Error and ApiRequestError instances', () => {
    const apiErr = new TEST_ONLY.ApiRequestError(
      'Sheet not shared',
      403,
      new Map(),
    );

    assert.equal(
      TEST_ONLY.readErrorMessage(new Error('network down')),
      'network down',
    );
    assert.equal(TEST_ONLY.readErrorMessage(apiErr), 'Sheet not shared');
  });

  it('rethrows unexpected non-Error values unchanged', () => {
    assert.throws(
      () => TEST_ONLY.readErrorMessage('unexpected-non-error'),
      (thrown) => thrown === 'unexpected-non-error',
    );
  });
});

describe('response parsers', () => {
  it('parses server configuration, schema columns, and run lists', () => {
    const cfgPayload = TEST_ONLY.toFieldMap({
      project_id: 'demo-project',
      storage_ttl_days: 14,
      service_account_email: 'runner@demo-project.iam.gserviceaccount.com',
    });

    const config = TEST_ONLY.parseServerConfig(cfgPayload);
    const columns = TEST_ONLY.parseSchemaColumns([
      {
        name: 'image_link',
        requirement: 'required',
        aliases: ['main_image_url', 'image_url'],
        description: 'Public product image URL',
      },
    ]);
    const runs = TEST_ONLY.parseRunList([
      {run_id: 'run-20261127-01', valid_rows: 100, target_size: '1500x1500'},
    ]);

    assert.deepEqual(config, {
      projectId: 'demo-project',
      storageTtlDays: 14,
      serviceAccountEmail: 'runner@demo-project.iam.gserviceaccount.com',
    });
    assert.deepEqual(columns, [
      {
        name: 'image_link',
        requirement: 'required',
        aliases: ['main_image_url', 'image_url'],
        description: 'Public product image URL',
      },
    ]);
    assert.deepEqual(runs, [
      {runId: 'run-20261127-01', validRows: 100, targetSize: '1500x1500'},
    ]);
  });

  it('parses validation diagnostics including matched columns and row issues', () => {
    const payload = TEST_ONLY.toFieldMap({
      valid: false,
      total_rows: 4,
      valid_rows: 1,
      error_count: 2,
      warning_count: 1,
      skipped_rows: 1,
      matched_columns: {id: 'sku_id', image_link: 'image_url'},
      extra_columns: ['internal_notes'],
      errors: [
        {
          severity: 'error',
          row_number: 3,
          column: 'image_link',
          sku_id: 'SKU-SSRF',
          message: 'Blocked private IP target',
          suggestion: 'Use a public HTTPS product image URL.',
        },
      ],
      warnings: [
        {
          severity: 'warning',
          row_number: 2,
          column: 'id',
          sku_id: 'SKU-OK',
          message: 'Duplicate SKU skipped',
          suggestion: '',
        },
      ],
    });

    const summary = TEST_ONLY.parseValidationSummary(payload);

    assert.equal(summary.valid, false);
    assert.equal(summary.errorCount, 2);
    assert.equal(summary.warningCount, 1);
    assert.equal(summary.matchedColumns.get('image_link'), 'image_url');
    assert.deepEqual(summary.extraColumns, ['internal_notes']);
    assert.equal(summary.errors[0]?.skuId, 'SKU-SSRF');
    assert.equal(summary.warnings[0]?.rowNumber, 2);
  });

  it('parses gap audit KPIs, cost estimates, and vertical profile counts', () => {
    const payload = TEST_ONLY.toFieldMap({
      total_skus: 100,
      reachable_skus: 100,
      excluded_main_skus: 84,
      at_risk_500_skus: 0,
      upscale_candidates: 16,
      unique_upscale_tasks: 16,
      total_net_additional_images: 22,
      additional_candidates: 13,
      lifestyle_candidates: 13,
      excluded_lifestyle_skus: 87,
      total_deliverable_images: 51,
      cost_estimate_usd: {
        estimated_pilot_online_usd: 0.67,
        estimated_total_batch_usd: 3.42,
      },
      profile_distribution: [{label: 'Furniture & Home', count: 40}],
    });

    const gaps = TEST_ONLY.parseGapAuditSummary(payload);

    assert.equal(gaps.upscaleCandidates, 16);
    assert.equal(gaps.totalDeliverableImages, 51);
    assert.equal(gaps.estimatedPilotOnlineUsd, 0.67);
    assert.equal(gaps.estimatedTotalBatchUsd, 3.42);
    assert.deepEqual(gaps.profileDistribution, [
      {label: 'Furniture & Home', count: 40},
    ]);
  });

  it('parses pilot upscale and generation galleries', () => {
    const upscalePayload = TEST_ONLY.toFieldMap({
      model: 'lanczos',
      count: 1,
      ok_count: 1,
      wall_sec: 0.4,
      total_cost_usd: 0,
      results: [
        {
          id: '11052464',
          title: 'Stool',
          status: 'ok',
          model: 'lanczos',
          api_sec: 0.1,
          cost_usd: 0,
          src_artifact_path: 'pilot/src.jpg',
          out_artifact_path: 'pilot/out.jpg',
          src_dims: [753, 502],
          out_dims: [1500, 1500],
        },
      ],
    });
    const genPayload = TEST_ONLY.toFieldMap({
      model: 'gemini-3.1-flash-image',
      count: 1,
      ok_assets: 1,
      wall_sec: 4.2,
      total_cost_usd: 0.134,
      results: [
        {
          id: '11052464',
          title: 'Stool',
          profile_label: 'Furniture',
          prompt_profile: 'furniture_home_garden',
          src_artifact_path: 'pilot/src.jpg',
          src_dims: [753, 502],
          assets: [
            {
              asset_type: 'lifestyle',
              status: 'ok',
              api_sec: 4.1,
              cost_usd: 0.134,
              out_artifact_path: 'pilot/life.jpg',
            },
          ],
        },
      ],
    });

    const upscale = TEST_ONLY.parsePilotUpscale(upscalePayload);
    const generate = TEST_ONLY.parsePilotGenerate(genPayload);

    assert.deepEqual(upscale.results[0]?.outDims, [1500, 1500]);
    assert.equal(generate.okAssets, 1);
    assert.equal(generate.results[0]?.assets[0]?.assetType, 'lifestyle');
  });

  it('parses export summary deliverables and run detail payloads', () => {
    const detailPayload = TEST_ONLY.toFieldMap({
      run: {
        run_id: 'run-01',
        source_label: 'kogan_100.csv',
        target_w: 1500,
        target_h: 1500,
        fit_mode: 'pad',
        upscale_model: 'lanczos',
        generation_model: 'gemini-3.1-flash-image',
        probed: true,
      },
      export_summary: {
        counts: {
          main_upscaled_ok: 16,
          additional_ok: 0,
          lifestyle_ok: 0,
          total_failed: 0,
        },
        total_cost_usd: 0,
        upscale_batch: {
          code: 'ready',
          jobs: [{shard: 1, state: 'JOB_STATE_SUCCEEDED', request_count: 16}],
        },
        manifest: {
          rel_path: 'deliverables/image_manifest_and_cost_report.csv',
          row_count: 16,
        },
        zips: {
          zip_files: [
            {
              filename: 'images_part_001_of_001.zip',
              rel_path: 'zips/images_part_001_of_001.zip',
              image_count: 16,
              size_bytes: 2498876,
            },
          ],
        },
        final_images_gcs_prefix: 'gs://bucket/runs/run-01/final_images/',
      },
      worker_status: {status: 'done', error: ''},
    });

    const detail = TEST_ONLY.parseRunDetail(detailPayload);

    assert.notEqual(detail, null);
    assert.equal(detail?.run.targetWidth, 1500);
    assert.equal(detail?.exportSummary?.mainUpscaledOk, 16);
    assert.equal(detail?.exportSummary?.upscaleBatch?.code, 'ready');
    assert.equal(detail?.exportSummary?.zipFiles[0]?.imageCount, 16);
    assert.equal(TEST_ONLY.parseRunDetail(new Map()), null);
  });
});
