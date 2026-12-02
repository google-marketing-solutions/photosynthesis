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
      {
        run_id: 'run-20261127-01',
        run_name: 'Q4 Catalog',
        valid_rows: 100,
        target_size: '1500x1500',
      },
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
      {
        runId: 'run-20261127-01',
        runName: 'Q4 Catalog',
        validRows: 100,
        targetSize: '1500x1500',
      },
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
      profile_distribution: [
        {
          profile: 'furniture_home_garden',
          label: 'Furniture & Home',
          count: 40,
        },
      ],
    });

    const gaps = TEST_ONLY.parseGapAuditSummary(payload);

    assert.equal(gaps.upscaleCandidates, 16);
    assert.equal(gaps.totalDeliverableImages, 51);
    assert.equal(gaps.estimatedPilotOnlineUsd, 0.67);
    assert.equal(gaps.estimatedTotalBatchUsd, 3.42);
    assert.deepEqual(gaps.profileDistribution, [
      {profile: 'furniture_home_garden', label: 'Furniture & Home', count: 40},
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
        source_label: 'retail_catalog_100.csv',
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

  it('parses worker status, progress response, and enriched batch steps', () => {
    const progressPayload = TEST_ONLY.toFieldMap({
      run_id: 'run-progress-01',
      probed: true,
      worker_status: {
        step: 'pilot_generate',
        job_type: 'pilot_generate',
        status: 'running',
        phase: 'pilot_generate',
        message:
          'Generating 2/5: SKU 12581210 — Lifestyle scene (Example 4K TV)',
        current: 2,
        total: 5,
        percent: 40,
        current_item: {
          sku_id: '12581210',
          title: 'Example 4K TV',
          asset_label: 'Lifestyle scene',
        },
        started_at: '2026-11-28T00:10:00+00:00',
        updated_at: '2026-11-28T00:10:25+00:00',
        error: '',
      },
      pilot_generate: {
        model: 'gemini-3.1-flash-image',
        count: 1,
        ok_assets: 1,
        wall_sec: 12.4,
        total_cost_usd: 0.134,
        results: [
          {
            id: '12581210',
            title: 'Example 4K TV',
            profile_label: 'Electronics',
            prompt_profile: 'electronics',
            src_artifact_path: 'pilot_qa/src/12581210_orig.jpg',
            src_dims: [800, 800],
            assets: [
              {
                asset_type: 'lifestyle',
                status: 'ok',
                api_sec: 5.2,
                cost_usd: 0.134,
                out_artifact_path: 'pilot_qa/step5_generate/out.jpg',
              },
            ],
          },
        ],
      },
    });

    const parsed = TEST_ONLY.parseProgressResponse(progressPayload);
    assert.equal(parsed.runId, 'run-progress-01');
    assert.equal(parsed.probed, true);
    assert.equal(parsed.workerStatus?.step, 'pilot_generate');
    assert.equal(parsed.workerStatus?.percent, 40);
    assert.equal(parsed.workerStatus?.currentItem?.skuId, '12581210');
    assert.equal(
      parsed.workerStatus?.currentItem?.assetLabel,
      'Lifestyle scene',
    );
    assert.equal(parsed.pilotGenerate?.okAssets, 1);
    assert.equal(parsed.pilotUpscale, null);

    const exportPayload = TEST_ONLY.toFieldMap({
      any_running: true,
      counts: {
        main_upscaled_ok: 0,
        additional_ok: 0,
        lifestyle_ok: 0,
        total_failed: 0,
      },
      total_cost_usd: 0,
      upscale_batch: {
        code: 'still_running',
        stage: 'running',
        stage_description: 'Running batch inference on Gemini Platform.',
        total_requests: 16,
        completed_requests: 10,
        succeeded_requests: 9,
        failed_requests: 1,
        elapsed_sec: 125,
        is_active: true,
        jobs: [
          {
            shard: 1,
            state: 'JOB_STATE_RUNNING',
            request_count: 16,
            completion_stats: {
              successful_count: 9,
              failed_count: 1,
              incomplete_count: 6,
            },
            start_time: '2026-11-28T00:00:00+00:00',
            elapsed_sec: 125,
          },
        ],
      },
    });

    const summary = TEST_ONLY.parseExportSummary(exportPayload);
    assert.equal(summary.anyRunning, true);
    assert.equal(summary.upscaleBatch?.stage, 'running');
    assert.equal(summary.upscaleBatch?.completedRequests, 10);
    assert.equal(summary.upscaleBatch?.elapsedSec, 125);
    assert.equal(summary.upscaleBatch?.isActive, true);
    assert.equal(summary.upscaleBatch?.jobs[0]?.successfulCount, 9);
    assert.equal(summary.upscaleBatch?.jobs[0]?.failedCount, 1);
  });
});

describe('progress & stepper formatting helpers', () => {
  it('formats durations and timestamps cleanly', () => {
    assert.equal(TEST_ONLY.formatDuration(0), '00:00');
    assert.equal(TEST_ONLY.formatDuration(65), '01:05');
    assert.equal(TEST_ONLY.formatDuration(3661), '1:01:01');
    assert.equal(TEST_ONLY.formatDuration(-5), '00:00');
    assert.equal(TEST_ONLY.parseTimestampMs(''), null);
    assert.equal(TEST_ONLY.parseTimestampMs('not-a-date'), null);
    assert.notEqual(
      TEST_ONLY.parseTimestampMs('2026-11-28T00:10:00+00:00'),
      null,
    );
  });

  it('maps phases and batch stages to labels and 4-stage stepper states', () => {
    assert.equal(TEST_ONLY.phaseToLabel('staging_sources'), 'Staging Sources');
    assert.equal(TEST_ONLY.phaseToLabel('building_zips'), 'Building ZIPs');
    assert.equal(TEST_ONLY.batchStageToMeta('queued').label, 'Queued');
    assert.equal(
      TEST_ONLY.batchStageToMeta('running').pillClass,
      'pill pill-info',
    );

    assert.deepEqual(TEST_ONLY.computeBatchStepperStates(null), [
      'pending',
      'pending',
      'pending',
      'pending',
    ]);
    assert.deepEqual(
      TEST_ONLY.computeBatchStepperStates({
        code: 'still_running',
        stage: 'queued',
        stageDescription: '',
        consoleUrl: '',
        totalRequests: 10,
        completedRequests: 0,
        succeededRequests: 0,
        failedRequests: 0,
        elapsedSec: 30,
        isActive: true,
        jobs: [],
      }),
      ['done', 'active', 'pending', 'pending'],
    );
    assert.deepEqual(
      TEST_ONLY.computeBatchStepperStates({
        code: 'still_running',
        stage: 'running',
        stageDescription: '',
        consoleUrl: '',
        totalRequests: 10,
        completedRequests: 4,
        succeededRequests: 4,
        failedRequests: 0,
        elapsedSec: 60,
        isActive: true,
        jobs: [],
      }),
      ['done', 'done', 'active', 'pending'],
    );
    assert.deepEqual(
      TEST_ONLY.computeBatchStepperStates({
        code: 'ready',
        stage: 'succeeded',
        stageDescription: '',
        consoleUrl: '',
        totalRequests: 10,
        completedRequests: 10,
        succeededRequests: 10,
        failedRequests: 0,
        elapsedSec: 90,
        isActive: false,
        jobs: [],
      }),
      ['done', 'done', 'done', 'done'],
    );
    assert.deepEqual(
      TEST_ONLY.computeBatchStepperStates({
        code: 'failed',
        stage: 'failed',
        stageDescription: '',
        consoleUrl: '',
        totalRequests: 10,
        completedRequests: 0,
        succeededRequests: 0,
        failedRequests: 10,
        elapsedSec: 45,
        isActive: false,
        jobs: [
          {
            shard: 1,
            jobName: 'projects/p/locations/global/batchPredictionJobs/1',
            consoleUrl: '',
            state: 'JOB_STATE_FAILED',
            requestCount: 10,
            successfulCount: 0,
            failedCount: 10,
            incompleteCount: 0,
            createTime: '2026-11-28T00:00:00Z',
            startTime: '2026-11-28T00:01:00Z',
            updateTime: '2026-11-28T00:02:00Z',
            endTime: '2026-11-28T00:02:00Z',
            elapsedSec: 60,
          },
        ],
      }),
      ['done', 'done', 'failed', 'pending'],
    );
  });

  it('enforces the https://console.cloud.google.com/ allowlist guard', () => {
    const validVertexUrl =
      'https://console.cloud.google.com/vertex-ai/locations/global/batch-predictions/123?project=demo';
    const validRunUrl =
      'https://console.cloud.google.com/run/jobs/executions/details/us-central1/exec-1/tasks?project=demo';

    assert.equal(TEST_ONLY.sanitizeConsoleUrl(validVertexUrl), validVertexUrl);
    assert.equal(
      TEST_ONLY.sanitizeConsoleUrl(`  ${validRunUrl}  `),
      validRunUrl,
    );
    assert.equal(TEST_ONLY.sanitizeConsoleUrl(''), '');
    assert.equal(TEST_ONLY.sanitizeConsoleUrl('javascript:alert(1)'), '');
    assert.equal(
      TEST_ONLY.sanitizeConsoleUrl('https://evil.example.com/vertex-ai'),
      '',
    );
    assert.equal(
      TEST_ONLY.sanitizeConsoleUrl('http://console.cloud.google.com/run'),
      '',
    );
    assert.equal(
      TEST_ONLY.sanitizeConsoleUrl(
        'https://console.cloud.google.com/run\nnewline',
      ),
      '',
    );

    const links = TEST_ONLY.buildWorkerConsoleLinks(validRunUrl, [
      {shard: 1, jobName: 'job-1', consoleUrl: validVertexUrl},
    ]);
    assert.equal(links.length, 2);
    assert.equal(
      links[0]?.label,
      'View Gemini Platform Batch Job in Cloud Console ↗',
    );
    assert.equal(links[1]?.label, 'View Worker in Cloud Console ↗');

    const ws = TEST_ONLY.parseWorkerStatus(
      TEST_ONLY.toFieldMap({
        step: 'submit_upscale',
        status: 'completed',
        console_url: 'javascript:alert(1)',
        batch_console_urls: [
          {shard: 1, job_name: 'j1', console_url: validVertexUrl},
          {shard: 2, job_name: 'j2', console_url: 'https://evil.com/phish'},
        ],
      }),
    );
    assert.equal(ws.consoleUrl, '');
    assert.equal(ws.batchConsoleUrls.length, 1);
    assert.equal(ws.batchConsoleUrls[0]?.consoleUrl, validVertexUrl);
  });

  it('parses and updates URL run & step query parameters cleanly', () => {
    assert.deepEqual(TEST_ONLY.parseUrlRunAndStep('?run=run-42&step=4'), {
      runId: 'run-42',
      step: 4,
    });
    assert.deepEqual(TEST_ONLY.parseUrlRunAndStep('?run=run-42&step=9'), {
      runId: 'run-42',
      step: null,
    });
    assert.deepEqual(TEST_ONLY.parseUrlRunAndStep(''), {
      runId: '',
      step: null,
    });

    assert.equal(
      TEST_ONLY.buildUpdatedUrlSearch('?foo=bar', 'run-42', 3),
      '?foo=bar&run=run-42&step=3',
    );
    assert.equal(
      TEST_ONLY.buildUpdatedUrlSearch('?run=run-42&step=3', '', 1),
      '?step=1',
    );
  });

  it('hydrates per-step batch workers and persisted batch jobs cleanly', () => {
    const validUrl =
      'https://console.cloud.google.com/vertex-ai/locations/global/batch-predictions/99?project=demo';
    const detail = TEST_ONLY.parseRunDetail(
      TEST_ONLY.toFieldMap({
        run: {
          run_id: 'run-hydrate',
          source_label: 'feed.csv',
          target_w: 1500,
          target_h: 1500,
          fit_mode: 'pad',
          upscale_model: 'gemini-3.1-flash-image',
          generation_model: 'gemini-3.1-flash-image',
          probed: true,
        },
        batch_workers: {
          upscale: {
            step: 'submit_upscale',
            status: 'running',
            phase: 'staging_sources',
            is_stale: true,
            stale_minutes: 25,
          },
          generate: {
            step: 'submit_generate',
            status: 'completed',
            phase: 'completed',
          },
        },
        upscale_batch_jobs: {
          code: 'still_running',
          stage: 'running',
          is_active: true,
          jobs: [
            {
              shard: 1,
              job_name: 'projects/demo/locations/global/batchPredictionJobs/99',
              console_url: validUrl,
              state: 'JOB_STATE_RUNNING',
              request_count: 10,
            },
          ],
        },
      }),
    );

    assert.notEqual(detail, null);
    assert.equal(detail?.batchWorkers.upscale?.status, 'running');
    assert.equal(detail?.batchWorkers.upscale?.isStale, true);
    assert.equal(detail?.batchWorkers.upscale?.staleMinutes, 25);
    assert.equal(detail?.batchWorkers.generate?.status, 'completed');
    assert.equal(detail?.upscaleBatchJobs?.jobs[0]?.consoleUrl, validUrl);

    const merged = TEST_ONLY.mergeExportSummaryWithPersistedJobs(
      null,
      detail?.upscaleBatchJobs ?? null,
      null,
    );
    assert.notEqual(merged, null);
    assert.equal(merged?.anyRunning, true);
    assert.equal(merged?.upscaleBatch?.stage, 'running');
  });

  it('keeps independent per-step timers for upscale and generate batches', () => {
    let nextTimerId = 100;
    const clearedIds: number[] = [];
    const prevWindow: unknown = Reflect.get(globalThis, 'window');
    Reflect.set(globalThis, 'window', {
      setTimeout: () => ++nextTimerId,
      clearTimeout: (id: number) => {
        clearedIds.push(id);
      },
      clearInterval: () => undefined,
    });

    try {
      TEST_ONLY.clearAllTimers();
      TEST_ONLY.wizardState.activeRunId = 'run-timers';
      TEST_ONLY.scheduleBatchStagePoll('run-timers', 'upscale', 1000, 5);
      TEST_ONLY.scheduleBatchStagePoll('run-timers', 'generate', 1000, 5);

      assert.equal(TEST_ONLY.wizardState.batchStageTimers.size, 2);
      const upTimer = TEST_ONLY.wizardState.batchStageTimers.get('upscale');
      const genTimer = TEST_ONLY.wizardState.batchStageTimers.get('generate');
      assert.notEqual(upTimer, undefined);
      assert.notEqual(genTimer, undefined);
      assert.notEqual(upTimer, genTimer);

      // Clearing upscale must NOT cancel generate.
      TEST_ONLY.clearBatchStageTimer('upscale');
      assert.equal(
        TEST_ONLY.wizardState.batchStageTimers.has('upscale'),
        false,
      );
      assert.equal(
        TEST_ONLY.wizardState.batchStageTimers.get('generate'),
        genTimer,
      );

      TEST_ONLY.clearAllTimers();
      assert.equal(TEST_ONLY.wizardState.batchStageTimers.size, 0);
      assert.equal(clearedIds.length, 2);
    } finally {
      TEST_ONLY.wizardState.activeRunId = '';
      if (prevWindow === undefined) {
        Reflect.deleteProperty(globalThis, 'window');
      } else {
        Reflect.set(globalThis, 'window', prevWindow);
      }
    }
  });
});

describe('Step 1 run input & configuration binding helpers', () => {
  it('sanitizes Google Sheet URLs and input artifact paths strictly', () => {
    const validId = '1iEX9u_ILev2yUOLyIOaYowX_qWGj-Lx3n1y6hfy8NmQ';
    const canonical = `https://docs.google.com/spreadsheets/d/${validId}/edit`;

    assert.equal(TEST_ONLY.buildCanonicalSheetUrl(validId), canonical);
    assert.equal(TEST_ONLY.buildCanonicalSheetUrl('short'), '');
    assert.equal(TEST_ONLY.sanitizeGoogleSheetUrl(canonical), canonical);
    assert.equal(
      TEST_ONLY.sanitizeGoogleSheetUrl(
        `https://docs.google.com/spreadsheets/d/${validId}`,
      ),
      canonical,
    );
    assert.equal(TEST_ONLY.sanitizeGoogleSheetUrl('javascript:alert(1)'), '');
    assert.equal(
      TEST_ONLY.sanitizeGoogleSheetUrl(
        `https://evil.example.com/spreadsheets/d/${validId}/edit`,
      ),
      '',
    );

    assert.equal(
      TEST_ONLY.extractSheetIdFromInput(
        `https://docs.google.com/spreadsheets/d/${validId}/edit#gid=42`,
      ),
      validId,
    );
    assert.equal(TEST_ONLY.extractSheetIdFromInput(validId), validId);
    assert.equal(
      TEST_ONLY.extractSheetIdFromInput(
        `https://evil.example.com/spreadsheets/d/${validId}/edit`,
      ),
      '',
    );

    assert.equal(
      TEST_ONLY.sanitizeInputArtifactPath('inputs/catalog_a1b2c3d4e5f6.csv'),
      'inputs/catalog_a1b2c3d4e5f6.csv',
    );
    assert.equal(
      TEST_ONLY.sanitizeInputArtifactPath('inputs/catalog_a1b2c3d4e5f6.tsv'),
      'inputs/catalog_a1b2c3d4e5f6.tsv',
    );
    assert.equal(
      TEST_ONLY.sanitizeInputArtifactPath('inputs/../state/run_meta.json'),
      '',
    );
    assert.equal(
      TEST_ONLY.sanitizeInputArtifactPath('state/run_meta.json'),
      '',
    );
  });

  it('hydrates Google Sheet bindings including legacy runs with only sheet_id', () => {
    const sheetId = '1iEX9u_ILev2yUOLyIOaYowX_qWGj-Lx3n1y6hfy8NmQ';
    const meta = TEST_ONLY.parseRunMetadata(
      TEST_ONLY.toFieldMap({
        run_id: 'run-sheet-legacy',
        created_at: '2026-11-28T04:15:00+00:00',
        source_label: 'Google Sheet: Demo Catalog -> Input_Items',
        source_meta: {
          type: 'google_sheet',
          sheet_id: sheetId,
          spreadsheet_title: 'Demo Catalog',
          tab_name: 'Input_Items',
        },
        target_w: 2000,
        target_h: 2000,
        fit_mode: 'crop',
        upscale_model: 'gemini-3.1-flash-lite-image',
        generation_model: 'gemini-3.1-flash-image',
        probed: true,
        validation: {valid: true, valid_rows: 42},
      }),
    );

    const binding = TEST_ONLY.resolveRunInputBinding(meta);
    assert.equal(binding.sourceMode, 'sheet');
    assert.equal(
      binding.sheetUrl,
      `https://docs.google.com/spreadsheets/d/${sheetId}/edit`,
    );
    assert.equal(binding.sheetTab, 'Input_Items');
    assert.equal(binding.targetSize, '2000x2000');
    assert.equal(binding.fitMode, 'crop');
    assert.equal(binding.upscaleModel, 'gemini-3.1-flash-lite-image');
    assert.equal(binding.generationModel, 'gemini-3.1-flash-image');
    assert.equal(binding.rowCount, 42);

    assert.equal(
      TEST_ONLY.hasUnsavedConfigChanges(meta, {
        targetSize: '2000x2000',
        fitMode: 'crop',
        upscaleModel: 'gemini-3.1-flash-lite-image',
        generationModel: 'gemini-3.1-flash-image',
      }),
      false,
    );
    assert.equal(
      TEST_ONLY.hasUnsavedConfigChanges(meta, {
        targetSize: '1500x1500',
        fitMode: 'crop',
        upscaleModel: 'gemini-3.1-flash-lite-image',
        generationModel: 'gemini-3.1-flash-image',
      }),
      true,
    );

    // Same sheet ID (raw or with #gid) and same tab is NOT modified.
    assert.equal(
      TEST_ONLY.hasModifiedInputSource(
        meta,
        'sheet',
        false,
        sheetId,
        'Input_Items',
      ),
      false,
    );
    assert.equal(
      TEST_ONLY.hasModifiedInputSource(
        meta,
        'sheet',
        false,
        `https://docs.google.com/spreadsheets/d/${sheetId}/edit#gid=0`,
        'Input_Items',
      ),
      false,
    );
    // Switching tab or source mode marks the input source as modified.
    assert.equal(
      TEST_ONLY.hasModifiedInputSource(
        meta,
        'sheet',
        false,
        sheetId,
        'Other_Tab',
      ),
      true,
    );
    assert.equal(
      TEST_ONLY.hasModifiedInputSource(meta, 'csv', false, '', ''),
      true,
    );
  });

  it('hydrates CSV run bindings and detects staged replacement uploads', () => {
    const meta = TEST_ONLY.parseRunMetadata(
      TEST_ONLY.toFieldMap({
        run_id: 'run-csv-01',
        source_label: 'CSV Upload: catalog.csv',
        source_meta: {
          type: 'csv',
          filename: 'catalog.csv',
          size_bytes: 12345,
          row_count: 100,
          input_artifact_path: 'inputs/catalog_deadbeef1234.csv',
        },
        target_w: 1500,
        target_h: 1500,
        fit_mode: 'pad',
        upscale_model: 'lanczos',
        generation_model: 'gemini-3.1-flash-image',
        probed: true,
      }),
    );

    const binding = TEST_ONLY.resolveRunInputBinding(meta);
    assert.equal(binding.sourceMode, 'csv');
    assert.equal(binding.csvFilename, 'catalog.csv');
    assert.equal(binding.csvSizeBytes, 12345);
    assert.equal(binding.csvArtifactPath, 'inputs/catalog_deadbeef1234.csv');
    assert.equal(binding.rowCount, 100);
    assert.equal(
      TEST_ONLY.hasModifiedInputSource(meta, 'csv', false, '', ''),
      false,
    );
    assert.equal(
      TEST_ONLY.hasModifiedInputSource(meta, 'csv', true, '', ''),
      true,
    );
  });
});

describe('run display naming and global prompt config helpers', () => {
  it('formats run selector labels and gap subtitles with optional run_name', () => {
    assert.equal(
      TEST_ONLY.formatRunSelectOptionLabel({
        runId: 'run-20261201-01',
        runName: 'Holiday Catalog',
        validRows: 50,
        targetSize: '1500x1500',
      }),
      'Holiday Catalog (run-20261201-01 · 50 SKUs · 1500x1500)',
    );
    assert.equal(
      TEST_ONLY.formatRunSelectOptionLabel({
        runId: 'run-20261201-01',
        runName: '',
        validRows: 50,
        targetSize: '1500x1500',
      }),
      'run-20261201-01 (50 SKUs · 1500x1500)',
    );

    const namedMeta = TEST_ONLY.parseRunMetadata(
      TEST_ONLY.toFieldMap({
        run_id: 'run-20261201-01',
        run_name: 'Holiday Catalog',
        source_label: 'CSV Upload: feed.csv',
        target_w: 1500,
        target_h: 1500,
        fit_mode: 'pad',
        upscale_model: 'gemini-3.1-flash-lite-image',
        generation_model: 'gemini-3.1-flash-lite-image',
        probed: true,
      }),
    );
    assert.equal(namedMeta.runName, 'Holiday Catalog');
    assert.equal(
      TEST_ONLY.formatGapRunSubtitle(namedMeta),
      'Holiday Catalog (run-20261201-01) · CSV Upload: feed.csv · Target 1500x1500 (pad)',
    );
  });

  it('parses prompt config, splits/deduplicates keywords, and validates payloads', () => {
    assert.deepEqual(
      TEST_ONLY.splitKeywordInput(' 469, Skin Care, skin care\n178 , , '),
      ['469', 'Skin Care', '178'],
    );

    const parsed = TEST_ONLY.parsePromptConfig(
      TEST_ONLY.toFieldMap({
        upscale_prompt: 'Faithful upscale prompt',
        categories: [
          {
            key: 'general_retail',
            label: 'General Retail',
            is_builtin: true,
            is_default_fallback: true,
            keywords: [],
            lifestyle: 'Lifestyle {category_context}',
            additional: ['Angle 1', 'Angle 2'],
          },
        ],
      }),
    );
    assert.equal(parsed.upscalePrompt, 'Faithful upscale prompt');
    assert.equal(parsed.categories.length, 1);
    assert.equal(parsed.categories[0]?.isDefaultFallback, true);

    const editable = parsed.categories.map((c) =>
      TEST_ONLY.toEditablePromptCategory(c),
    );
    const okBuild = TEST_ONLY.buildPromptSavePayload(
      'Faithful upscale prompt',
      editable,
      'run-01',
    );
    assert.equal(okBuild.error, '');
    assert.notEqual(okBuild.payload, null);

    // Custom category without keywords must fail client validation.
    const badCustom = TEST_ONLY.buildPromptSavePayload(
      'Faithful upscale prompt',
      [
        {
          draftId: 'new_1',
          key: '',
          label: 'Luxury Watches',
          isBuiltin: false,
          isDefaultFallback: false,
          isNew: true,
          keywordsText: '   ',
          lifestyle: 'Place watch on stone',
          additional1: 'Studio angle 1',
          additional2: '',
          additional3: '',
        },
        ...editable,
      ],
      '',
    );
    assert.match(badCustom.error, /requires at least one GPC match keyword/i);
    assert.equal(badCustom.payload, null);

    // Empty Additional Prompt 1 must fail validation.
    const missingAdd1 = TEST_ONLY.buildPromptSavePayload(
      'Faithful upscale prompt',
      [
        {
          draftId: 'new_2',
          key: '',
          label: 'Watches',
          isBuiltin: false,
          isDefaultFallback: false,
          isNew: true,
          keywordsText: '201, watches',
          lifestyle: 'Place watch on stone',
          additional1: ' ',
          additional2: 'Optional angle 2',
          additional3: '',
        },
      ],
      '',
    );
    assert.match(missingAdd1.error, /Additional Image Prompt 1 is required/i);
    assert.equal(missingAdd1.payload, null);
  });

  it('preserves other unsaved modal edits and new drafts on single-target reset', () => {
    const currentCategories = [
      {
        draftId: 'new_cat_1',
        key: '',
        label: 'Unsaved Custom Draft',
        isBuiltin: false,
        isDefaultFallback: false,
        isNew: true,
        keywordsText: 'wine',
        lifestyle: 'Draft lifestyle',
        additional1: 'Draft angle 1',
        additional2: '',
        additional3: '',
      },
      {
        draftId: 'apparel_accessories',
        key: 'apparel_accessories',
        label: 'Edited Apparel',
        isBuiltin: true,
        isDefaultFallback: false,
        isNew: false,
        keywordsText: 'apparel',
        lifestyle: 'Edited apparel lifestyle',
        additional1: 'Edited apparel studio',
        additional2: '',
        additional3: '',
      },
      {
        draftId: 'general_retail',
        key: 'general_retail',
        label: 'Edited General',
        isBuiltin: true,
        isDefaultFallback: true,
        isNew: false,
        keywordsText: '',
        lifestyle: 'Edited general lifestyle',
        additional1: 'Edited general studio',
        additional2: '',
        additional3: '',
      },
    ];
    const serverPrompts = {
      upscalePrompt: 'Default Upscale',
      categories: [
        {
          key: 'apparel_accessories',
          label: 'Apparel, Footwear, Bags & Accessories',
          isBuiltin: true,
          isDefaultFallback: false,
          keywords: ['apparel & accessories'],
          lifestyle: 'Default apparel lifestyle',
          additional: ['Default apparel studio'],
        },
        {
          key: 'general_retail',
          label: 'General Retail',
          isBuiltin: true,
          isDefaultFallback: true,
          keywords: [],
          lifestyle: 'Default general lifestyle',
          additional: ['Default general studio'],
        },
      ],
    };

    // Resetting a single built-in preserves unsaved upscale prompt, new draft,
    // and edits to other built-in categories.
    const singleReset = TEST_ONLY.mergePromptResetIntoDrafts(
      'Unsaved Upscale Edit',
      currentCategories,
      serverPrompts,
      'apparel_accessories',
    );
    assert.equal(singleReset.upscalePrompt, 'Unsaved Upscale Edit');
    assert.equal(singleReset.categories.length, 3);
    assert.equal(singleReset.categories[0]?.label, 'Unsaved Custom Draft');
    assert.equal(
      singleReset.categories[1]?.label,
      'Apparel, Footwear, Bags & Accessories',
    );
    assert.equal(singleReset.categories[2]?.label, 'Edited General');

    // Resetting upscale only preserves all category edits and drafts.
    const upscaleReset = TEST_ONLY.mergePromptResetIntoDrafts(
      'Unsaved Upscale Edit',
      currentCategories,
      serverPrompts,
      'upscale',
    );
    assert.equal(upscaleReset.upscalePrompt, 'Default Upscale');
    assert.equal(upscaleReset.categories[0]?.label, 'Unsaved Custom Draft');
    assert.equal(upscaleReset.categories[1]?.label, 'Edited Apparel');
  });
});
