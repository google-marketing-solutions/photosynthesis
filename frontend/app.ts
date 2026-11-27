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

type ToastVariant = 'info' | 'success' | 'error';
type SourceMode = 'csv' | 'sheet';
type PilotStep = 'upscale' | 'generate';

interface AppServerConfig {
  readonly projectId: string;
  readonly storageTtlDays: number;
  readonly serviceAccountEmail: string;
}

interface SchemaColumnSpec {
  readonly name: string;
  readonly requirement: string;
  readonly aliases: readonly string[];
  readonly description: string;
}

interface RunListItem {
  readonly runId: string;
  readonly validRows: number;
  readonly targetSize: string;
}

interface ValidationIssue {
  readonly severity: string;
  readonly rowNumber: number;
  readonly column: string;
  readonly skuId: string;
  readonly message: string;
  readonly suggestion: string;
}

interface ValidationSummary {
  readonly valid: boolean;
  readonly totalRows: number;
  readonly validRows: number;
  readonly errorCount: number;
  readonly warningCount: number;
  readonly skippedRows: number;
  readonly matchedColumns: ReadonlyMap<string, string>;
  readonly extraColumns: readonly string[];
  readonly errors: readonly ValidationIssue[];
  readonly warnings: readonly ValidationIssue[];
}

interface ProfileCount {
  readonly label: string;
  readonly count: number;
}

interface GapAuditSummary {
  readonly totalSkus: number;
  readonly reachableSkus: number;
  readonly excludedMainSkus: number;
  readonly atRisk500Skus: number;
  readonly upscaleCandidates: number;
  readonly uniqueUpscaleTasks: number;
  readonly totalNetAdditionalImages: number;
  readonly additionalCandidates: number;
  readonly lifestyleCandidates: number;
  readonly excludedLifestyleSkus: number;
  readonly totalDeliverableImages: number;
  readonly estimatedPilotOnlineUsd: number;
  readonly estimatedTotalBatchUsd: number;
  readonly profileDistribution: readonly ProfileCount[];
}

interface RunMetadata {
  readonly runId: string;
  readonly sourceLabel: string;
  readonly targetWidth: number;
  readonly targetHeight: number;
  readonly fitMode: string;
  readonly upscaleModel: string;
  readonly generationModel: string;
  readonly probed: boolean;
  readonly validation: ValidationSummary | null;
  readonly gaps: GapAuditSummary | null;
}

interface PilotUpscaleItem {
  readonly id: string;
  readonly title: string;
  readonly status: string;
  readonly model: string;
  readonly apiSec: number;
  readonly costUsd: number;
  readonly error: string;
  readonly srcArtifactPath: string;
  readonly outArtifactPath: string;
  readonly srcDims: readonly number[];
  readonly outDims: readonly number[];
}

interface PilotUpscaleResult {
  readonly model: string;
  readonly count: number;
  readonly okCount: number;
  readonly wallSec: number;
  readonly totalCostUsd: number;
  readonly results: readonly PilotUpscaleItem[];
}

interface PilotGeneratedAsset {
  readonly assetType: string;
  readonly status: string;
  readonly apiSec: number;
  readonly costUsd: number;
  readonly error: string;
  readonly outArtifactPath: string;
}

interface PilotGenerateSku {
  readonly id: string;
  readonly title: string;
  readonly profileLabel: string;
  readonly promptProfile: string;
  readonly srcArtifactPath: string;
  readonly srcDims: readonly number[];
  readonly assets: readonly PilotGeneratedAsset[];
}

interface PilotGenerateResult {
  readonly model: string;
  readonly count: number;
  readonly okAssets: number;
  readonly wallSec: number;
  readonly totalCostUsd: number;
  readonly results: readonly PilotGenerateSku[];
}

interface BatchShardInfo {
  readonly shard: number;
  readonly state: string;
  readonly requestCount: number;
}

interface BatchStepInfo {
  readonly code: string;
  readonly jobs: readonly BatchShardInfo[];
}

interface ManifestInfo {
  readonly relPath: string;
  readonly rowCount: number;
}

interface ZipArchiveInfo {
  readonly filename: string;
  readonly relPath: string;
  readonly imageCount: number;
  readonly sizeBytes: number;
}

interface ExportSummary {
  readonly mainUpscaledOk: number;
  readonly additionalOk: number;
  readonly lifestyleOk: number;
  readonly totalFailed: number;
  readonly totalCostUsd: number;
  readonly upscaleBatch: BatchStepInfo | null;
  readonly generateBatch: BatchStepInfo | null;
  readonly manifest: ManifestInfo | null;
  readonly zipFiles: readonly ZipArchiveInfo[];
  readonly finalImagesGcsPrefix: string;
}

interface RunDetailResponse {
  readonly run: RunMetadata;
  readonly pilotUpscale: PilotUpscaleResult | null;
  readonly pilotGenerate: PilotGenerateResult | null;
  readonly exportSummary: ExportSummary | null;
  readonly workerStatus: string;
  readonly workerError: string;
}

interface WizardState {
  sourceMode: SourceMode;
  selectedFile: File | null;
  activeRunId: string;
  pendingConfirmAction: (() => Promise<void>) | null;
  probeTimerId: number | null;
}

class ApiRequestError extends Error {
  readonly status: number;
  readonly payload: ReadonlyMap<string, unknown>;

  constructor(
    message: string,
    status: number,
    payload: ReadonlyMap<string, unknown>,
  ) {
    super(message);
    this.name = 'ApiRequestError';
    this.status = status;
    this.payload = payload;
  }
}

const TOAST_DURATION_MS = 4500;
const PROBE_POLL_INTERVAL_MS = 2500;
const PROBE_MAX_ATTEMPTS = 60;
const MAX_DISPLAYED_ISSUES = 100;
const DEFAULT_PILOT_COUNT = 5;

const RESETTABLE_PANEL_IDS: readonly string[] = [
  'validation-card',
  'gaps-card',
  'preflight-result',
  'pilot-upscale-gallery-card',
  'pilot-generate-gallery-card',
  'upscale-batch-status-box',
  'gen-batch-status-box',
  'deliverables-section',
];

const wizardState: WizardState = {
  sourceMode: 'csv',
  selectedFile: null,
  activeRunId: '',
  pendingConfirmAction: null,
  probeTimerId: null,
};

let initialized = false;

/**
 * Initializes the Photosynthesis 4-step wizard UI, binding DOM event listeners
 * and loading server configuration, schema metadata, and existing catalog runs.
 */
export function initPhotosynthesisApp(): void {
  if (initialized) return;
  initialized = true;
  bindEvents();
  void loadConfigAndSchema();
}

function toFieldMap(value: unknown): Map<string, unknown> {
  const fields = new Map<string, unknown>();
  if (typeof value === 'object' && value !== null && !Array.isArray(value)) {
    for (const pair of Object.entries(value)) {
      const entryValue: unknown = pair[1];
      fields.set(pair[0], entryValue);
    }
  }
  return fields;
}

function readString(
  fields: ReadonlyMap<string, unknown>,
  key: string,
  fallback = '',
): string {
  const value = fields.get(key);
  return typeof value === 'string' ? value : fallback;
}

function readNumber(
  fields: ReadonlyMap<string, unknown>,
  key: string,
  fallback = 0,
): number {
  const value = fields.get(key);
  return typeof value === 'number' && Number.isFinite(value) ? value : fallback;
}

function readBoolean(
  fields: ReadonlyMap<string, unknown>,
  key: string,
  fallback = false,
): boolean {
  const value = fields.get(key);
  return typeof value === 'boolean' ? value : fallback;
}

function readArray(
  fields: ReadonlyMap<string, unknown>,
  key: string,
): readonly unknown[] {
  const value = fields.get(key);
  return Array.isArray(value) ? value : [];
}

function readStringArray(
  fields: ReadonlyMap<string, unknown>,
  key: string,
): readonly string[] {
  const items: string[] = [];
  for (const entry of readArray(fields, key)) {
    if (typeof entry === 'string') {
      items.push(entry);
    }
  }
  return items;
}

function readNumberArray(
  fields: ReadonlyMap<string, unknown>,
  key: string,
): readonly number[] {
  const items: number[] = [];
  for (const entry of readArray(fields, key)) {
    if (typeof entry === 'number' && Number.isFinite(entry)) {
      items.push(entry);
    }
  }
  return items;
}

function readMapOrNull(
  fields: ReadonlyMap<string, unknown>,
  key: string,
): Map<string, unknown> | null {
  const value = fields.get(key);
  if (typeof value === 'object' && value !== null && !Array.isArray(value)) {
    return toFieldMap(value);
  }
  return null;
}

function parsePositiveInt(raw: string, fallback: number): number {
  const trimmed = raw.trim();
  if (!trimmed) return fallback;
  const parsed = Number(trimmed);
  if (!Number.isInteger(parsed) || parsed <= 0) {
    return fallback;
  }
  return parsed;
}

function readErrorMessage(err: unknown): string {
  if (err instanceof Error) {
    return err.message;
  }
  throw err;
}

function parseServerConfig(
  fields: ReadonlyMap<string, unknown>,
): AppServerConfig {
  return {
    projectId: readString(fields, 'project_id'),
    storageTtlDays: readNumber(fields, 'storage_ttl_days'),
    serviceAccountEmail: readString(fields, 'service_account_email'),
  };
}

function parseSchemaColumns(rawColumns: unknown): readonly SchemaColumnSpec[] {
  if (!Array.isArray(rawColumns)) return [];
  const columns: SchemaColumnSpec[] = [];
  for (const entry of rawColumns) {
    const colMap = toFieldMap(entry);
    columns.push({
      name: readString(colMap, 'name'),
      requirement: readString(colMap, 'requirement'),
      aliases: readStringArray(colMap, 'aliases'),
      description: readString(colMap, 'description'),
    });
  }
  return columns;
}

function parseRunList(rawRuns: unknown): readonly RunListItem[] {
  if (!Array.isArray(rawRuns)) return [];
  const runs: RunListItem[] = [];
  for (const entry of rawRuns) {
    const runMap = toFieldMap(entry);
    runs.push({
      runId: readString(runMap, 'run_id'),
      validRows: readNumber(runMap, 'valid_rows'),
      targetSize: readString(runMap, 'target_size'),
    });
  }
  return runs;
}

function parseValidationIssues(
  rawIssues: readonly unknown[],
): readonly ValidationIssue[] {
  const issues: ValidationIssue[] = [];
  for (const entry of rawIssues) {
    const issueMap = toFieldMap(entry);
    issues.push({
      severity: readString(issueMap, 'severity'),
      rowNumber: readNumber(issueMap, 'row_number'),
      column: readString(issueMap, 'column'),
      skuId: readString(issueMap, 'sku_id'),
      message: readString(issueMap, 'message'),
      suggestion: readString(issueMap, 'suggestion'),
    });
  }
  return issues;
}

function parseValidationSummary(
  fields: ReadonlyMap<string, unknown>,
): ValidationSummary {
  const matchedMap = new Map<string, string>();
  const rawMatched = readMapOrNull(fields, 'matched_columns');
  if (rawMatched != null) {
    for (const [canonical, sourceHeader] of rawMatched.entries()) {
      if (typeof sourceHeader === 'string') {
        matchedMap.set(canonical, sourceHeader);
      }
    }
  }
  return {
    valid: readBoolean(fields, 'valid'),
    totalRows: readNumber(fields, 'total_rows'),
    validRows: readNumber(fields, 'valid_rows'),
    errorCount: readNumber(fields, 'error_count'),
    warningCount: readNumber(fields, 'warning_count'),
    skippedRows: readNumber(fields, 'skipped_rows'),
    matchedColumns: matchedMap,
    extraColumns: readStringArray(fields, 'extra_columns'),
    errors: parseValidationIssues(readArray(fields, 'errors')),
    warnings: parseValidationIssues(readArray(fields, 'warnings')),
  };
}

function parseGapAuditSummary(
  fields: ReadonlyMap<string, unknown>,
): GapAuditSummary {
  const costMap = readMapOrNull(fields, 'cost_estimate_usd');
  const profiles: ProfileCount[] = [];
  for (const entry of readArray(fields, 'profile_distribution')) {
    const profileMap = toFieldMap(entry);
    profiles.push({
      label: readString(profileMap, 'label'),
      count: readNumber(profileMap, 'count'),
    });
  }
  return {
    totalSkus: readNumber(fields, 'total_skus'),
    reachableSkus: readNumber(fields, 'reachable_skus'),
    excludedMainSkus: readNumber(fields, 'excluded_main_skus'),
    atRisk500Skus: readNumber(fields, 'at_risk_500_skus'),
    upscaleCandidates: readNumber(fields, 'upscale_candidates'),
    uniqueUpscaleTasks: readNumber(fields, 'unique_upscale_tasks'),
    totalNetAdditionalImages: readNumber(fields, 'total_net_additional_images'),
    additionalCandidates: readNumber(fields, 'additional_candidates'),
    lifestyleCandidates: readNumber(fields, 'lifestyle_candidates'),
    excludedLifestyleSkus: readNumber(fields, 'excluded_lifestyle_skus'),
    totalDeliverableImages: readNumber(fields, 'total_deliverable_images'),
    estimatedPilotOnlineUsd:
      costMap != null ? readNumber(costMap, 'estimated_pilot_online_usd') : 0,
    estimatedTotalBatchUsd:
      costMap != null ? readNumber(costMap, 'estimated_total_batch_usd') : 0,
    profileDistribution: profiles,
  };
}

function parseRunMetadata(fields: ReadonlyMap<string, unknown>): RunMetadata {
  const validationMap = readMapOrNull(fields, 'validation');
  const gapsMap = readMapOrNull(fields, 'gaps');
  return {
    runId: readString(fields, 'run_id'),
    sourceLabel: readString(fields, 'source_label'),
    targetWidth: readNumber(fields, 'target_w'),
    targetHeight: readNumber(fields, 'target_h'),
    fitMode: readString(fields, 'fit_mode'),
    upscaleModel: readString(fields, 'upscale_model'),
    generationModel: readString(fields, 'generation_model'),
    probed: readBoolean(fields, 'probed'),
    validation:
      validationMap != null ? parseValidationSummary(validationMap) : null,
    gaps: gapsMap != null ? parseGapAuditSummary(gapsMap) : null,
  };
}

function parsePilotUpscale(
  fields: ReadonlyMap<string, unknown>,
): PilotUpscaleResult {
  const items: PilotUpscaleItem[] = [];
  for (const entry of readArray(fields, 'results')) {
    const itemMap = toFieldMap(entry);
    items.push({
      id: readString(itemMap, 'id'),
      title: readString(itemMap, 'title'),
      status: readString(itemMap, 'status'),
      model: readString(itemMap, 'model'),
      apiSec: readNumber(itemMap, 'api_sec'),
      costUsd: readNumber(itemMap, 'cost_usd'),
      error: readString(itemMap, 'error'),
      srcArtifactPath: readString(itemMap, 'src_artifact_path'),
      outArtifactPath: readString(itemMap, 'out_artifact_path'),
      srcDims: readNumberArray(itemMap, 'src_dims'),
      outDims: readNumberArray(itemMap, 'out_dims'),
    });
  }
  return {
    model: readString(fields, 'model'),
    count: readNumber(fields, 'count'),
    okCount: readNumber(fields, 'ok_count'),
    wallSec: readNumber(fields, 'wall_sec'),
    totalCostUsd: readNumber(fields, 'total_cost_usd'),
    results: items,
  };
}

function parsePilotGenerate(
  fields: ReadonlyMap<string, unknown>,
): PilotGenerateResult {
  const skus: PilotGenerateSku[] = [];
  for (const entry of readArray(fields, 'results')) {
    const skuMap = toFieldMap(entry);
    const assets: PilotGeneratedAsset[] = [];
    for (const assetEntry of readArray(skuMap, 'assets')) {
      const assetMap = toFieldMap(assetEntry);
      assets.push({
        assetType: readString(assetMap, 'asset_type'),
        status: readString(assetMap, 'status'),
        apiSec: readNumber(assetMap, 'api_sec'),
        costUsd: readNumber(assetMap, 'cost_usd'),
        error: readString(assetMap, 'error'),
        outArtifactPath: readString(assetMap, 'out_artifact_path'),
      });
    }
    skus.push({
      id: readString(skuMap, 'id'),
      title: readString(skuMap, 'title'),
      profileLabel: readString(skuMap, 'profile_label'),
      promptProfile: readString(skuMap, 'prompt_profile'),
      srcArtifactPath: readString(skuMap, 'src_artifact_path'),
      srcDims: readNumberArray(skuMap, 'src_dims'),
      assets,
    });
  }
  return {
    model: readString(fields, 'model'),
    count: readNumber(fields, 'count'),
    okAssets: readNumber(fields, 'ok_assets'),
    wallSec: readNumber(fields, 'wall_sec'),
    totalCostUsd: readNumber(fields, 'total_cost_usd'),
    results: skus,
  };
}

function parseBatchStepInfo(
  fields: ReadonlyMap<string, unknown>,
): BatchStepInfo {
  const jobs: BatchShardInfo[] = [];
  for (const entry of readArray(fields, 'jobs')) {
    const jobMap = toFieldMap(entry);
    jobs.push({
      shard: readNumber(jobMap, 'shard'),
      state: readString(jobMap, 'state'),
      requestCount: readNumber(jobMap, 'request_count'),
    });
  }
  return {
    code: readString(fields, 'code', 'not_submitted'),
    jobs,
  };
}

function parseExportSummary(
  fields: ReadonlyMap<string, unknown>,
): ExportSummary {
  const countsMap = readMapOrNull(fields, 'counts');
  const upscaleMap = readMapOrNull(fields, 'upscale_batch');
  const generateMap = readMapOrNull(fields, 'generate_batch');
  const manifestMap = readMapOrNull(fields, 'manifest');
  const zipsContainer = readMapOrNull(fields, 'zips');
  const zipFiles: ZipArchiveInfo[] = [];
  if (zipsContainer != null) {
    for (const entry of readArray(zipsContainer, 'zip_files')) {
      const zipMap = toFieldMap(entry);
      zipFiles.push({
        filename: readString(zipMap, 'filename'),
        relPath: readString(zipMap, 'rel_path'),
        imageCount: readNumber(zipMap, 'image_count'),
        sizeBytes: readNumber(zipMap, 'size_bytes'),
      });
    }
  }
  return {
    mainUpscaledOk:
      countsMap != null ? readNumber(countsMap, 'main_upscaled_ok') : 0,
    additionalOk:
      countsMap != null ? readNumber(countsMap, 'additional_ok') : 0,
    lifestyleOk: countsMap != null ? readNumber(countsMap, 'lifestyle_ok') : 0,
    totalFailed: countsMap != null ? readNumber(countsMap, 'total_failed') : 0,
    totalCostUsd: readNumber(fields, 'total_cost_usd'),
    upscaleBatch: upscaleMap != null ? parseBatchStepInfo(upscaleMap) : null,
    generateBatch: generateMap != null ? parseBatchStepInfo(generateMap) : null,
    manifest:
      manifestMap != null
        ? {
            relPath: readString(manifestMap, 'rel_path'),
            rowCount: readNumber(manifestMap, 'row_count'),
          }
        : null,
    zipFiles,
    finalImagesGcsPrefix: readString(fields, 'final_images_gcs_prefix'),
  };
}

function parseRunDetail(
  fields: ReadonlyMap<string, unknown>,
): RunDetailResponse | null {
  const runMap = readMapOrNull(fields, 'run');
  if (runMap == null) return null;
  const pilotUpscaleMap = readMapOrNull(fields, 'pilot_upscale');
  const pilotGenerateMap = readMapOrNull(fields, 'pilot_generate');
  const exportMap = readMapOrNull(fields, 'export_summary');
  const workerMap = readMapOrNull(fields, 'worker_status');
  return {
    run: parseRunMetadata(runMap),
    pilotUpscale:
      pilotUpscaleMap != null ? parsePilotUpscale(pilotUpscaleMap) : null,
    pilotGenerate:
      pilotGenerateMap != null ? parsePilotGenerate(pilotGenerateMap) : null,
    exportSummary: exportMap != null ? parseExportSummary(exportMap) : null,
    workerStatus: workerMap != null ? readString(workerMap, 'status') : '',
    workerError: workerMap != null ? readString(workerMap, 'error') : '',
  };
}

function getInputElement(id: string): HTMLInputElement | null {
  const node = document.getElementById(id);
  return node instanceof HTMLInputElement ? node : null;
}

function getSelectElement(id: string): HTMLSelectElement | null {
  const node = document.getElementById(id);
  return node instanceof HTMLSelectElement ? node : null;
}

function getButtonElement(id: string): HTMLButtonElement | null {
  const node = document.getElementById(id);
  return node instanceof HTMLButtonElement ? node : null;
}

function getImageElement(id: string): HTMLImageElement | null {
  const node = document.getElementById(id);
  return node instanceof HTMLImageElement ? node : null;
}

function getControlValue(id: string): string {
  const node = document.getElementById(id);
  if (node instanceof HTMLInputElement || node instanceof HTMLSelectElement) {
    return node.value;
  }
  return '';
}

function setControlValue(id: string, value: string): void {
  const node = document.getElementById(id);
  if (node instanceof HTMLInputElement || node instanceof HTMLSelectElement) {
    node.value = value;
  }
}

function isCheckboxChecked(id: string): boolean {
  return getInputElement(id)?.checked ?? false;
}

function createEl(
  tag: string,
  attrs: Readonly<Record<string, string>> = {},
  text = '',
): HTMLElement {
  const node = document.createElement(tag);
  for (const [attrKey, attrValue] of Object.entries(attrs)) {
    if (attrKey === 'className') {
      node.className = attrValue;
    } else {
      node.setAttribute(attrKey, attrValue);
    }
  }
  if (text) {
    node.textContent = text;
  }
  return node;
}

function createDownloadLink(
  href: string,
  className: string,
  label: string,
): HTMLAnchorElement {
  const link = document.createElement('a');
  link.className = className;
  link.href = href;
  link.download = '';
  link.textContent = label;
  return link;
}

function showToast(message: string, variant: ToastVariant = 'info'): void {
  const container = document.getElementById('toast-container');
  if (!container) return;
  const toast = createEl('div', {className: `toast ${variant}`}, message);
  container.appendChild(toast);
  window.setTimeout(() => {
    toast.remove();
  }, TOAST_DURATION_MS);
}

async function parseJsonBody(resp: Response): Promise<Map<string, unknown>> {
  try {
    const parsed: unknown = await resp.json();
    return toFieldMap(parsed);
  } catch (err) {
    // Non-JSON responses (for example 502/504 gateway HTML) fall back to an
    // empty field map so the caller still reports the HTTP status code.
    if (err instanceof SyntaxError) {
      return new Map<string, unknown>();
    }
    throw err;
  }
}

async function apiFetch(
  url: string,
  options: RequestInit = {},
): Promise<Map<string, unknown>> {
  const resp = await fetch(url, options);
  const payload = await parseJsonBody(resp);
  if (!resp.ok) {
    const detail = payload.get('detail');
    const message = typeof detail === 'string' ? detail : `HTTP ${resp.status}`;
    throw new ApiRequestError(message, resp.status, payload);
  }
  return payload;
}

function clearProbeTimer(): void {
  if (wizardState.probeTimerId != null) {
    window.clearTimeout(wizardState.probeTimerId);
    wizardState.probeTimerId = null;
  }
}

function setStep(stepNum: number): void {
  for (const button of document.querySelectorAll('.step-tab')) {
    const tabStep = parsePositiveInt(button.getAttribute('data-step') ?? '', 0);
    button.classList.toggle('active', tabStep === stepNum);
  }
  for (let stepIdx = 1; stepIdx <= 4; stepIdx++) {
    const panel = document.getElementById(`panel-step-${stepIdx}`);
    if (!panel) continue;
    panel.classList.toggle('hidden', stepIdx !== stepNum);
    panel.classList.toggle('active', stepIdx === stepNum);
  }
}

function setSourceMode(mode: SourceMode): void {
  wizardState.sourceMode = mode;
  for (const tab of document.querySelectorAll('.source-tab')) {
    const isActive = tab.getAttribute('data-source') === mode;
    tab.classList.toggle('active', isActive);
    tab.setAttribute('aria-selected', String(isActive));
  }
  document
    .getElementById('source-csv')
    ?.classList.toggle('hidden', mode !== 'csv');
  document
    .getElementById('source-sheet')
    ?.classList.toggle('hidden', mode !== 'sheet');
}

function formatBytes(bytes: number): string {
  if (bytes <= 0) return '0 B';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function openLightbox(src: string, caption: string): void {
  const modal = document.getElementById('lightbox-modal');
  const img = getImageElement('lightbox-img');
  const captionEl = document.getElementById('lightbox-caption');
  if (!modal || !img || !captionEl) return;
  captionEl.textContent = caption;
  img.src = src;
  modal.classList.remove('hidden');
}

function openConfirmModal(
  title: string,
  body: string,
  onConfirm: () => Promise<void>,
): void {
  const titleEl = document.getElementById('confirm-title');
  const bodyEl = document.getElementById('confirm-body');
  const modal = document.getElementById('confirm-modal');
  if (!titleEl || !bodyEl || !modal) return;
  titleEl.textContent = title;
  bodyEl.textContent = body;
  wizardState.pendingConfirmAction = onConfirm;
  modal.classList.remove('hidden');
}

function closeConfirmModal(): void {
  wizardState.pendingConfirmAction = null;
  document.getElementById('confirm-modal')?.classList.add('hidden');
}

async function fetchRunsOrEmpty(): Promise<readonly RunListItem[]> {
  try {
    const payload = await apiFetch('/api/runs');
    return parseRunList(payload.get('runs'));
  } catch (err) {
    if (err instanceof Error) {
      return [];
    }
    throw err;
  }
}

async function loadConfigAndSchema(): Promise<void> {
  let cfgPayload: Map<string, unknown>;
  let schemaPayload: Map<string, unknown>;
  let runs: readonly RunListItem[];
  try {
    [cfgPayload, schemaPayload, runs] = await Promise.all([
      apiFetch('/api/config'),
      apiFetch('/api/schema'),
      fetchRunsOrEmpty(),
    ]);
  } catch (err) {
    showToast(
      `Failed loading server config: ${readErrorMessage(err)}`,
      'error',
    );
    return;
  }

  const serverConfig = parseServerConfig(cfgPayload);

  const badges = document.getElementById('env-badges');
  if (badges) {
    badges.replaceChildren();
    if (serverConfig.projectId) {
      badges.appendChild(
        createEl(
          'span',
          {className: 'pill pill-info'},
          `GCP: ${serverConfig.projectId}`,
        ),
      );
    }
    if (serverConfig.storageTtlDays > 0) {
      badges.appendChild(
        createEl(
          'span',
          {className: 'pill pill-neutral'},
          `TTL: ${serverConfig.storageTtlDays}d`,
        ),
      );
    }
  }

  const saEl = document.getElementById('sa-email-display');
  if (saEl) {
    saEl.textContent =
      serverConfig.serviceAccountEmail ||
      'Set SERVICE_ACCOUNT_EMAIL in Cloud Run environment';
  }

  const tbody = document.getElementById('schema-table-body');
  if (tbody) {
    tbody.replaceChildren();
    for (const column of parseSchemaColumns(schemaPayload.get('columns'))) {
      const row = createEl('tr');
      const nameCell = createEl('td');
      nameCell.appendChild(createEl('code', {}, column.name));
      row.appendChild(nameCell);

      let pillClass = 'pill pill-neutral';
      if (column.requirement === 'required') {
        pillClass = 'pill pill-error';
      } else if (column.requirement === 'recommended') {
        pillClass = 'pill pill-warn';
      }
      const reqCell = createEl('td');
      reqCell.appendChild(
        createEl('span', {className: pillClass}, column.requirement),
      );
      row.appendChild(reqCell);

      row.appendChild(createEl('td', {}, column.aliases.join(', ')));
      row.appendChild(createEl('td', {}, column.description));
      tbody.appendChild(row);
    }
  }

  renderRunSelector(runs);
}

function renderRunSelector(runs: readonly RunListItem[]): void {
  const select = getSelectElement('run-select');
  if (!select) return;
  const previousRunId = wizardState.activeRunId;
  select.replaceChildren();

  const defaultOption = document.createElement('option');
  defaultOption.value = '';
  defaultOption.textContent = '+ New Catalog Run';
  select.appendChild(defaultOption);

  for (const run of runs) {
    const option = document.createElement('option');
    option.value = run.runId;
    option.textContent = `${run.runId} (${run.validRows} SKUs · ${run.targetSize})`;
    if (run.runId === previousRunId) {
      option.selected = true;
    }
    select.appendChild(option);
  }
}

function buildInputFormData(): FormData | null {
  const formData = new FormData();
  if (wizardState.sourceMode === 'csv') {
    if (!wizardState.selectedFile) {
      showToast('Please select a CSV or TSV file first.', 'error');
      return null;
    }
    formData.append('file', wizardState.selectedFile);
  } else {
    const sheetUrl = getControlValue('sheet-url-input').trim();
    const sheetTab = getControlValue('sheet-tab-input').trim();
    if (!sheetUrl) {
      showToast('Please enter a Google Sheet URL or ID.', 'error');
      return null;
    }
    formData.append('sheet_url', sheetUrl);
    formData.append('sheet_tab', sheetTab);
  }
  formData.append('target_size', getControlValue('target-size-select'));
  formData.append('fit_mode', getControlValue('fit-mode-select'));
  formData.append('upscale_model', getControlValue('upscale-model-select'));
  formData.append('generation_model', getControlValue('gen-model-select'));
  formData.append('auto_probe', 'true');
  return formData;
}

function renderValidation(validation: ValidationSummary, runId = ''): void {
  const card = document.getElementById('validation-card');
  card?.classList.remove('hidden');

  const summary = document.getElementById('validation-summary-text');
  if (summary) {
    summary.textContent = validation.valid
      ? `Passed: ${validation.validRows} valid SKU(s) out of ` +
        `${validation.totalRows} row(s) (${validation.errorCount} row ` +
        `error(s), ${validation.warningCount} warning(s), ` +
        `${validation.skippedRows} skipped).`
      : `Blocked: ${validation.errorCount} error(s), ` +
        `${validation.warningCount} warning(s).`;
  }

  const actions = document.getElementById('validation-actions');
  if (actions) {
    actions.replaceChildren();
    if (runId && (validation.errorCount > 0 || validation.warningCount > 0)) {
      actions.appendChild(
        createDownloadLink(
          `/api/runs/${encodeURIComponent(runId)}/errors-csv`,
          'btn btn-secondary btn-sm',
          'Download Diagnostics CSV',
        ),
      );
    }
  }

  const colBar = document.getElementById('matched-cols-bar');
  if (colBar) {
    colBar.replaceChildren();
    for (const [
      canonical,
      sourceHeader,
    ] of validation.matchedColumns.entries()) {
      colBar.appendChild(
        createEl(
          'span',
          {className: 'pill pill-ok'},
          `${canonical} ← ${sourceHeader}`,
        ),
      );
    }
    for (const extraCol of validation.extraColumns) {
      colBar.appendChild(
        createEl(
          'span',
          {className: 'pill pill-neutral'},
          `ignored: ${extraCol}`,
        ),
      );
    }
  }

  const issues: readonly ValidationIssue[] = [
    ...validation.errors,
    ...validation.warnings,
  ];
  const tableWrap = document.getElementById('issues-table-wrap');
  const tbody = document.getElementById('issues-table-body');
  if (!tableWrap || !tbody) return;
  tbody.replaceChildren();
  if (issues.length === 0) {
    tableWrap.classList.add('hidden');
    return;
  }
  tableWrap.classList.remove('hidden');
  for (const issue of issues.slice(0, MAX_DISPLAYED_ISSUES)) {
    const row = createEl('tr');
    const severityCell = createEl('td');
    const pillClass =
      issue.severity === 'error' ? 'pill pill-error' : 'pill pill-warn';
    severityCell.appendChild(
      createEl('span', {className: pillClass}, issue.severity),
    );
    row.appendChild(severityCell);
    row.appendChild(
      createEl('td', {}, issue.rowNumber > 0 ? String(issue.rowNumber) : '—'),
    );
    row.appendChild(createEl('td', {}, issue.column || '—'));
    row.appendChild(createEl('td', {}, issue.skuId || '—'));

    const messageCell = createEl('td');
    messageCell.appendChild(createEl('div', {}, issue.message));
    if (issue.suggestion) {
      messageCell.appendChild(
        createEl('div', {className: 'muted'}, `Tip: ${issue.suggestion}`),
      );
    }
    row.appendChild(messageCell);
    tbody.appendChild(row);
  }
}

function renderGaps(runMeta: RunMetadata): void {
  const card = document.getElementById('gaps-card');
  const gaps = runMeta.gaps;
  if (!card) return;
  if (gaps == null) {
    card.classList.add('hidden');
    return;
  }
  card.classList.remove('hidden');
  const labelEl = document.getElementById('gaps-run-label');
  if (labelEl) {
    labelEl.textContent =
      `Run ${runMeta.runId} · ${runMeta.sourceLabel} · Target ` +
      `${runMeta.targetWidth}x${runMeta.targetHeight} (${runMeta.fitMode})`;
  }

  const grid = document.getElementById('kpi-grid');
  if (grid) {
    grid.replaceChildren();
    const kpiCards = [
      {
        label: 'Catalog SKUs',
        value: String(gaps.totalSkus),
        sub: `${gaps.reachableSkus} reachable · ${
          gaps.excludedMainSkus
        } main excl.`,
        extraClass: '',
      },
      {
        label: '<500px Jan 2027 Risk',
        value: String(gaps.atRisk500Skus),
        sub: 'GMC disapproval threshold',
        extraClass: gaps.atRisk500Skus > 0 ? 'risk' : '',
      },
      {
        label: 'Main Upscale Needed',
        value: String(gaps.upscaleCandidates),
        sub: `${gaps.uniqueUpscaleTasks} unique image(s)`,
        extraClass: '',
      },
      {
        label: 'Additional Studio Needed',
        value: String(gaps.totalNetAdditionalImages),
        sub: `${gaps.additionalCandidates} SKU(s) (lifestyle reused)`,
        extraClass: '',
      },
      {
        label: 'Lifestyle Needed',
        value: String(gaps.lifestyleCandidates),
        sub: `${gaps.excludedLifestyleSkus} excluded`,
        extraClass: '',
      },
      {
        label: 'Est. Pilot Cost (Online)',
        value: `$${gaps.estimatedPilotOnlineUsd.toFixed(2)}`,
        sub: 'Real-time 1–10 SKU QA',
        extraClass: '',
      },
      {
        label: 'Est. Full Batch (50%)',
        value: `$${gaps.estimatedTotalBatchUsd.toFixed(2)}`,
        sub: `${gaps.totalDeliverableImages} total deliverables`,
        extraClass: 'highlight',
      },
    ];

    for (const kpi of kpiCards) {
      const box = createEl('div', {
        className: `kpi-card ${kpi.extraClass}`.trim(),
      });
      box.appendChild(createEl('div', {className: 'kpi-label'}, kpi.label));
      box.appendChild(createEl('div', {className: 'kpi-value'}, kpi.value));
      box.appendChild(createEl('div', {className: 'kpi-sub'}, kpi.sub));
      grid.appendChild(box);
    }
  }

  const pills = document.getElementById('profile-pills');
  if (pills) {
    pills.replaceChildren();
    for (const profile of gaps.profileDistribution) {
      pills.appendChild(
        createEl(
          'span',
          {className: 'pill pill-info'},
          `${profile.label}: ${profile.count}`,
        ),
      );
    }
  }
}

function buildImageTile(
  src: string,
  label: string,
  zoomTitle: string,
): HTMLElement {
  const tile = createEl('div', {className: 'img-tile'});
  const img = document.createElement('img');
  img.src = src;
  img.alt = label;
  img.loading = 'eager';
  img.addEventListener('click', () => {
    openLightbox(src, `${zoomTitle} — ${label}`);
  });
  tile.appendChild(img);
  const caption = createEl('div', {className: 'img-tile-cap'});
  caption.appendChild(createEl('span', {}, label));
  tile.appendChild(caption);
  return tile;
}

function renderPilotUpscale(pilot: PilotUpscaleResult | null): void {
  const card = document.getElementById('pilot-upscale-gallery-card');
  if (!card) return;
  if (pilot == null || pilot.results.length === 0) {
    card.classList.add('hidden');
    return;
  }
  card.classList.remove('hidden');
  const metaEl = document.getElementById('pilot-upscale-meta');
  if (metaEl) {
    metaEl.textContent =
      `Model: ${pilot.model} · ${pilot.okCount}/${pilot.count} succeeded · ` +
      `${pilot.wallSec}s total · $${pilot.totalCostUsd.toFixed(4)} USD`;
  }

  const gallery = document.getElementById('pilot-upscale-gallery');
  if (!gallery) return;
  gallery.replaceChildren();
  const encodedRunId = encodeURIComponent(wizardState.activeRunId);
  for (const item of pilot.results) {
    const row = createEl('div', {className: 'sku-compare-card'});
    const head = createEl('div', {className: 'sku-compare-head'});
    head.appendChild(createEl('strong', {}, `${item.id} — ${item.title}`));
    const isOk = item.status === 'ok';
    head.appendChild(
      createEl(
        'span',
        {className: isOk ? 'pill pill-ok' : 'pill pill-error'},
        isOk
          ? `${item.apiSec}s · $${item.costUsd.toFixed(4)}`
          : item.error || 'error',
      ),
    );
    row.appendChild(head);

    const strip = createEl('div', {className: 'compare-strip'});
    if (item.srcArtifactPath) {
      strip.appendChild(
        buildImageTile(
          `/api/runs/${encodedRunId}/artifact/${item.srcArtifactPath}`,
          `Original (${item.srcDims.join('x')})`,
          item.title,
        ),
      );
    }
    if (item.outArtifactPath) {
      strip.appendChild(
        buildImageTile(
          `/api/runs/${encodedRunId}/artifact/${item.outArtifactPath}`,
          `${item.model} (${item.outDims.join('x')})`,
          `${item.id} — ${item.model}`,
        ),
      );
    }
    row.appendChild(strip);
    gallery.appendChild(row);
  }
}

function renderPilotGenerate(pilot: PilotGenerateResult | null): void {
  const card = document.getElementById('pilot-generate-gallery-card');
  if (!card) return;
  if (pilot == null || pilot.results.length === 0) {
    card.classList.add('hidden');
    return;
  }
  card.classList.remove('hidden');
  const metaEl = document.getElementById('pilot-generate-meta');
  if (metaEl) {
    metaEl.textContent =
      `Model: ${pilot.model} · ${pilot.okAssets} asset(s) across ` +
      `${pilot.count} SKU(s) · ${pilot.wallSec}s total · ` +
      `$${pilot.totalCostUsd.toFixed(4)} USD`;
  }

  const gallery = document.getElementById('pilot-generate-gallery');
  if (!gallery) return;
  gallery.replaceChildren();
  const encodedRunId = encodeURIComponent(wizardState.activeRunId);
  for (const sku of pilot.results) {
    const row = createEl('div', {className: 'sku-compare-card'});
    const head = createEl('div', {className: 'sku-compare-head'});
    head.appendChild(createEl('strong', {}, `${sku.id} — ${sku.title}`));
    head.appendChild(
      createEl(
        'span',
        {className: 'pill pill-info'},
        sku.profileLabel || sku.promptProfile || 'general_retail',
      ),
    );
    row.appendChild(head);

    const strip = createEl('div', {className: 'compare-strip'});
    if (sku.srcArtifactPath) {
      strip.appendChild(
        buildImageTile(
          `/api/runs/${encodedRunId}/artifact/${sku.srcArtifactPath}`,
          `Original (${sku.srcDims.join('x')})`,
          sku.title,
        ),
      );
    }
    for (const asset of sku.assets) {
      if (asset.status === 'ok' && asset.outArtifactPath) {
        strip.appendChild(
          buildImageTile(
            `/api/runs/${encodedRunId}/artifact/${asset.outArtifactPath}`,
            `${asset.assetType} (${asset.apiSec}s · $${asset.costUsd.toFixed(
              4,
            )})`,
            `${sku.id} — ${asset.assetType}`,
          ),
        );
      } else {
        const failTile = createEl('div', {className: 'img-tile'});
        failTile.appendChild(
          createEl(
            'div',
            {className: 'img-tile-cap'},
            `${asset.assetType}: ${asset.error || 'failed'}`,
          ),
        );
        strip.appendChild(failTile);
      }
    }
    row.appendChild(strip);
    gallery.appendChild(row);
  }
}

function batchCodeToPillClass(code: string): string {
  switch (code) {
    case 'ready':
      return 'pill pill-ok';
    case 'still_running':
      return 'pill pill-info';
    case 'failed':
      return 'pill pill-error';
    default:
      return 'pill pill-neutral';
  }
}

function renderExportSummary(summary: ExportSummary | null): void {
  if (summary == null) return;
  const grid = document.getElementById('export-kpi-grid');
  if (grid) {
    grid.replaceChildren();
    const cards = [
      {
        label: 'Main Upscaled',
        value: String(summary.mainUpscaledOk),
        extraClass: '',
      },
      {
        label: 'Additional Studio',
        value: String(summary.additionalOk),
        extraClass: '',
      },
      {
        label: 'Lifestyle',
        value: String(summary.lifestyleOk),
        extraClass: '',
      },
      {
        label: 'Failed Tasks',
        value: String(summary.totalFailed),
        extraClass: summary.totalFailed > 0 ? 'risk' : '',
      },
      {
        label: 'Total Spend (USD)',
        value: `$${summary.totalCostUsd.toFixed(4)}`,
        extraClass: 'highlight',
      },
    ];
    for (const card of cards) {
      const box = createEl('div', {
        className: `kpi-card ${card.extraClass}`.trim(),
      });
      box.appendChild(createEl('div', {className: 'kpi-label'}, card.label));
      box.appendChild(createEl('div', {className: 'kpi-value'}, card.value));
      grid.appendChild(box);
    }
  }

  const tbody = document.getElementById('batch-jobs-table-body');
  if (tbody) {
    tbody.replaceChildren();
    const stepRows = [
      {name: 'Step 2B: Main Upscaling', info: summary.upscaleBatch},
      {name: 'Step 3B: Additional & Lifestyle', info: summary.generateBatch},
    ];
    for (const stepRow of stepRows) {
      const tr = createEl('tr');
      tr.appendChild(createEl('td', {}, stepRow.name));
      const code = stepRow.info?.code ?? 'not_submitted';
      const stateCell = createEl('td');
      stateCell.appendChild(
        createEl('span', {className: batchCodeToPillClass(code)}, code),
      );
      tr.appendChild(stateCell);

      const jobList = stepRow.info?.jobs ?? [];
      const details =
        jobList.length > 0
          ? jobList
              .map(
                (job) =>
                  `Shard ${job.shard}: ${job.state} (` +
                  `${job.requestCount} reqs)`,
              )
              .join(' · ')
          : 'No Vertex AI Batch job submitted (Pilot / Lanczos only).';
      tr.appendChild(createEl('td', {}, details));
      tbody.appendChild(tr);
    }
  }

  const delivBox = document.getElementById('deliverables-section');
  const links = document.getElementById('deliverables-links');
  if (!delivBox || !links) return;
  links.replaceChildren();
  const manifest = summary.manifest;
  if (manifest == null || !manifest.relPath) {
    delivBox.classList.add('hidden');
    return;
  }

  delivBox.classList.remove('hidden');
  const encodedRunId = encodeURIComponent(wizardState.activeRunId);
  links.appendChild(
    createDownloadLink(
      `/api/runs/${encodedRunId}/artifact/${manifest.relPath}`,
      'btn btn-primary',
      `Download Manifest CSV (${manifest.rowCount} rows)`,
    ),
  );
  for (const zipFile of summary.zipFiles) {
    links.appendChild(
      createDownloadLink(
        `/api/runs/${encodedRunId}/artifact/${zipFile.relPath}`,
        'btn btn-secondary',
        `${zipFile.filename} (${zipFile.imageCount} imgs · ` +
          `${formatBytes(zipFile.sizeBytes)})`,
      ),
    );
  }
  const gcsCmdEl = document.getElementById('gcs-sync-cmd');
  if (gcsCmdEl) {
    gcsCmdEl.textContent =
      `gcloud storage cp -r "${summary.finalImagesGcsPrefix}" ` +
      './photosynthesis_images/';
  }
}

function resetRunPanels(): void {
  for (const id of RESETTABLE_PANEL_IDS) {
    document.getElementById(id)?.classList.add('hidden');
  }
  document.getElementById('export-kpi-grid')?.replaceChildren();
  const jobsBody = document.getElementById('batch-jobs-table-body');
  if (jobsBody) {
    const row = createEl('tr');
    row.appendChild(
      createEl(
        'td',
        {colspan: '3', className: 'muted'},
        'Click "Refresh Status" to poll Vertex AI Batch jobs.',
      ),
    );
    jobsBody.replaceChildren(row);
  }
}

function scheduleProbePoll(runId: string, remainingAttempts: number): void {
  clearProbeTimer();
  if (remainingAttempts <= 0) {
    showToast(
      'Catalog probe is still running in the background; re-select the run ' +
        'shortly.',
      'info',
    );
    return;
  }
  wizardState.probeTimerId = window.setTimeout(() => {
    void pollProbeOnce(runId, remainingAttempts - 1);
  }, PROBE_POLL_INTERVAL_MS);
}

async function pollProbeOnce(
  runId: string,
  remainingAttempts: number,
): Promise<void> {
  if (wizardState.activeRunId !== runId) return;
  let payload: Map<string, unknown>;
  try {
    payload = await apiFetch(`/api/runs/${encodeURIComponent(runId)}`);
  } catch (err) {
    showToast(`Probe status check failed: ${readErrorMessage(err)}`, 'error');
    return;
  }
  if (wizardState.activeRunId !== runId) return;
  const detail = parseRunDetail(payload);
  if (detail == null) return;
  if (detail.run.probed && detail.run.gaps != null) {
    renderGaps(detail.run);
    showToast(`Catalog probing finished (${runId}).`, 'success');
    return;
  }
  if (detail.workerStatus === 'failed') {
    showToast(
      `Background probe failed: ${detail.workerError || 'unknown'}`,
      'error',
    );
    return;
  }
  scheduleProbePoll(runId, remainingAttempts);
}

async function loadRun(runId: string): Promise<void> {
  clearProbeTimer();
  if (!runId) {
    wizardState.activeRunId = '';
    resetRunPanels();
    return;
  }
  let payload: Map<string, unknown>;
  try {
    payload = await apiFetch(`/api/runs/${encodeURIComponent(runId)}`);
  } catch (err) {
    showToast(`Failed loading run: ${readErrorMessage(err)}`, 'error');
    return;
  }
  const detail = parseRunDetail(payload);
  if (detail == null) return;
  wizardState.activeRunId = runId;

  const runMeta = detail.run;
  setControlValue('pilot-upscale-model', runMeta.upscaleModel);
  setControlValue('pilot-gen-model', runMeta.generationModel);
  setControlValue('pilot-fit-mode', runMeta.fitMode);
  setControlValue('batch-upscale-model', runMeta.upscaleModel);
  setControlValue('batch-gen-model', runMeta.generationModel);

  if (runMeta.validation != null) {
    renderValidation(runMeta.validation, runId);
  }
  renderGaps(runMeta);
  renderPilotUpscale(detail.pilotUpscale);
  renderPilotGenerate(detail.pilotGenerate);
  if (detail.exportSummary != null) {
    renderExportSummary(detail.exportSummary);
  }
}

function handleInputError(err: unknown): void {
  if (err instanceof ApiRequestError) {
    const validationMap = readMapOrNull(err.payload, 'validation');
    if (validationMap != null) {
      renderValidation(parseValidationSummary(validationMap));
      showToast(
        'Validation found blocking errors. Review diagnostics below.',
        'error',
      );
      return;
    }
    const detailMap = readMapOrNull(err.payload, 'detail');
    if (detailMap != null) {
      const suggestion = readString(detailMap, 'suggestion');
      const hint = suggestion ? ` ${suggestion}` : '';
      const message = readString(detailMap, 'message', 'Sheet error');
      showToast(`${message}${hint}`, 'error');
      return;
    }
  }
  showToast(readErrorMessage(err) || 'Request failed.', 'error');
}

async function copyElementText(
  elementId: string,
  successMessage: string,
): Promise<void> {
  const text = document.getElementById(elementId)?.textContent ?? '';
  if (!navigator.clipboard || !text) {
    showToast('Clipboard access unavailable.', 'error');
    return;
  }
  try {
    await navigator.clipboard.writeText(text);
    showToast(successMessage, 'success');
  } catch (err) {
    showToast(`Copy failed: ${readErrorMessage(err)}`, 'error');
  }
}

async function handleValidateOnly(): Promise<void> {
  const formData = buildInputFormData();
  if (formData == null) return;
  const button = getButtonElement('validate-only-btn');
  if (button) button.disabled = true;
  try {
    const payload = await apiFetch('/api/validate', {
      method: 'POST',
      body: formData,
    });
    const validationMap = readMapOrNull(payload, 'validation');
    if (validationMap != null) {
      const validation = parseValidationSummary(validationMap);
      renderValidation(validation);
      showToast(
        validation.valid
          ? 'Schema validation passed.'
          : 'Validation found blocking errors.',
        validation.valid ? 'success' : 'error',
      );
    }
  } catch (err) {
    handleInputError(err);
  } finally {
    if (button) button.disabled = false;
  }
}

async function handleCreateRun(): Promise<void> {
  const formData = buildInputFormData();
  if (formData == null) return;
  const button = getButtonElement('create-run-btn');
  if (button) {
    button.disabled = true;
    button.textContent = 'Validating & Probing...';
  }
  try {
    const payload = await apiFetch('/api/runs', {
      method: 'POST',
      body: formData,
    });
    const runMap = readMapOrNull(payload, 'run');
    if (runMap == null) return;
    const runMeta = parseRunMetadata(runMap);
    wizardState.activeRunId = runMeta.runId;
    await loadConfigAndSchema();
    await loadRun(runMeta.runId);
    if (runMeta.probed && runMeta.gaps != null) {
      showToast(`Catalog audited (${runMeta.runId}).`, 'success');
    } else {
      showToast(
        `Run created (${runMeta.runId}); probing images in background...`,
        'info',
      );
      scheduleProbePoll(runMeta.runId, PROBE_MAX_ATTEMPTS);
    }
  } catch (err) {
    handleInputError(err);
  } finally {
    if (button) {
      button.disabled = false;
      button.textContent = 'Validate & Probe Catalog';
    }
  }
}

async function handlePreflightCheck(): Promise<void> {
  if (!wizardState.activeRunId) return;
  const button = getButtonElement('preflight-btn');
  if (button) button.disabled = true;
  let payload: Map<string, unknown>;
  try {
    payload = await apiFetch(
      `/api/runs/${encodeURIComponent(wizardState.activeRunId)}/preflight`,
      {method: 'POST'},
    );
  } catch (err) {
    showToast(`Preflight failed: ${readErrorMessage(err)}`, 'error');
    return;
  } finally {
    if (button) button.disabled = false;
  }

  const box = document.getElementById('preflight-result');
  if (!box) return;
  box.classList.remove('hidden');
  box.replaceChildren();
  const isOk = readBoolean(payload, 'ok');
  box.appendChild(
    createEl(
      'span',
      {className: isOk ? 'pill pill-ok' : 'pill pill-error'},
      isOk ? 'PREFLIGHT OK' : 'ACTION REQUIRED',
    ),
  );
  const modelsMap = readMapOrNull(payload, 'models');
  if (modelsMap != null) {
    for (const [modelName, infoRaw] of modelsMap.entries()) {
      const infoMap = toFieldMap(infoRaw);
      box.appendChild(
        createEl('div', {}, `${modelName}: ${readString(infoMap, 'message')}`),
      );
    }
  }
  const iamMap = readMapOrNull(payload, 'vertex_service_agent_iam');
  const iamMessage = iamMap != null ? readString(iamMap, 'message') : '';
  if (iamMessage) {
    box.appendChild(createEl('div', {}, iamMessage));
  }
}

async function triggerPilot(step: PilotStep): Promise<void> {
  if (!wizardState.activeRunId) {
    showToast('Run Step 1 first to load a catalog.', 'error');
    return;
  }
  const btnId =
    step === 'upscale' ? 'run-pilot-upscale-btn' : 'run-pilot-generate-btn';
  const button = getButtonElement(btnId);
  const originalText = button?.textContent ?? '';
  if (button) {
    button.disabled = true;
    button.textContent = 'Generating Pilot...';
  }
  const model = getControlValue(
    step === 'upscale' ? 'pilot-upscale-model' : 'pilot-gen-model',
  );
  const fitMode = getControlValue('pilot-fit-mode');
  const count = parsePositiveInt(
    getControlValue('pilot-count-input'),
    DEFAULT_PILOT_COUNT,
  );
  let payload: Map<string, unknown>;
  try {
    payload = await apiFetch(
      `/api/runs/${encodeURIComponent(wizardState.activeRunId)}/pilot`,
      {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({
          step,
          model,
          fit_mode: fitMode,
          count,
          async_job: false,
        }),
      },
    );
  } catch (err) {
    showToast(`Pilot failed: ${readErrorMessage(err)}`, 'error');
    return;
  } finally {
    if (button) {
      button.disabled = false;
      button.textContent = originalText;
    }
  }

  const resultMap = readMapOrNull(payload, 'result');
  if (resultMap != null) {
    if (step === 'upscale') {
      renderPilotUpscale(parsePilotUpscale(resultMap));
    } else {
      renderPilotGenerate(parsePilotGenerate(resultMap));
    }
  }
  showToast(`Pilot (${step}) completed.`, 'success');
}

async function handleRefreshStatus(): Promise<void> {
  if (!wizardState.activeRunId) {
    showToast('Select or create a run first.', 'error');
    return;
  }
  const button = getButtonElement('refresh-status-btn');
  if (button) button.disabled = true;
  try {
    const payload = await apiFetch(
      `/api/runs/${encodeURIComponent(wizardState.activeRunId)}/status`,
    );
    const summaryMap = readMapOrNull(payload, 'summary');
    if (summaryMap != null) {
      renderExportSummary(parseExportSummary(summaryMap));
    }
    showToast('Batch status refreshed.', 'success');
  } catch (err) {
    showToast(`Status refresh failed: ${readErrorMessage(err)}`, 'error');
  } finally {
    if (button) button.disabled = false;
  }
}

async function handleTriggerExport(): Promise<void> {
  if (!wizardState.activeRunId) {
    showToast('Select or create a run first.', 'error');
    return;
  }
  const button = getButtonElement('trigger-export-btn');
  if (button) {
    button.disabled = true;
    button.textContent = 'Building ZIPs...';
  }
  try {
    const payload = await apiFetch(
      `/api/runs/${encodeURIComponent(wizardState.activeRunId)}/export`,
      {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({build_zips: true, async_job: false}),
      },
    );
    const resultMap = readMapOrNull(payload, 'result');
    if (resultMap != null) {
      renderExportSummary(parseExportSummary(resultMap));
    }
    showToast('Export complete — deliverables ready below.', 'success');
  } catch (err) {
    showToast(`Export failed: ${readErrorMessage(err)}`, 'error');
  } finally {
    if (button) {
      button.disabled = false;
      button.textContent = 'Unpack & Build ZIPs';
    }
  }
}

async function executePendingConfirmation(): Promise<void> {
  const action = wizardState.pendingConfirmAction;
  closeConfirmModal();
  if (!action) return;
  try {
    await action();
  } catch (err) {
    showToast(`Submission failed: ${readErrorMessage(err)}`, 'error');
  }
}

function promptUpscaleBatch(): void {
  if (!wizardState.activeRunId) {
    showToast('Run Step 1 first.', 'error');
    return;
  }
  const model = getControlValue('batch-upscale-model');
  const scope = getControlValue('batch-upscale-scope');
  const retryOnly = isCheckboxChecked('batch-upscale-retry');
  const forceResubmit = isCheckboxChecked('batch-upscale-force');
  openConfirmModal(
    'Confirm Step 2B Main Image Upscaling Batch',
    `Submit Main Upscaling using model '${model}' (scope: ${scope}, ` +
      `retry_failed_only: ${retryOnly})? Already completed Pilot SKUs ` +
      'will be reused.',
    async () => {
      const payload = await apiFetch(
        `/api/runs/${encodeURIComponent(wizardState.activeRunId)}/batch`,
        {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({
            step: 'upscale',
            confirm: true,
            model,
            scope,
            retry_failed_only: retryOnly,
            force_resubmit: forceResubmit,
            async_job: true,
          }),
        },
      );
      const box = document.getElementById('upscale-batch-status-box');
      if (box) {
        box.classList.remove('hidden');
        box.textContent =
          `Dispatched (${readString(payload, 'mode')}): ` +
          `status=${readString(payload, 'status')}`;
      }
      showToast('Step 2B Batch dispatched.', 'success');
    },
  );
}

function promptGenerateBatch(): void {
  if (!wizardState.activeRunId) {
    showToast('Run Step 1 first.', 'error');
    return;
  }
  const model = getControlValue('batch-gen-model');
  const generateLifestyle = isCheckboxChecked('batch-gen-lifestyle');
  const generateAdditional = isCheckboxChecked('batch-gen-additional');
  const retryOnly = isCheckboxChecked('batch-gen-retry');
  const forceResubmit = isCheckboxChecked('batch-gen-force');
  openConfirmModal(
    'Confirm Step 3B Additional & Lifestyle Batch',
    `Submit Generation Batch using model '${model}' (lifestyle=` +
      `${generateLifestyle}, additional=${generateAdditional}, ` +
      `retry_failed_only=${retryOnly})?`,
    async () => {
      const payload = await apiFetch(
        `/api/runs/${encodeURIComponent(wizardState.activeRunId)}/batch`,
        {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({
            step: 'generate',
            confirm: true,
            model,
            generate_lifestyle: generateLifestyle,
            generate_additional: generateAdditional,
            retry_failed_only: retryOnly,
            force_resubmit: forceResubmit,
            async_job: true,
          }),
        },
      );
      const box = document.getElementById('gen-batch-status-box');
      if (box) {
        box.classList.remove('hidden');
        box.textContent =
          `Dispatched (${readString(payload, 'mode')}): ` +
          `status=${readString(payload, 'status')}`;
      }
      showToast('Step 3B Batch dispatched.', 'success');
    },
  );
}

function setSelectedFile(file: File): void {
  wizardState.selectedFile = file;
  const label = document.getElementById('csv-file-name');
  if (label) {
    label.textContent = `${file.name} (${formatBytes(file.size)})`;
  }
}

function bindEvents(): void {
  for (const button of document.querySelectorAll('.step-tab')) {
    button.addEventListener('click', () => {
      const stepNum = parsePositiveInt(
        button.getAttribute('data-step') ?? '',
        1,
      );
      setStep(stepNum);
    });
  }

  for (const tab of document.querySelectorAll('.source-tab')) {
    tab.addEventListener('click', () => {
      const mode: SourceMode =
        tab.getAttribute('data-source') === 'sheet' ? 'sheet' : 'csv';
      setSourceMode(mode);
    });
  }

  document
    .getElementById('toggle-schema-btn')
    ?.addEventListener('click', () => {
      document.getElementById('schema-drawer')?.classList.toggle('hidden');
    });

  document.getElementById('copy-sa-btn')?.addEventListener('click', () => {
    void copyElementText('sa-email-display', 'Service account email copied.');
  });

  document.getElementById('copy-gcs-cmd-btn')?.addEventListener('click', () => {
    void copyElementText('gcs-sync-cmd', 'gcloud storage command copied.');
  });

  const fileInput = getInputElement('csv-file-input');
  fileInput?.addEventListener('change', (ev) => {
    if (ev.target instanceof HTMLInputElement && ev.target.files?.[0]) {
      setSelectedFile(ev.target.files[0]);
    }
  });

  const dropzone = document.getElementById('dropzone');
  dropzone?.addEventListener('dragover', (ev) => {
    ev.preventDefault();
    dropzone.classList.add('dragover');
  });
  dropzone?.addEventListener('dragleave', () => {
    dropzone.classList.remove('dragover');
  });
  dropzone?.addEventListener('drop', (ev) => {
    ev.preventDefault();
    dropzone.classList.remove('dragover');
    if (ev instanceof DragEvent && ev.dataTransfer?.files?.[0]) {
      setSelectedFile(ev.dataTransfer.files[0]);
    }
  });

  document.getElementById('run-select')?.addEventListener('change', (ev) => {
    if (ev.target instanceof HTMLSelectElement) {
      void loadRun(ev.target.value);
    }
  });

  document
    .getElementById('validate-only-btn')
    ?.addEventListener('click', () => {
      void handleValidateOnly();
    });
  document.getElementById('create-run-btn')?.addEventListener('click', () => {
    void handleCreateRun();
  });
  document.getElementById('preflight-btn')?.addEventListener('click', () => {
    void handlePreflightCheck();
  });

  document.getElementById('go-step-2-btn')?.addEventListener('click', () => {
    setStep(2);
  });
  document.getElementById('go-step-3-btn')?.addEventListener('click', () => {
    setStep(3);
  });

  document
    .getElementById('run-pilot-upscale-btn')
    ?.addEventListener('click', () => {
      void triggerPilot('upscale');
    });
  document
    .getElementById('run-pilot-generate-btn')
    ?.addEventListener('click', () => {
      void triggerPilot('generate');
    });

  document
    .getElementById('submit-upscale-batch-btn')
    ?.addEventListener('click', promptUpscaleBatch);
  document
    .getElementById('submit-gen-batch-btn')
    ?.addEventListener('click', promptGenerateBatch);

  document
    .getElementById('refresh-status-btn')
    ?.addEventListener('click', () => {
      void handleRefreshStatus();
    });
  document
    .getElementById('trigger-export-btn')
    ?.addEventListener('click', () => {
      void handleTriggerExport();
    });

  document
    .getElementById('confirm-cancel-btn')
    ?.addEventListener('click', closeConfirmModal);
  document.getElementById('confirm-ok-btn')?.addEventListener('click', () => {
    void executePendingConfirmation();
  });

  document
    .getElementById('lightbox-close-btn')
    ?.addEventListener('click', () => {
      document.getElementById('lightbox-modal')?.classList.add('hidden');
    });
  document.getElementById('lightbox-modal')?.addEventListener('click', (ev) => {
    if (ev.target instanceof HTMLElement && ev.target.id === 'lightbox-modal') {
      document.getElementById('lightbox-modal')?.classList.add('hidden');
    }
  });
}

/** Internal pure helpers exposed strictly for unit testing. */
export const TEST_ONLY = {
  ApiRequestError,
  batchCodeToPillClass,
  formatBytes,
  parseExportSummary,
  parseGapAuditSummary,
  parsePilotGenerate,
  parsePilotUpscale,
  parsePositiveInt,
  parseRunDetail,
  parseRunList,
  parseSchemaColumns,
  parseServerConfig,
  parseValidationSummary,
  readErrorMessage,
  toFieldMap,
};

if (typeof document !== 'undefined') {
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', () => {
      initPhotosynthesisApp();
    });
  } else {
    initPhotosynthesisApp();
  }
}
