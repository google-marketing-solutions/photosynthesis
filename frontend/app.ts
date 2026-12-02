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
  readonly runName: string;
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
  readonly profile: string;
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

interface RunSourceMeta {
  readonly type: string;
  readonly filename: string;
  readonly sizeBytes: number;
  readonly rowCount: number;
  readonly inputArtifactPath: string;
  readonly sheetId: string;
  readonly sheetUrl: string;
  readonly spreadsheetTitle: string;
  readonly tabName: string;
  readonly requestedTab: string;
  readonly availableTabs: readonly string[];
}

interface ResolvedRunInputBinding {
  readonly sourceMode: SourceMode;
  readonly csvFilename: string;
  readonly csvSizeBytes: number;
  readonly csvArtifactPath: string;
  readonly sheetId: string;
  readonly sheetUrl: string;
  readonly sheetTab: string;
  readonly spreadsheetTitle: string;
  readonly rowCount: number;
  readonly targetSize: string;
  readonly fitMode: string;
  readonly upscaleModel: string;
  readonly generationModel: string;
}

interface Step1ConfigSnapshot {
  readonly targetSize: string;
  readonly fitMode: string;
  readonly upscaleModel: string;
  readonly generationModel: string;
}

interface RunMetadata {
  readonly runId: string;
  readonly runName: string;
  readonly createdAt: string;
  readonly updatedAt: string;
  readonly sourceLabel: string;
  readonly sourceMeta: RunSourceMeta | null;
  readonly targetWidth: number;
  readonly targetHeight: number;
  readonly fitMode: string;
  readonly upscaleModel: string;
  readonly generationModel: string;
  readonly probed: boolean;
  readonly validation: ValidationSummary | null;
  readonly gaps: GapAuditSummary | null;
}

interface PromptCategoryConfig {
  readonly key: string;
  readonly label: string;
  readonly isBuiltin: boolean;
  readonly isDefaultFallback: boolean;
  readonly keywords: readonly string[];
  readonly lifestyle: string;
  readonly additional: readonly string[];
}

interface PromptConfig {
  readonly upscalePrompt: string;
  readonly categories: readonly PromptCategoryConfig[];
}

interface EditablePromptCategory {
  draftId: string;
  key: string;
  label: string;
  isBuiltin: boolean;
  isDefaultFallback: boolean;
  isNew: boolean;
  keywordsText: string;
  lifestyle: string;
  additional1: string;
  additional2: string;
  additional3: string;
}

type PromptConfirmAction = 'delete' | 'reset_current' | 'reset_all';

interface PromptModalState {
  open: boolean;
  saving: boolean;
  selectedTarget: string;
  upscalePrompt: string;
  categories: EditablePromptCategory[];
  defaults: PromptConfig | null;
  confirmAction: PromptConfirmAction | null;
  errorMessage: string;
  nextDraftCounter: number;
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

type StepperNodeState = 'done' | 'active' | 'failed' | 'pending';

interface BatchShardInfo {
  readonly shard: number;
  readonly jobName: string;
  readonly consoleUrl: string;
  readonly state: string;
  readonly requestCount: number;
  readonly successfulCount: number;
  readonly failedCount: number;
  readonly incompleteCount: number;
  readonly createTime: string;
  readonly startTime: string;
  readonly updateTime: string;
  readonly endTime: string;
  readonly elapsedSec: number;
}

interface BatchStepInfo {
  readonly code: string;
  readonly stage: string;
  readonly stageDescription: string;
  readonly consoleUrl: string;
  readonly totalRequests: number;
  readonly completedRequests: number;
  readonly succeededRequests: number;
  readonly failedRequests: number;
  readonly elapsedSec: number;
  readonly isActive: boolean;
  readonly jobs: readonly BatchShardInfo[];
}

interface BatchConsoleUrlEntry {
  readonly shard: number;
  readonly jobName: string;
  readonly consoleUrl: string;
}

interface WorkerCurrentItem {
  readonly skuId: string;
  readonly title: string;
  readonly assetLabel: string;
}

interface WorkerStatus {
  readonly step: string;
  readonly status: string;
  readonly phase: string;
  readonly message: string;
  readonly current: number;
  readonly total: number;
  readonly percent: number | null;
  readonly currentItem: WorkerCurrentItem | null;
  readonly consoleUrl: string;
  readonly batchConsoleUrls: readonly BatchConsoleUrlEntry[];
  readonly startedAt: string;
  readonly updatedAt: string;
  readonly error: string;
  readonly isStale: boolean;
  readonly staleMinutes: number;
}

interface BatchWorkersState {
  readonly upscale: WorkerStatus | null;
  readonly generate: WorkerStatus | null;
}

interface ProgressResponse {
  readonly runId: string;
  readonly probed: boolean;
  readonly workerStatus: WorkerStatus | null;
  readonly batchWorkers: BatchWorkersState;
  readonly upscaleBatchJobs: BatchStepInfo | null;
  readonly generateBatchJobs: BatchStepInfo | null;
  readonly pilotUpscale: PilotUpscaleResult | null;
  readonly pilotGenerate: PilotGenerateResult | null;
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
  readonly anyRunning: boolean;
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
  readonly upscaleBatchJobs: BatchStepInfo | null;
  readonly generateBatchJobs: BatchStepInfo | null;
  readonly exportSummary: ExportSummary | null;
  readonly workerStatusObj: WorkerStatus | null;
  readonly batchWorkers: BatchWorkersState;
  readonly workerStatus: string;
  readonly workerError: string;
}

interface WizardState {
  sourceMode: SourceMode;
  selectedFile: File | null;
  activeRunId: string;
  activeRunMeta: RunMetadata | null;
  editingRunName: boolean;
  activeStep: number;
  initialUrlHydrated: boolean;
  runLoadVersion: number;
  pendingConfirmAction: (() => Promise<void>) | null;
  probeTimerId: number | null;
  pilotTimerId: number | null;
  pilotInFlight: boolean;
  batchStageTimers: Map<PilotStep, number>;
  exportTimerId: number | null;
  exportInFlight: boolean;
  autoRefreshTimerId: number | null;
  autoRefreshUserDisabled: boolean;
  elapsedTickerId: number | null;
  elapsedAnchors: Map<string, number>;
  promptModal: PromptModalState;
}

interface ProgressCardAction {
  readonly label: string;
  readonly className: string;
  readonly onClick: () => void;
}

interface ProgressCardLink {
  readonly label: string;
  readonly url: string;
  readonly className?: string;
}

interface ProgressCardRenderOptions {
  readonly title: string;
  readonly phase: string;
  readonly status: 'queued' | 'running' | 'completed' | 'failed';
  readonly message: string;
  readonly current: number;
  readonly total: number;
  readonly percent: number | null;
  readonly currentItem: WorkerCurrentItem | null;
  readonly startedAtMs: number | null;
  readonly subNote?: string;
  readonly links?: readonly ProgressCardLink[];
  readonly action?: ProgressCardAction;
  readonly isInlineBox?: boolean;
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
const PROBE_POLL_INTERVAL_MS = 1500;
const PROBE_MAX_ATTEMPTS = 120;
const PILOT_POLL_INTERVAL_MS = 1500;
const BATCH_STAGE_POLL_INTERVAL_MS = 2000;
const BATCH_STAGE_MAX_ATTEMPTS = 300;
const EXPORT_POLL_INTERVAL_MS = 1500;
const STEP4_AUTO_REFRESH_MS = 12000;
const ELAPSED_TICK_MS = 1000;
const MAX_DISPLAYED_ISSUES = 100;
const DEFAULT_PILOT_COUNT = 5;
const DEFAULT_TARGET_SIZE = '1500x1500';
const DEFAULT_FIT_MODE = 'pad';
const DEFAULT_UPSCALE_MODEL = 'gemini-3.1-flash-lite-image';
const DEFAULT_GENERATION_MODEL = 'gemini-3.1-flash-lite-image';
const MAX_RUN_NAME_LENGTH = 100;
const MAX_PROMPT_CHARS = 4000;
const MAX_CATEGORY_LABEL_CHARS = 80;
const MAX_PROMPT_CATEGORIES = 30;
const MAX_KEYWORDS_PER_CATEGORY = 100;
const CONTROL_CHARS_INLINE_RE = /[\u0000-\u001f\u007f]/;
const DEFAULT_DROPZONE_TITLE = 'Drop a CSV/TSV file here, or click to browse';
const DEFAULT_DROPZONE_SUB =
  'Max 10 MB · UTF-8 CSV/TSV · Required: id, image_link';
const SHEET_ID_RE = /^[a-zA-Z0-9_-]{15,120}$/;
const GOOGLE_SHEET_URL_RE =
  /^https:\/\/docs\.google\.com\/spreadsheets\/d\/([a-zA-Z0-9_-]{15,120})(?:\/edit)?$/;
const SHEET_URL_INPUT_RE =
  /^https:\/\/docs\.google\.com\/spreadsheets\/d\/([a-zA-Z0-9_-]{15,120})(?:[/?#].*)?$/;
const INPUT_ARTIFACT_PATH_RE = /^inputs\/[a-zA-Z0-9._-]+\.(?:csv|tsv)$/;
const TARGET_SIZE_RE = /^\d+x\d+$/;

const BATCH_STEPPER_LABELS: readonly string[] = [
  'Staging & Upload',
  'Gemini Platform Queue',
  'Running Inference',
  'Unpack & Ready',
];

const RESETTABLE_PANEL_IDS: readonly string[] = [
  'validation-card',
  'probe-progress-card',
  'gaps-card',
  'preflight-result',
  'pilot-progress-card',
  'pilot-upscale-gallery-card',
  'pilot-generate-gallery-card',
  'upscale-batch-status-box',
  'gen-batch-status-box',
  'export-progress-card',
  'deliverables-section',
];

const wizardState: WizardState = {
  sourceMode: 'csv',
  selectedFile: null,
  activeRunId: '',
  activeRunMeta: null,
  editingRunName: false,
  activeStep: 1,
  initialUrlHydrated: false,
  runLoadVersion: 0,
  pendingConfirmAction: null,
  probeTimerId: null,
  pilotTimerId: null,
  pilotInFlight: false,
  batchStageTimers: new Map<PilotStep, number>(),
  exportTimerId: null,
  exportInFlight: false,
  autoRefreshTimerId: null,
  autoRefreshUserDisabled: false,
  elapsedTickerId: null,
  elapsedAnchors: new Map<string, number>(),
  promptModal: {
    open: false,
    saving: false,
    selectedTarget: 'upscale',
    upscalePrompt: '',
    categories: [],
    defaults: null,
    confirmAction: null,
    errorMessage: '',
    nextDraftCounter: 1,
  },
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

function readNumberOrNull(
  fields: ReadonlyMap<string, unknown>,
  key: string,
): number | null {
  const value = fields.get(key);
  return typeof value === 'number' && Number.isFinite(value) ? value : null;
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
      runName: readString(runMap, 'run_name').trim(),
      validRows: readNumber(runMap, 'valid_rows'),
      targetSize: readString(runMap, 'target_size'),
    });
  }
  return runs;
}

function formatRunSelectOptionLabel(run: RunListItem): string {
  if (run.runName) {
    return `${run.runName} (${run.runId} · ${run.validRows} SKUs · ${run.targetSize})`;
  }
  return `${run.runId} (${run.validRows} SKUs · ${run.targetSize})`;
}

function formatGapRunSubtitle(runMeta: RunMetadata): string {
  const prefix = runMeta.runName
    ? `${runMeta.runName} (${runMeta.runId})`
    : `Run ${runMeta.runId}`;
  return (
    `${prefix} · ${runMeta.sourceLabel} · Target ` +
    `${runMeta.targetWidth}x${runMeta.targetHeight} (${runMeta.fitMode})`
  );
}

function parsePromptCategory(
  fields: ReadonlyMap<string, unknown>,
): PromptCategoryConfig {
  return {
    key: readString(fields, 'key').trim(),
    label: readString(fields, 'label').trim(),
    isBuiltin: readBoolean(fields, 'is_builtin'),
    isDefaultFallback: readBoolean(fields, 'is_default_fallback'),
    keywords: readStringArray(fields, 'keywords'),
    lifestyle: readString(fields, 'lifestyle'),
    additional: readStringArray(fields, 'additional'),
  };
}

function parsePromptConfig(fields: ReadonlyMap<string, unknown>): PromptConfig {
  const categories: PromptCategoryConfig[] = [];
  for (const entry of readArray(fields, 'categories')) {
    categories.push(parsePromptCategory(toFieldMap(entry)));
  }
  return {
    upscalePrompt: readString(fields, 'upscale_prompt'),
    categories,
  };
}

function splitKeywordInput(rawText: string): readonly string[] {
  const seen = new Set<string>();
  const out: string[] = [];
  for (const token of rawText.split(/[,\r\n]+/)) {
    const cleaned = token.trim();
    if (!cleaned) continue;
    const low = cleaned.toLowerCase();
    if (!seen.has(low)) {
      seen.add(low);
      out.push(cleaned);
    }
  }
  return out;
}

function toEditablePromptCategory(
  cat: PromptCategoryConfig,
): EditablePromptCategory {
  return {
    draftId: cat.key,
    key: cat.key,
    label: cat.label,
    isBuiltin: cat.isBuiltin,
    isDefaultFallback: cat.isDefaultFallback,
    isNew: false,
    keywordsText: cat.keywords.join(', '),
    lifestyle: cat.lifestyle,
    additional1: cat.additional[0] ?? '',
    additional2: cat.additional[1] ?? '',
    additional3: cat.additional[2] ?? '',
  };
}

interface PromptSaveBuildResult {
  readonly error: string;
  readonly payload: Readonly<Record<string, unknown>> | null;
}

function buildPromptSavePayload(
  upscalePrompt: string,
  categories: readonly EditablePromptCategory[],
  activeRunId: string,
): PromptSaveBuildResult {
  const trimmedUpscale = upscalePrompt.trim();
  if (!trimmedUpscale) {
    return {error: 'Main Upscale Prompt cannot be empty.', payload: null};
  }
  if (trimmedUpscale.length > MAX_PROMPT_CHARS) {
    return {
      error: `Main Upscale Prompt exceeds ${MAX_PROMPT_CHARS} characters.`,
      payload: null,
    };
  }
  if (categories.length === 0) {
    return {
      error: 'At least one prompt category is required.',
      payload: null,
    };
  }
  if (categories.length > MAX_PROMPT_CATEGORIES) {
    return {
      error: `Maximum ${MAX_PROMPT_CATEGORIES} prompt categories allowed.`,
      payload: null,
    };
  }

  const serializedCats: Array<Readonly<Record<string, unknown>>> = [];
  for (const cat of categories) {
    const label = cat.label.trim();
    if (!label || label.length > MAX_CATEGORY_LABEL_CHARS) {
      return {
        error: `Each category needs a name (1-${MAX_CATEGORY_LABEL_CHARS} chars).`,
        payload: null,
      };
    }
    if (CONTROL_CHARS_INLINE_RE.test(label)) {
      return {
        error: `Category name "${label}" contains invalid control characters.`,
        payload: null,
      };
    }
    const keywords = cat.isDefaultFallback
      ? []
      : splitKeywordInput(cat.keywordsText);
    if (!cat.isBuiltin && keywords.length === 0) {
      return {
        error: `Custom category "${label}" requires at least one GPC match keyword or numeric GPC ID.`,
        payload: null,
      };
    }
    if (keywords.length > MAX_KEYWORDS_PER_CATEGORY) {
      return {
        error: `Category "${label}" exceeds ${MAX_KEYWORDS_PER_CATEGORY} keywords.`,
        payload: null,
      };
    }
    const lifestyle = cat.lifestyle.trim();
    if (!lifestyle || lifestyle.length > MAX_PROMPT_CHARS) {
      return {
        error: `Lifestyle prompt for "${label}" must be 1-${MAX_PROMPT_CHARS} characters.`,
        payload: null,
      };
    }
    const add1 = cat.additional1.trim();
    const add2 = cat.additional2.trim();
    const add3 = cat.additional3.trim();
    if (!add1) {
      return {
        error: `Additional Image Prompt 1 is required for "${label}".`,
        payload: null,
      };
    }
    const additional = [add1, add2, add3].filter((entry) => entry.length > 0);
    for (const entry of additional) {
      if (entry.length > MAX_PROMPT_CHARS) {
        return {
          error: `Additional prompt for "${label}" exceeds ${MAX_PROMPT_CHARS} characters.`,
          payload: null,
        };
      }
    }
    serializedCats.push({
      key: cat.isNew ? '' : cat.key,
      label,
      keywords,
      lifestyle,
      additional,
    });
  }

  return {
    error: '',
    payload: {
      upscale_prompt: trimmedUpscale,
      categories: serializedCats,
      active_run_id: activeRunId.trim() || null,
    },
  };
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
      profile: readString(profileMap, 'profile'),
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

function buildCanonicalSheetUrl(sheetId: string): string {
  const trimmed = sheetId.trim();
  if (!SHEET_ID_RE.test(trimmed)) {
    return '';
  }
  return `https://docs.google.com/spreadsheets/d/${trimmed}/edit`;
}

function sanitizeGoogleSheetUrl(rawUrl: string): string {
  const trimmed = rawUrl.trim();
  if (!trimmed || /[\s\u0000-\u001f]/.test(trimmed)) {
    return '';
  }
  const match = GOOGLE_SHEET_URL_RE.exec(trimmed);
  if (!match?.[1]) {
    return '';
  }
  return `https://docs.google.com/spreadsheets/d/${match[1]}/edit`;
}

function extractSheetIdFromInput(rawInput: string): string {
  const trimmed = rawInput.trim();
  if (!trimmed) return '';
  if (SHEET_ID_RE.test(trimmed)) return trimmed;
  const match = SHEET_URL_INPUT_RE.exec(trimmed);
  return match?.[1] ?? '';
}

function sanitizeInputArtifactPath(rawPath: string): string {
  const trimmed = rawPath.trim();
  if (
    !trimmed ||
    trimmed.includes('..') ||
    !INPUT_ARTIFACT_PATH_RE.test(trimmed)
  ) {
    return '';
  }
  return trimmed;
}

function parseSourceMeta(fields: ReadonlyMap<string, unknown>): RunSourceMeta {
  const sheetId = readString(fields, 'sheet_id').trim();
  const sheetUrl =
    sanitizeGoogleSheetUrl(readString(fields, 'sheet_url')) ||
    buildCanonicalSheetUrl(sheetId);
  return {
    type: readString(fields, 'type').trim(),
    filename: readString(fields, 'filename').trim(),
    sizeBytes: readNumber(fields, 'size_bytes'),
    rowCount: readNumber(fields, 'row_count'),
    inputArtifactPath: sanitizeInputArtifactPath(
      readString(fields, 'input_artifact_path'),
    ),
    sheetId,
    sheetUrl,
    spreadsheetTitle: readString(fields, 'spreadsheet_title').trim(),
    tabName: readString(fields, 'tab_name').trim(),
    requestedTab: readString(fields, 'requested_tab').trim(),
    availableTabs: readStringArray(fields, 'available_tabs'),
  };
}

function parseRunMetadata(fields: ReadonlyMap<string, unknown>): RunMetadata {
  const sourceMetaMap = readMapOrNull(fields, 'source_meta');
  const validationMap = readMapOrNull(fields, 'validation');
  const gapsMap = readMapOrNull(fields, 'gaps');
  return {
    runId: readString(fields, 'run_id'),
    runName: readString(fields, 'run_name').trim(),
    createdAt: readString(fields, 'created_at'),
    updatedAt: readString(fields, 'updated_at'),
    sourceLabel: readString(fields, 'source_label'),
    sourceMeta: sourceMetaMap != null ? parseSourceMeta(sourceMetaMap) : null,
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

function resolveRunInputBinding(runMeta: RunMetadata): ResolvedRunInputBinding {
  const sm = runMeta.sourceMeta;
  const isSheet =
    sm?.type === 'google_sheet' ||
    (!sm?.type && runMeta.sourceLabel.startsWith('Google Sheet:'));
  const sourceMode: SourceMode = isSheet ? 'sheet' : 'csv';
  const fallbackCsvName = runMeta.sourceLabel.startsWith('CSV Upload: ')
    ? runMeta.sourceLabel.slice('CSV Upload: '.length).trim()
    : '';
  const csvFilename = sm?.filename || fallbackCsvName;
  const sheetId = sm?.sheetId ?? '';
  const sheetUrl = sm?.sheetUrl || buildCanonicalSheetUrl(sheetId);
  const sheetTab = sm?.tabName || sm?.requestedTab || '';
  const targetSize =
    runMeta.targetWidth > 0 && runMeta.targetHeight > 0
      ? `${runMeta.targetWidth}x${runMeta.targetHeight}`
      : DEFAULT_TARGET_SIZE;
  const rowCount =
    runMeta.validation?.validRows ||
    sm?.rowCount ||
    runMeta.gaps?.totalSkus ||
    0;
  return {
    sourceMode,
    csvFilename,
    csvSizeBytes: sm?.sizeBytes ?? 0,
    csvArtifactPath: sm?.inputArtifactPath ?? '',
    sheetId,
    sheetUrl,
    sheetTab,
    spreadsheetTitle: sm?.spreadsheetTitle ?? '',
    rowCount,
    targetSize,
    fitMode: runMeta.fitMode || DEFAULT_FIT_MODE,
    upscaleModel: runMeta.upscaleModel || DEFAULT_UPSCALE_MODEL,
    generationModel: runMeta.generationModel || DEFAULT_GENERATION_MODEL,
  };
}

function hasUnsavedConfigChanges(
  runMeta: RunMetadata | null,
  current: Step1ConfigSnapshot,
): boolean {
  if (runMeta == null) return false;
  const bound = resolveRunInputBinding(runMeta);
  return (
    current.targetSize !== bound.targetSize ||
    current.fitMode !== bound.fitMode ||
    current.upscaleModel !== bound.upscaleModel ||
    current.generationModel !== bound.generationModel
  );
}

function hasModifiedInputSource(
  runMeta: RunMetadata | null,
  currentSourceMode: SourceMode,
  hasSelectedFile: boolean,
  currentSheetUrl: string,
  currentSheetTab: string,
): boolean {
  if (runMeta == null) return false;
  const bound = resolveRunInputBinding(runMeta);
  if (currentSourceMode !== bound.sourceMode) {
    return true;
  }
  if (currentSourceMode === 'csv') {
    return hasSelectedFile;
  }
  const trimmedUrl = currentSheetUrl.trim();
  const trimmedTab = currentSheetTab.trim();
  const boundSheetId = bound.sheetId || extractSheetIdFromInput(bound.sheetUrl);
  const currentSheetId = extractSheetIdFromInput(trimmedUrl);
  const urlChanged =
    boundSheetId !== ''
      ? currentSheetId !== boundSheetId
      : trimmedUrl !== bound.sheetUrl;
  return urlChanged || trimmedTab !== bound.sheetTab.trim();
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

const CLOUD_CONSOLE_PREFIX = 'https://console.cloud.google.com/';

function sanitizeConsoleUrl(rawUrl: string): string {
  const trimmed = rawUrl.trim();
  if (!trimmed.startsWith(CLOUD_CONSOLE_PREFIX)) {
    return '';
  }
  if (/[\s\u0000-\u001f]/.test(trimmed)) {
    return '';
  }
  return trimmed;
}

function createConsoleLink(
  rawUrl: string,
  label: string,
  className = 'console-link',
): HTMLAnchorElement | null {
  const safeUrl = sanitizeConsoleUrl(rawUrl);
  if (!safeUrl) return null;
  const link = document.createElement('a');
  link.href = safeUrl;
  link.target = '_blank';
  link.rel = 'noopener noreferrer';
  link.className = className;
  link.textContent = label;
  return link;
}

function inferBatchStageFromCode(code: string): string {
  switch (code) {
    case 'ready':
      return 'succeeded';
    case 'still_running':
      return 'running';
    case 'failed':
      return 'failed';
    default:
      return 'not_submitted';
  }
}

function parseBatchStepInfo(
  fields: ReadonlyMap<string, unknown>,
): BatchStepInfo {
  const jobs: BatchShardInfo[] = [];
  let sumReq = 0;
  let sumSucc = 0;
  let sumFail = 0;
  for (const entry of readArray(fields, 'jobs')) {
    const jobMap = toFieldMap(entry);
    const compStats = readMapOrNull(jobMap, 'completion_stats');
    const legacyStats = readMapOrNull(jobMap, 'stats');
    const requestCount = readNumber(jobMap, 'request_count');
    const successfulCount =
      compStats != null
        ? readNumber(compStats, 'successful_count')
        : legacyStats != null
          ? readNumber(legacyStats, 'succeeded')
          : 0;
    const failedCount =
      compStats != null
        ? readNumber(compStats, 'failed_count')
        : legacyStats != null
          ? readNumber(legacyStats, 'failed')
          : 0;
    const incompleteCount =
      compStats != null
        ? readNumber(compStats, 'incomplete_count')
        : legacyStats != null
          ? readNumber(legacyStats, 'incomplete', requestCount)
          : requestCount;
    sumReq += requestCount;
    sumSucc += successfulCount;
    sumFail += failedCount;
    jobs.push({
      shard: readNumber(jobMap, 'shard'),
      jobName: readString(jobMap, 'job_name'),
      consoleUrl: sanitizeConsoleUrl(readString(jobMap, 'console_url')),
      state: readString(jobMap, 'state'),
      requestCount,
      successfulCount,
      failedCount,
      incompleteCount,
      createTime: readString(jobMap, 'create_time'),
      startTime: readString(jobMap, 'start_time'),
      updateTime: readString(jobMap, 'update_time'),
      endTime: readString(jobMap, 'end_time'),
      elapsedSec: readNumber(jobMap, 'elapsed_sec'),
    });
  }
  const code = readString(fields, 'code', 'not_submitted');
  const stage = readString(fields, 'stage') || inferBatchStageFromCode(code);
  const totalRequests = readNumber(fields, 'total_requests', sumReq);
  const succeededRequests = readNumber(fields, 'succeeded_requests', sumSucc);
  const failedRequests = readNumber(fields, 'failed_requests', sumFail);
  const completedRequests = readNumber(
    fields,
    'completed_requests',
    succeededRequests + failedRequests,
  );
  const isActive = readBoolean(
    fields,
    'is_active',
    stage === 'queued' || stage === 'running' || code === 'still_running',
  );
  return {
    code,
    stage,
    stageDescription: readString(fields, 'stage_description'),
    consoleUrl: sanitizeConsoleUrl(readString(fields, 'console_url')),
    totalRequests,
    completedRequests,
    succeededRequests,
    failedRequests,
    elapsedSec: readNumber(fields, 'elapsed_sec'),
    isActive,
    jobs,
  };
}

function parseWorkerStatus(fields: ReadonlyMap<string, unknown>): WorkerStatus {
  const itemMap = readMapOrNull(fields, 'current_item');
  const currentItem: WorkerCurrentItem | null =
    itemMap != null
      ? {
          skuId: readString(itemMap, 'sku_id'),
          title: readString(itemMap, 'title'),
          assetLabel: readString(itemMap, 'asset_label'),
        }
      : null;
  const batchConsoleUrls: BatchConsoleUrlEntry[] = [];
  for (const entry of readArray(fields, 'batch_console_urls')) {
    const entryMap = toFieldMap(entry);
    const safeUrl = sanitizeConsoleUrl(readString(entryMap, 'console_url'));
    if (safeUrl) {
      batchConsoleUrls.push({
        shard: readNumber(entryMap, 'shard'),
        jobName: readString(entryMap, 'job_name'),
        consoleUrl: safeUrl,
      });
    }
  }
  const step =
    readString(fields, 'step') ||
    readString(fields, 'job_type') ||
    readString(fields, 'action');
  return {
    step,
    status: readString(fields, 'status'),
    phase: readString(fields, 'phase'),
    message: readString(fields, 'message'),
    current: readNumber(fields, 'current'),
    total: readNumber(fields, 'total'),
    percent: readNumberOrNull(fields, 'percent'),
    currentItem,
    consoleUrl: sanitizeConsoleUrl(readString(fields, 'console_url')),
    batchConsoleUrls,
    startedAt: readString(fields, 'started_at'),
    updatedAt: readString(fields, 'updated_at'),
    error: readString(fields, 'error'),
    isStale: readBoolean(fields, 'is_stale'),
    staleMinutes: readNumber(fields, 'stale_minutes'),
  };
}

function parseBatchWorkers(
  fields: ReadonlyMap<string, unknown>,
): BatchWorkersState {
  const bwMap = readMapOrNull(fields, 'batch_workers');
  if (bwMap == null) {
    return {upscale: null, generate: null};
  }
  const upscaleMap = readMapOrNull(bwMap, 'upscale');
  const generateMap = readMapOrNull(bwMap, 'generate');
  return {
    upscale: upscaleMap != null ? parseWorkerStatus(upscaleMap) : null,
    generate: generateMap != null ? parseWorkerStatus(generateMap) : null,
  };
}

function parseProgressResponse(
  fields: ReadonlyMap<string, unknown>,
): ProgressResponse {
  const workerMap = readMapOrNull(fields, 'worker_status');
  const upscaleJobsMap = readMapOrNull(fields, 'upscale_batch_jobs');
  const generateJobsMap = readMapOrNull(fields, 'generate_batch_jobs');
  const pilotUpscaleMap = readMapOrNull(fields, 'pilot_upscale');
  const pilotGenerateMap = readMapOrNull(fields, 'pilot_generate');
  return {
    runId: readString(fields, 'run_id'),
    probed: readBoolean(fields, 'probed'),
    workerStatus: workerMap != null ? parseWorkerStatus(workerMap) : null,
    batchWorkers: parseBatchWorkers(fields),
    upscaleBatchJobs:
      upscaleJobsMap != null ? parseBatchStepInfo(upscaleJobsMap) : null,
    generateBatchJobs:
      generateJobsMap != null ? parseBatchStepInfo(generateJobsMap) : null,
    pilotUpscale:
      pilotUpscaleMap != null ? parsePilotUpscale(pilotUpscaleMap) : null,
    pilotGenerate:
      pilotGenerateMap != null ? parsePilotGenerate(pilotGenerateMap) : null,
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
  const upscaleBatch =
    upscaleMap != null ? parseBatchStepInfo(upscaleMap) : null;
  const generateBatch =
    generateMap != null ? parseBatchStepInfo(generateMap) : null;
  const anyRunning = readBoolean(
    fields,
    'any_running',
    Boolean(upscaleBatch?.isActive || generateBatch?.isActive),
  );
  return {
    anyRunning,
    mainUpscaledOk:
      countsMap != null ? readNumber(countsMap, 'main_upscaled_ok') : 0,
    additionalOk:
      countsMap != null ? readNumber(countsMap, 'additional_ok') : 0,
    lifestyleOk: countsMap != null ? readNumber(countsMap, 'lifestyle_ok') : 0,
    totalFailed: countsMap != null ? readNumber(countsMap, 'total_failed') : 0,
    totalCostUsd: readNumber(fields, 'total_cost_usd'),
    upscaleBatch,
    generateBatch,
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
  const upscaleJobsMap = readMapOrNull(fields, 'upscale_batch_jobs');
  const generateJobsMap = readMapOrNull(fields, 'generate_batch_jobs');
  const exportMap = readMapOrNull(fields, 'export_summary');
  const workerMap = readMapOrNull(fields, 'worker_status');
  const workerStatusObj =
    workerMap != null ? parseWorkerStatus(workerMap) : null;
  return {
    run: parseRunMetadata(runMap),
    pilotUpscale:
      pilotUpscaleMap != null ? parsePilotUpscale(pilotUpscaleMap) : null,
    pilotGenerate:
      pilotGenerateMap != null ? parsePilotGenerate(pilotGenerateMap) : null,
    upscaleBatchJobs:
      upscaleJobsMap != null ? parseBatchStepInfo(upscaleJobsMap) : null,
    generateBatchJobs:
      generateJobsMap != null ? parseBatchStepInfo(generateJobsMap) : null,
    exportSummary: exportMap != null ? parseExportSummary(exportMap) : null,
    workerStatusObj,
    batchWorkers: parseBatchWorkers(fields),
    workerStatus: workerStatusObj?.status ?? '',
    workerError: workerStatusObj?.error ?? '',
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

function setCheckboxChecked(id: string, checked: boolean): void {
  const node = getInputElement(id);
  if (node) {
    node.checked = checked;
  }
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

function clearPilotTimer(): void {
  if (wizardState.pilotTimerId != null) {
    window.clearTimeout(wizardState.pilotTimerId);
    wizardState.pilotTimerId = null;
  }
}

function clearBatchStageTimer(step?: PilotStep): void {
  if (step != null) {
    const timerId = wizardState.batchStageTimers.get(step);
    if (timerId != null) {
      window.clearTimeout(timerId);
      wizardState.batchStageTimers.delete(step);
    }
    return;
  }
  for (const timerId of wizardState.batchStageTimers.values()) {
    window.clearTimeout(timerId);
  }
  wizardState.batchStageTimers.clear();
}

function clearExportTimer(): void {
  if (wizardState.exportTimerId != null) {
    window.clearTimeout(wizardState.exportTimerId);
    wizardState.exportTimerId = null;
  }
}

function clearAutoRefreshTimer(): void {
  if (wizardState.autoRefreshTimerId != null) {
    window.clearTimeout(wizardState.autoRefreshTimerId);
    wizardState.autoRefreshTimerId = null;
  }
}

function stopElapsedTickerIfIdle(): void {
  if (
    wizardState.elapsedAnchors.size === 0 &&
    wizardState.elapsedTickerId != null
  ) {
    window.clearInterval(wizardState.elapsedTickerId);
    wizardState.elapsedTickerId = null;
  }
}

function stopElapsedAnchor(cardId: string): void {
  wizardState.elapsedAnchors.delete(cardId);
  stopElapsedTickerIfIdle();
}

function registerElapsedAnchor(cardId: string, startedAtMs: number): void {
  wizardState.elapsedAnchors.set(cardId, startedAtMs);
  if (wizardState.elapsedTickerId == null) {
    wizardState.elapsedTickerId = window.setInterval(() => {
      updateAllElapsedLabels();
    }, ELAPSED_TICK_MS);
  }
}

function updateAllElapsedLabels(): void {
  const nowMs = Date.now();
  for (const [cardId, startMs] of wizardState.elapsedAnchors.entries()) {
    const el = document.querySelector(`[data-elapsed-card="${cardId}"]`);
    if (el) {
      const elapsedSec = Math.max(0, Math.floor((nowMs - startMs) / 1000));
      el.textContent = formatDuration(elapsedSec);
    }
  }
}

function clearAllTimers(): void {
  clearProbeTimer();
  clearPilotTimer();
  clearBatchStageTimer();
  clearExportTimer();
  clearAutoRefreshTimer();
  wizardState.pilotInFlight = false;
  wizardState.exportInFlight = false;
  wizardState.elapsedAnchors.clear();
  stopElapsedTickerIfIdle();
}

function formatDuration(seconds: number): string {
  const safe = Number.isFinite(seconds) ? Math.max(0, Math.floor(seconds)) : 0;
  const hrs = Math.floor(safe / 3600);
  const mins = Math.floor((safe % 3600) / 60);
  const secs = safe % 60;
  const pad2 = (n: number): string => String(n).padStart(2, '0');
  if (hrs > 0) {
    return `${hrs}:${pad2(mins)}:${pad2(secs)}`;
  }
  return `${pad2(mins)}:${pad2(secs)}`;
}

function formatClockTime(date: Date): string {
  const pad2 = (n: number): string => String(n).padStart(2, '0');
  return `${pad2(date.getHours())}:${pad2(date.getMinutes())}:${pad2(
    date.getSeconds(),
  )}`;
}

function parseTimestampMs(iso: string): number | null {
  if (!iso) return null;
  const parsed = Date.parse(iso);
  return Number.isFinite(parsed) ? parsed : null;
}

function phaseToLabel(phase: string): string {
  switch (phase) {
    case 'starting':
      return 'Starting';
    case 'probing':
      return 'Probing';
    case 'pilot_upscale':
      return 'Upscaling Pilot';
    case 'pilot_generate':
      return 'Generating Pilot';
    case 'staging_sources':
      return 'Staging Sources';
    case 'building_jsonl':
      return 'Building JSONL';
    case 'submitting_batch':
      return 'Submitting Batch';
    case 'lanczos_upscaling':
      return 'Lanczos Upscaling';
    case 'polling_batch':
      return 'Checking Gemini Platform';
    case 'unpacking_outputs':
      return 'Unpacking Outputs';
    case 'building_zips':
      return 'Building ZIPs';
    case 'completed':
      return 'Completed';
    case 'failed':
      return 'Failed';
    default:
      return 'Working';
  }
}

function batchStageToMeta(stage: string): {label: string; pillClass: string} {
  switch (stage) {
    case 'queued':
      return {label: 'Queued', pillClass: 'pill pill-warn'};
    case 'running':
      return {label: 'Running', pillClass: 'pill pill-info'};
    case 'succeeded':
      return {label: 'Succeeded', pillClass: 'pill pill-ok'};
    case 'partial':
      return {label: 'Partial', pillClass: 'pill pill-warn'};
    case 'failed':
      return {label: 'Failed', pillClass: 'pill pill-error'};
    default:
      return {label: 'Not Submitted', pillClass: 'pill pill-neutral'};
  }
}

function computeBatchStepperStates(
  step: BatchStepInfo | null,
): readonly StepperNodeState[] {
  if (step == null || step.stage === 'not_submitted') {
    return ['pending', 'pending', 'pending', 'pending'];
  }
  switch (step.stage) {
    case 'queued':
      return ['done', 'active', 'pending', 'pending'];
    case 'running':
      return ['done', 'done', 'active', 'pending'];
    case 'succeeded':
    case 'partial':
      return ['done', 'done', 'done', 'done'];
    case 'failed': {
      const everStarted = step.jobs.some((job) => Boolean(job.startTime));
      return everStarted
        ? ['done', 'done', 'failed', 'pending']
        : ['done', 'failed', 'pending', 'pending'];
    }
    default:
      return ['pending', 'pending', 'pending', 'pending'];
  }
}

function parseUrlRunAndStep(search: string): {
  readonly runId: string;
  readonly step: number | null;
} {
  const params = new URLSearchParams(search);
  const runId = (params.get('run') ?? '').trim();
  const rawStep = params.get('step') ?? '';
  const parsedStep = parsePositiveInt(rawStep, 0);
  const step = parsedStep >= 1 && parsedStep <= 4 ? parsedStep : null;
  return {runId, step};
}

function buildUpdatedUrlSearch(
  currentSearch: string,
  runId: string,
  step: number,
): string {
  const params = new URLSearchParams(currentSearch);
  if (runId.trim()) {
    params.set('run', runId.trim());
  } else {
    params.delete('run');
  }
  if (step >= 1 && step <= 4) {
    params.set('step', String(step));
  }
  const serialized = params.toString();
  return serialized ? `?${serialized}` : '';
}

function syncUrlState(): void {
  if (
    typeof window === 'undefined' ||
    typeof window.history?.replaceState !== 'function'
  ) {
    return;
  }
  const search = buildUpdatedUrlSearch(
    window.location.search,
    wizardState.activeRunId,
    wizardState.activeStep,
  );
  const nextUrl = `${window.location.pathname}${search}${window.location.hash}`;
  window.history.replaceState(null, '', nextUrl);
}

function setStep(stepNum: number, refreshStep4 = true): void {
  const clampedStep = stepNum >= 1 && stepNum <= 4 ? stepNum : 1;
  wizardState.activeStep = clampedStep;
  for (const button of document.querySelectorAll('.step-tab')) {
    const tabStep = parsePositiveInt(button.getAttribute('data-step') ?? '', 0);
    button.classList.toggle('active', tabStep === clampedStep);
  }
  for (let stepIdx = 1; stepIdx <= 4; stepIdx++) {
    const panel = document.getElementById(`panel-step-${stepIdx}`);
    if (!panel) continue;
    panel.classList.toggle('hidden', stepIdx !== clampedStep);
    panel.classList.toggle('active', stepIdx === clampedStep);
  }
  syncUrlState();
  if (clampedStep === 4 && refreshStep4 && wizardState.activeRunId) {
    void handleRefreshStatus(true);
  }
}

function setSourceMode(mode: SourceMode, notifyBinding = true): void {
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
  if (notifyBinding && wizardState.activeRunMeta != null) {
    syncStep1BindingUi();
  }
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

  if (!wizardState.initialUrlHydrated) {
    wizardState.initialUrlHydrated = true;
    const urlState =
      typeof window !== 'undefined'
        ? parseUrlRunAndStep(window.location.search)
        : {runId: '', step: null};
    const matchedRun = urlState.runId
      ? runs.some((item) => item.runId === urlState.runId)
      : false;
    if (matchedRun) {
      const select = getSelectElement('run-select');
      if (select) {
        select.value = urlState.runId;
      }
      await loadRun(urlState.runId);
    }
    if (urlState.step != null) {
      setStep(urlState.step, !matchedRun || urlState.step !== 4);
    }
  }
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
    option.textContent = formatRunSelectOptionLabel(run);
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
      showToast(
        wizardState.activeRunId
          ? 'Select a new CSV/TSV file to create a new run, or click "Save Run Config" to update settings.'
          : 'Please select a CSV or TSV file first.',
        'error',
      );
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
  const runName = getControlValue('run-name-input').trim();
  if (runName.length > MAX_RUN_NAME_LENGTH) {
    showToast(
      `Run name must be ${MAX_RUN_NAME_LENGTH} characters or fewer.`,
      'error',
    );
    return null;
  }
  if (CONTROL_CHARS_INLINE_RE.test(runName)) {
    showToast('Run name must not contain control characters.', 'error');
    return null;
  }
  formData.append('run_name', runName);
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
    labelEl.textContent = formatGapRunSubtitle(runMeta);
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
        label: 'Additional Images Needed',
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
        label: 'Est. Full Batch (50% cost)',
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
      const pillBtn = createEl(
        'button',
        {
          type: 'button',
          className: 'pill pill-info pill-btn',
          title: 'Click to view or edit prompt template for this category',
        },
        `${profile.label}: ${profile.count}`,
      );
      pillBtn.addEventListener('click', () => {
        void openPromptsModal(profile.profile);
      });
      pills.appendChild(pillBtn);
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

function renderProgressCard(
  containerId: string,
  opts: ProgressCardRenderOptions,
): void {
  const container = document.getElementById(containerId);
  if (!container) return;
  container.classList.remove('hidden', 'state-ok', 'state-error');
  if (opts.status === 'completed') {
    container.classList.add('state-ok');
  } else if (opts.status === 'failed') {
    container.classList.add('state-error');
  }
  container.replaceChildren();

  const isActive = opts.status === 'queued' || opts.status === 'running';
  const head = createEl('div', {className: 'progress-head'});
  const titleGroup = createEl('div', {className: 'progress-title-group'});

  const dotClass = isActive
    ? 'status-dot active'
    : opts.status === 'completed'
      ? 'status-dot ok'
      : 'status-dot error';
  titleGroup.appendChild(
    createEl('span', {className: dotClass, 'aria-hidden': 'true'}),
  );
  titleGroup.appendChild(
    createEl('span', {className: 'progress-title'}, opts.title),
  );

  const phasePillClass = isActive
    ? 'pill pill-info'
    : opts.status === 'completed'
      ? 'pill pill-ok'
      : 'pill pill-error';
  titleGroup.appendChild(
    createEl('span', {className: phasePillClass}, phaseToLabel(opts.phase)),
  );
  head.appendChild(titleGroup);

  const rightMeta = createEl('div', {className: 'progress-meta-right'});
  if (opts.total > 0) {
    const pctText =
      opts.percent != null
        ? ` · ${opts.percent}%`
        : opts.status === 'completed'
          ? ' · 100%'
          : '';
    rightMeta.appendChild(
      createEl('span', {}, `${opts.current} / ${opts.total}${pctText}`),
    );
  } else if (opts.percent != null) {
    rightMeta.appendChild(createEl('span', {}, `${opts.percent}%`));
  }

  if (opts.startedAtMs != null) {
    const elapsedSec = Math.max(
      0,
      Math.floor((Date.now() - opts.startedAtMs) / 1000),
    );
    rightMeta.appendChild(
      createEl(
        'span',
        {'data-elapsed-card': containerId},
        formatDuration(elapsedSec),
      ),
    );
    if (isActive) {
      registerElapsedAnchor(containerId, opts.startedAtMs);
    } else {
      stopElapsedAnchor(containerId);
    }
  } else {
    stopElapsedAnchor(containerId);
  }

  head.appendChild(rightMeta);
  container.appendChild(head);

  const track = createEl('div', {
    className: 'progress-track',
    role: 'progressbar',
    'aria-valuemin': '0',
    'aria-valuemax': '100',
  });
  const fill = createEl('div', {className: 'progress-fill'});
  if (opts.status === 'completed') {
    fill.classList.add('done');
    fill.style.width = '100%';
    track.setAttribute('aria-valuenow', '100');
  } else if (opts.status === 'failed') {
    fill.classList.add('error');
    const clamped =
      opts.percent != null ? Math.max(5, Math.min(100, opts.percent)) : 100;
    fill.style.width = `${clamped}%`;
    track.setAttribute('aria-valuenow', String(clamped));
  } else if (opts.percent != null && opts.total > 0) {
    const clamped = Math.max(2, Math.min(100, opts.percent));
    fill.style.width = `${clamped}%`;
    track.setAttribute('aria-valuenow', String(clamped));
  } else {
    fill.classList.add('indeterminate');
  }
  track.appendChild(fill);
  container.appendChild(track);

  const foot = createEl('div', {className: 'progress-foot'});
  foot.appendChild(
    createEl(
      'div',
      {className: 'progress-message'},
      opts.message || 'Processing...',
    ),
  );
  if (opts.currentItem != null && opts.currentItem.skuId) {
    const itemParts = [`SKU ${opts.currentItem.skuId}`];
    if (opts.currentItem.assetLabel) {
      itemParts.push(opts.currentItem.assetLabel);
    }
    foot.appendChild(
      createEl('span', {className: 'pill pill-neutral'}, itemParts.join(' · ')),
    );
  }
  container.appendChild(foot);

  if (opts.subNote) {
    container.appendChild(
      createEl('div', {className: 'progress-sub-note'}, opts.subNote),
    );
  }

  const validLinks: HTMLAnchorElement[] = [];
  for (const linkSpec of opts.links ?? []) {
    const anchor = createConsoleLink(
      linkSpec.url,
      linkSpec.label,
      linkSpec.className ?? 'btn btn-secondary btn-sm',
    );
    if (anchor) {
      validLinks.push(anchor);
    }
  }

  if (validLinks.length > 0 || opts.action != null) {
    const actionsRow = createEl('div', {className: 'progress-actions'});
    for (const anchor of validLinks) {
      actionsRow.appendChild(anchor);
    }
    if (opts.action != null) {
      const actionBtn = createEl(
        'button',
        {type: 'button', className: opts.action.className},
        opts.action.label,
      );
      actionBtn.addEventListener('click', opts.action.onClick);
      actionsRow.appendChild(actionBtn);
    }
    container.appendChild(actionsRow);
  }
}

function hideProgressCard(containerId: string): void {
  stopElapsedAnchor(containerId);
  const el = document.getElementById(containerId);
  if (!el) return;
  el.classList.add('hidden');
  el.classList.remove('state-ok', 'state-error');
  el.replaceChildren();
}

function normalizeWorkerStatusState(
  status: string,
): 'queued' | 'running' | 'completed' | 'failed' {
  switch (status) {
    case 'queued':
      return 'queued';
    case 'completed':
      return 'completed';
    case 'failed':
      return 'failed';
    default:
      return 'running';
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

function updateAutoRefreshStatus(
  mode: 'active' | 'idle' | 'ok' | 'paused',
  text: string,
): void {
  const statusEl = document.getElementById('auto-refresh-status');
  if (!statusEl) return;
  statusEl.replaceChildren();
  const dotClass =
    mode === 'active'
      ? 'status-dot active'
      : mode === 'ok'
        ? 'status-dot ok'
        : 'status-dot idle';
  statusEl.appendChild(
    createEl('span', {className: dotClass, 'aria-hidden': 'true'}),
  );
  statusEl.appendChild(createEl('span', {}, text));
}

function renderBatchSteppers(summary: ExportSummary): void {
  const container = document.getElementById('batch-steppers-container');
  if (!container) return;
  container.replaceChildren();

  const stepConfigs = [
    {title: 'Step 2B: Main Upscaling', info: summary.upscaleBatch},
    {title: 'Step 3B: Additional & Lifestyle', info: summary.generateBatch},
  ];

  for (const cfg of stepConfigs) {
    const step = cfg.info;
    const stage = step?.stage ?? 'not_submitted';
    const meta = batchStageToMeta(stage);
    const cardStateClass =
      stage === 'queued' || stage === 'running'
        ? 'stage-active'
        : stage === 'succeeded'
          ? 'stage-ok'
          : stage === 'failed'
            ? 'stage-error'
            : '';

    const card = createEl('div', {
      className: `batch-stage-card ${cardStateClass}`.trim(),
    });

    const head = createEl('div', {className: 'batch-stage-head'});
    head.appendChild(
      createEl('div', {className: 'batch-stage-title'}, cfg.title),
    );

    const badges = createEl('div', {className: 'batch-stage-badges'});
    if (step != null && (step.elapsedSec > 0 || step.isActive)) {
      badges.appendChild(
        createEl(
          'span',
          {className: 'batch-elapsed'},
          `Elapsed ${formatDuration(step.elapsedSec)}`,
        ),
      );
    }
    badges.appendChild(
      createEl('span', {className: meta.pillClass}, meta.label),
    );
    head.appendChild(badges);
    card.appendChild(head);

    const stepperStates = computeBatchStepperStates(step);
    const stepperEl = createEl('div', {className: 'mini-stepper'});
    for (let idx = 0; idx < BATCH_STEPPER_LABELS.length; idx++) {
      const nodeState = stepperStates[idx] ?? 'pending';
      const stepLabel = BATCH_STEPPER_LABELS[idx] ?? '';
      const node = createEl('div', {className: `mini-step ${nodeState}`});
      const glyph =
        nodeState === 'done'
          ? '✓'
          : nodeState === 'failed'
            ? '!'
            : String(idx + 1);
      node.appendChild(createEl('div', {className: 'mini-step-circle'}, glyph));
      node.appendChild(
        createEl('div', {className: 'mini-step-label'}, stepLabel),
      );
      stepperEl.appendChild(node);
    }
    card.appendChild(stepperEl);

    if (step != null && stage !== 'not_submitted') {
      const track = createEl('div', {className: 'progress-track'});
      const fill = createEl('div', {className: 'progress-fill'});
      let barNote = '';

      if (stage === 'succeeded') {
        fill.classList.add('done');
        fill.style.width = '100%';
        barNote =
          step.totalRequests > 0
            ? `${step.totalRequests} / ${step.totalRequests} requests completed.`
            : 'All batch requests completed.';
      } else if (stage === 'partial') {
        fill.classList.add('warn');
        const pct =
          step.totalRequests > 0
            ? Math.min(
                100,
                Math.round((step.succeededRequests / step.totalRequests) * 100),
              )
            : 100;
        fill.style.width = `${Math.max(8, pct)}%`;
        barNote =
          `${step.succeededRequests} succeeded, ${step.failedRequests} failed` +
          ` of ${step.totalRequests} total requests.`;
      } else if (stage === 'failed') {
        fill.classList.add('error');
        fill.style.width = '100%';
        barNote =
          step.failedRequests > 0
            ? `${step.failedRequests} failed of ${step.totalRequests} requests.`
            : 'Batch job failed before completion.';
      } else if (step.completedRequests > 0 && step.totalRequests > 0) {
        const pct = Math.max(
          4,
          Math.min(
            100,
            Math.round((step.completedRequests / step.totalRequests) * 100),
          ),
        );
        fill.style.width = `${pct}%`;
        barNote =
          `${step.completedRequests} / ${step.totalRequests} requests ` +
          `(${step.succeededRequests} ok, ${step.failedRequests} failed).`;
      } else {
        fill.classList.add('indeterminate');
        barNote = 'Gemini Platform reports chunked counts near completion.';
      }

      track.appendChild(fill);
      card.appendChild(track);
      card.appendChild(
        createEl('div', {className: 'progress-sub-note'}, barNote),
      );
    }

    const description =
      step?.stageDescription ||
      'No Gemini Platform Batch job submitted yet (Pilot or local Lanczos only).';
    card.appendChild(createEl('div', {className: 'muted'}, description));

    if (step != null && step.jobs.length > 0) {
      const shardBox = createEl('div', {className: 'batch-shard-summary'});
      for (const job of step.jobs) {
        const row = createEl('div', {className: 'batch-shard-row'});
        const completed = job.successfulCount + job.failedCount;
        const countPart =
          completed > 0
            ? `${completed}/${job.requestCount} done`
            : `${job.requestCount} reqs`;
        row.appendChild(
          createEl(
            'span',
            {},
            `Shard ${job.shard}: ${job.state} · ${countPart}`,
          ),
        );
        const consoleLink = createConsoleLink(
          job.consoleUrl,
          'View in Cloud Console ↗',
        );
        if (consoleLink) {
          row.appendChild(consoleLink);
        }
        shardBox.appendChild(row);
      }
      card.appendChild(shardBox);
    }

    container.appendChild(card);
  }
}

function scheduleAutoRefresh(runId: string): void {
  clearAutoRefreshTimer();
  if (!runId || wizardState.activeRunId !== runId) return;
  if (wizardState.autoRefreshUserDisabled) return;
  wizardState.autoRefreshTimerId = window.setTimeout(() => {
    void handleRefreshStatus(true);
  }, STEP4_AUTO_REFRESH_MS);
}

function syncAutoRefreshFromSummary(
  summary: ExportSummary,
  workerStatus: WorkerStatus | null = null,
  batchWorkers: BatchWorkersState | null = null,
): void {
  const toggle = getInputElement('auto-refresh-toggle');
  const hasActiveBatch =
    summary.anyRunning ||
    Boolean(summary.upscaleBatch?.isActive) ||
    Boolean(summary.generateBatch?.isActive);
  const isBatchWorkerActive = (ws: WorkerStatus | null): boolean =>
    ws != null &&
    !ws.isStale &&
    (ws.status === 'queued' || ws.status === 'running');
  const hasActiveWorker =
    isBatchWorkerActive(workerStatus) ||
    isBatchWorkerActive(batchWorkers?.upscale ?? null) ||
    isBatchWorkerActive(batchWorkers?.generate ?? null);
  const shouldPoll = hasActiveBatch || hasActiveWorker;
  const nowLabel = formatClockTime(new Date());

  if (!shouldPoll) {
    clearAutoRefreshTimer();
    const anySubmitted =
      (summary.upscaleBatch?.stage ?? 'not_submitted') !== 'not_submitted' ||
      (summary.generateBatch?.stage ?? 'not_submitted') !== 'not_submitted';
    updateAutoRefreshStatus(
      anySubmitted ? 'ok' : 'idle',
      anySubmitted
        ? `All batch jobs finished · Updated ${nowLabel}`
        : `No active batch jobs · Updated ${nowLabel}`,
    );
    return;
  }

  if (wizardState.autoRefreshUserDisabled) {
    clearAutoRefreshTimer();
    if (toggle) toggle.checked = false;
    updateAutoRefreshStatus(
      'paused',
      `Auto-refresh paused · Last updated ${nowLabel}`,
    );
    return;
  }

  if (toggle) toggle.checked = true;
  updateAutoRefreshStatus(
    'active',
    `Auto-refreshing every 12s · Updated ${nowLabel}`,
  );
  scheduleAutoRefresh(wizardState.activeRunId);
}

function renderExportSummary(
  summary: ExportSummary | null,
  workerStatus: WorkerStatus | null = null,
  batchWorkers: BatchWorkersState | null = null,
): void {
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

  renderBatchSteppers(summary);
  syncAutoRefreshFromSummary(summary, workerStatus, batchWorkers);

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
      const stage = stepRow.info?.stage ?? 'not_submitted';
      const meta = batchStageToMeta(stage);
      const stateCell = createEl('td');
      stateCell.appendChild(
        createEl('span', {className: meta.pillClass}, meta.label),
      );
      tr.appendChild(stateCell);

      const jobList = stepRow.info?.jobs ?? [];
      const detailsCell = createEl('td');
      if (jobList.length === 0) {
        detailsCell.textContent =
          'No Gemini Platform Batch job submitted (Pilot / Lanczos only).';
      } else {
        const listWrap = createEl('div', {className: 'table-shard-list'});
        for (const job of jobList) {
          const itemEl = createEl('div', {className: 'table-shard-item'});
          itemEl.appendChild(
            createEl(
              'span',
              {},
              `Shard ${job.shard}: ${job.state} (${job.requestCount} reqs)`,
            ),
          );
          const link = createConsoleLink(
            job.consoleUrl,
            'View in Cloud Console ↗',
          );
          if (link) {
            itemEl.appendChild(link);
          }
          listWrap.appendChild(itemEl);
        }
        detailsCell.appendChild(listWrap);
      }
      tr.appendChild(detailsCell);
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
  document.getElementById('batch-steppers-container')?.replaceChildren();
  updateAutoRefreshStatus(
    'idle',
    'Click "Refresh Status" to poll Gemini Platform Batch jobs.',
  );
  const jobsBody = document.getElementById('batch-jobs-table-body');
  if (jobsBody) {
    const row = createEl('tr');
    row.appendChild(
      createEl(
        'td',
        {colspan: '3', className: 'muted'},
        'Click "Refresh Status" to poll Gemini Platform Batch jobs.',
      ),
    );
    jobsBody.replaceChildren(row);
  }
}

function scheduleProbePoll(runId: string, remainingAttempts: number): void {
  clearProbeTimer();
  if (wizardState.activeRunId !== runId) return;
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
    payload = await apiFetch(`/api/runs/${encodeURIComponent(runId)}/progress`);
  } catch (err) {
    if (err instanceof Error && wizardState.activeRunId === runId) {
      scheduleProbePoll(runId, remainingAttempts);
    }
    return;
  }
  if (wizardState.activeRunId !== runId) return;
  const progress = parseProgressResponse(payload);
  const ws = progress.workerStatus;

  if (
    progress.probed ||
    (ws != null && ws.step === 'probe' && ws.status === 'completed')
  ) {
    clearProbeTimer();
    hideProgressCard('probe-progress-card');
    await loadRun(runId);
    showToast(`Catalog probing finished (${runId}).`, 'success');
    return;
  }

  if (ws != null && ws.step === 'probe' && ws.status === 'failed') {
    clearProbeTimer();
    renderProgressCard('probe-progress-card', {
      title: 'Catalog Image Dimension Audit',
      phase: 'failed',
      status: 'failed',
      message: ws.error || ws.message || 'Background probe failed.',
      current: ws.current,
      total: ws.total,
      percent: ws.percent,
      currentItem: ws.currentItem,
      startedAtMs: parseTimestampMs(ws.startedAt),
    });
    showToast(
      `Background probe failed: ${ws.error || 'unknown error'}`,
      'error',
    );
    return;
  }

  renderProgressCard('probe-progress-card', {
    title: 'Catalog Image Dimension Audit',
    phase: ws?.phase || 'probing',
    status: normalizeWorkerStatusState(ws?.status || 'running'),
    message: ws?.message || 'Probing source image dimensions...',
    current: ws?.current ?? 0,
    total: ws?.total ?? 0,
    percent: ws?.percent ?? null,
    currentItem: ws?.currentItem ?? null,
    startedAtMs: parseTimestampMs(ws?.startedAt ?? '') ?? Date.now(),
  });
  scheduleProbePoll(runId, remainingAttempts);
}

function schedulePilotPoll(
  runId: string,
  step: PilotStep,
  fallbackStartMs: number,
): void {
  clearPilotTimer();
  if (wizardState.activeRunId !== runId) return;
  wizardState.pilotTimerId = window.setTimeout(() => {
    void pollPilotOnce(runId, step, fallbackStartMs);
  }, PILOT_POLL_INTERVAL_MS);
}

async function pollPilotOnce(
  runId: string,
  step: PilotStep,
  fallbackStartMs: number,
): Promise<void> {
  if (wizardState.activeRunId !== runId) return;
  let payload: Map<string, unknown>;
  try {
    payload = await apiFetch(
      `/api/runs/${encodeURIComponent(runId)}/progress?include_pilot=1`,
    );
  } catch (err) {
    if (err instanceof Error && wizardState.pilotInFlight) {
      schedulePilotPoll(runId, step, fallbackStartMs);
    }
    return;
  }
  if (wizardState.activeRunId !== runId) return;

  const progress = parseProgressResponse(payload);
  const expectedStep = step === 'upscale' ? 'pilot_upscale' : 'pilot_generate';
  const cardTitle =
    step === 'upscale'
      ? 'Step 2A: Main Upscale Pilot'
      : 'Step 3A: Studio & Lifestyle Pilot';

  if (
    step === 'upscale' &&
    progress.pilotUpscale != null &&
    progress.pilotUpscale.results.length > 0
  ) {
    renderPilotUpscale(progress.pilotUpscale);
  } else if (
    step === 'generate' &&
    progress.pilotGenerate != null &&
    progress.pilotGenerate.results.length > 0
  ) {
    renderPilotGenerate(progress.pilotGenerate);
  }

  const ws = progress.workerStatus;
  if (ws != null && ws.step === expectedStep) {
    const startMs = parseTimestampMs(ws.startedAt) ?? fallbackStartMs;
    if (ws.status === 'completed' && !wizardState.pilotInFlight) {
      clearPilotTimer();
      renderProgressCard('pilot-progress-card', {
        title: cardTitle,
        phase: 'completed',
        status: 'completed',
        message: ws.message || 'Pilot finished.',
        current: ws.current,
        total: ws.total,
        percent: 100,
        currentItem: null,
        startedAtMs: startMs,
      });
      return;
    }
    if (ws.status === 'failed' && !wizardState.pilotInFlight) {
      clearPilotTimer();
      renderProgressCard('pilot-progress-card', {
        title: cardTitle,
        phase: 'failed',
        status: 'failed',
        message: ws.error || ws.message || 'Pilot failed.',
        current: ws.current,
        total: ws.total,
        percent: ws.percent,
        currentItem: null,
        startedAtMs: startMs,
      });
      return;
    }
    if (ws.status === 'queued' || ws.status === 'running') {
      renderProgressCard('pilot-progress-card', {
        title: cardTitle,
        phase: ws.phase || expectedStep,
        status: normalizeWorkerStatusState(ws.status),
        message: ws.message || 'Generating pilot previews...',
        current: ws.current,
        total: ws.total,
        percent: ws.percent,
        currentItem: ws.currentItem,
        startedAtMs: startMs,
      });
    }
  }

  if (
    wizardState.pilotInFlight ||
    (ws != null &&
      ws.step === expectedStep &&
      (ws.status === 'queued' || ws.status === 'running'))
  ) {
    schedulePilotPoll(runId, step, fallbackStartMs);
  }
}

function buildWorkerConsoleLinks(
  workerConsoleUrl: string,
  batchConsoleUrls: readonly BatchConsoleUrlEntry[] = [],
): readonly ProgressCardLink[] {
  const links: ProgressCardLink[] = [];
  if (batchConsoleUrls.length === 1) {
    const only = batchConsoleUrls[0];
    if (only && only.consoleUrl) {
      links.push({
        label: 'View Gemini Platform Batch Job in Cloud Console ↗',
        url: only.consoleUrl,
      });
    }
  } else if (batchConsoleUrls.length > 1) {
    for (const entry of batchConsoleUrls) {
      if (entry.consoleUrl) {
        links.push({
          label: `View Gemini Platform Batch Job (Shard ${entry.shard}) in Cloud Console ↗`,
          url: entry.consoleUrl,
        });
      }
    }
  }
  const safeWorkerUrl = sanitizeConsoleUrl(workerConsoleUrl);
  if (safeWorkerUrl) {
    links.push({
      label: 'View Worker in Cloud Console ↗',
      url: safeWorkerUrl,
    });
  }
  return links;
}

function buildBatchConsoleUrlsFromStep(
  stepInfo: BatchStepInfo | null,
): readonly BatchConsoleUrlEntry[] {
  if (stepInfo == null) return [];
  const entries: BatchConsoleUrlEntry[] = [];
  for (const job of stepInfo.jobs) {
    if (job.consoleUrl) {
      entries.push({
        shard: job.shard,
        jobName: job.jobName,
        consoleUrl: job.consoleUrl,
      });
    }
  }
  return entries;
}

function mergeExportSummaryWithPersistedJobs(
  exportSummary: ExportSummary | null,
  upscaleBatchJobs: BatchStepInfo | null,
  generateBatchJobs: BatchStepInfo | null,
): ExportSummary | null {
  if (
    exportSummary == null &&
    upscaleBatchJobs == null &&
    generateBatchJobs == null
  ) {
    return null;
  }
  const resolvedUpscale =
    exportSummary?.upscaleBatch != null &&
    exportSummary.upscaleBatch.jobs.length > 0
      ? exportSummary.upscaleBatch
      : (upscaleBatchJobs ?? exportSummary?.upscaleBatch ?? null);
  const resolvedGenerate =
    exportSummary?.generateBatch != null &&
    exportSummary.generateBatch.jobs.length > 0
      ? exportSummary.generateBatch
      : (generateBatchJobs ?? exportSummary?.generateBatch ?? null);
  const anyRunning =
    Boolean(exportSummary?.anyRunning) ||
    Boolean(resolvedUpscale?.isActive) ||
    Boolean(resolvedGenerate?.isActive);
  return {
    anyRunning,
    mainUpscaledOk: exportSummary?.mainUpscaledOk ?? 0,
    additionalOk: exportSummary?.additionalOk ?? 0,
    lifestyleOk: exportSummary?.lifestyleOk ?? 0,
    totalFailed: exportSummary?.totalFailed ?? 0,
    totalCostUsd: exportSummary?.totalCostUsd ?? 0,
    upscaleBatch: resolvedUpscale,
    generateBatch: resolvedGenerate,
    manifest: exportSummary?.manifest ?? null,
    zipFiles: exportSummary?.zipFiles ?? [],
    finalImagesGcsPrefix: exportSummary?.finalImagesGcsPrefix ?? '',
  };
}

function scheduleBatchStagePoll(
  runId: string,
  step: PilotStep,
  fallbackStartMs: number,
  remainingAttempts: number,
  fallbackConsoleUrl = '',
): void {
  clearBatchStageTimer(step);
  if (wizardState.activeRunId !== runId || remainingAttempts <= 0) return;
  const timerId = window.setTimeout(() => {
    wizardState.batchStageTimers.delete(step);
    void pollBatchStageOnce(
      runId,
      step,
      fallbackStartMs,
      remainingAttempts - 1,
      fallbackConsoleUrl,
    );
  }, BATCH_STAGE_POLL_INTERVAL_MS);
  wizardState.batchStageTimers.set(step, timerId);
}

async function pollBatchStageOnce(
  runId: string,
  step: PilotStep,
  fallbackStartMs: number,
  remainingAttempts: number,
  fallbackConsoleUrl = '',
): Promise<void> {
  if (wizardState.activeRunId !== runId) return;
  let payload: Map<string, unknown>;
  try {
    payload = await apiFetch(`/api/runs/${encodeURIComponent(runId)}/progress`);
  } catch (err) {
    if (err instanceof Error && wizardState.activeRunId === runId) {
      scheduleBatchStagePoll(
        runId,
        step,
        fallbackStartMs,
        remainingAttempts,
        fallbackConsoleUrl,
      );
    }
    return;
  }
  if (wizardState.activeRunId !== runId) return;

  const progress = parseProgressResponse(payload);
  const expectedStep =
    step === 'upscale' ? 'submit_upscale' : 'submit_generate';
  const stepWorker =
    step === 'upscale'
      ? progress.batchWorkers.upscale
      : progress.batchWorkers.generate;
  const ws =
    stepWorker ??
    (progress.workerStatus?.step === expectedStep
      ? progress.workerStatus
      : null);
  const stepJobs =
    step === 'upscale' ? progress.upscaleBatchJobs : progress.generateBatchJobs;

  const boxId =
    step === 'upscale' ? 'upscale-batch-status-box' : 'gen-batch-status-box';
  const cardTitle =
    step === 'upscale'
      ? 'Step 2B Batch Staging Worker'
      : 'Step 3B Batch Staging Worker';

  if (ws == null) {
    if (stepJobs != null && stepJobs.jobs.length > 0) {
      clearBatchStageTimer(step);
      renderProgressCard(boxId, {
        title: cardTitle,
        phase: 'completed',
        status: 'completed',
        message:
          'Submitted to Gemini Platform Batch. Ready to monitor in Step 4.',
        current: stepJobs.totalRequests,
        total: stepJobs.totalRequests,
        percent: 100,
        currentItem: null,
        startedAtMs: fallbackStartMs,
        links: buildWorkerConsoleLinks(
          fallbackConsoleUrl,
          buildBatchConsoleUrlsFromStep(stepJobs),
        ),
        action: {
          label: 'Monitor Progress in Step 4',
          className: 'btn btn-primary btn-sm',
          onClick: () => {
            setStep(4);
          },
        },
      });
      return;
    }
    scheduleBatchStagePoll(
      runId,
      step,
      fallbackStartMs,
      remainingAttempts,
      fallbackConsoleUrl,
    );
    return;
  }

  const startMs = parseTimestampMs(ws.startedAt) ?? fallbackStartMs;
  const effectiveWorkerUrl = ws.consoleUrl || fallbackConsoleUrl;
  const batchUrls =
    ws.batchConsoleUrls.length > 0
      ? ws.batchConsoleUrls
      : buildBatchConsoleUrlsFromStep(stepJobs);

  if (ws.status === 'completed') {
    clearBatchStageTimer(step);
    renderProgressCard(boxId, {
      title: cardTitle,
      phase: 'completed',
      status: 'completed',
      message:
        ws.message || 'Batch submission complete. Ready to monitor in Step 4.',
      current: ws.current,
      total: ws.total,
      percent: 100,
      currentItem: null,
      startedAtMs: startMs,
      links: buildWorkerConsoleLinks(effectiveWorkerUrl, batchUrls),
      action: {
        label: 'Monitor Progress in Step 4',
        className: 'btn btn-primary btn-sm',
        onClick: () => {
          setStep(4);
        },
      },
    });
    showToast(
      step === 'upscale'
        ? 'Step 2B Batch ready in Step 4.'
        : 'Step 3B Batch ready in Step 4.',
      'success',
    );
    return;
  }

  if (ws.isStale) {
    clearBatchStageTimer(step);
    const staleMin = Math.max(1, ws.staleMinutes);
    renderProgressCard(boxId, {
      title: cardTitle,
      phase: 'failed',
      status: 'failed',
      message:
        `Worker stopped responding (no updates for ${staleMin} min). ` +
        'Re-submitting is safe.',
      current: ws.current,
      total: ws.total,
      percent: ws.percent,
      currentItem: null,
      startedAtMs: startMs,
      links: buildWorkerConsoleLinks(effectiveWorkerUrl),
    });
    return;
  }

  if (ws.status === 'failed') {
    clearBatchStageTimer(step);
    renderProgressCard(boxId, {
      title: cardTitle,
      phase: 'failed',
      status: 'failed',
      message: ws.error || ws.message || 'Batch submission failed.',
      current: ws.current,
      total: ws.total,
      percent: ws.percent,
      currentItem: null,
      startedAtMs: startMs,
      links: buildWorkerConsoleLinks(effectiveWorkerUrl),
    });
    showToast(
      `Batch submission failed: ${ws.error || 'unknown error'}`,
      'error',
    );
    return;
  }

  renderProgressCard(boxId, {
    title: cardTitle,
    phase: ws.phase || 'starting',
    status: normalizeWorkerStatusState(ws.status),
    message: ws.message || 'Staging source images and submitting batch...',
    current: ws.current,
    total: ws.total,
    percent: ws.percent,
    currentItem: ws.currentItem,
    startedAtMs: startMs,
    links: buildWorkerConsoleLinks(effectiveWorkerUrl),
  });
  scheduleBatchStagePoll(
    runId,
    step,
    fallbackStartMs,
    remainingAttempts,
    effectiveWorkerUrl,
  );
}

function hydrateStep3BatchBox(
  runId: string,
  step: PilotStep,
  worker: WorkerStatus | null,
  batchInfo: BatchStepInfo | null,
): void {
  const boxId =
    step === 'upscale' ? 'upscale-batch-status-box' : 'gen-batch-status-box';
  const cardTitle =
    step === 'upscale'
      ? 'Step 2B Batch Staging Worker'
      : 'Step 3B Batch Staging Worker';
  if (worker != null && worker.isStale) {
    const staleMin = Math.max(1, worker.staleMinutes);
    renderProgressCard(boxId, {
      title: cardTitle,
      phase: 'failed',
      status: 'failed',
      message:
        `Worker stopped responding (no updates for ${staleMin} min). ` +
        'Re-submitting is safe.',
      current: worker.current,
      total: worker.total,
      percent: worker.percent,
      currentItem: null,
      startedAtMs: parseTimestampMs(worker.startedAt),
      links: buildWorkerConsoleLinks(worker.consoleUrl),
    });
    return;
  }

  const isActive =
    worker != null &&
    (worker.status === 'queued' || worker.status === 'running');

  if (isActive && worker != null) {
    const startMs = parseTimestampMs(worker.startedAt) ?? Date.now();
    renderProgressCard(boxId, {
      title: cardTitle,
      phase: worker.phase || 'starting',
      status: normalizeWorkerStatusState(worker.status),
      message:
        worker.message || 'Staging source images and submitting batch...',
      current: worker.current,
      total: worker.total,
      percent: worker.percent,
      currentItem: worker.currentItem,
      startedAtMs: startMs,
      links: buildWorkerConsoleLinks(worker.consoleUrl),
    });
    scheduleBatchStagePoll(
      runId,
      step,
      startMs,
      BATCH_STAGE_MAX_ATTEMPTS,
      worker.consoleUrl,
    );
    return;
  }

  if (worker != null && worker.status === 'failed') {
    renderProgressCard(boxId, {
      title: cardTitle,
      phase: 'failed',
      status: 'failed',
      message: worker.error || worker.message || 'Batch submission failed.',
      current: worker.current,
      total: worker.total,
      percent: worker.percent,
      currentItem: null,
      startedAtMs: parseTimestampMs(worker.startedAt),
      links: buildWorkerConsoleLinks(worker.consoleUrl),
    });
    return;
  }

  const hasSubmittedJobs = batchInfo != null && batchInfo.jobs.length > 0;
  if (hasSubmittedJobs || (worker != null && worker.status === 'completed')) {
    const batchUrls =
      worker != null && worker.batchConsoleUrls.length > 0
        ? worker.batchConsoleUrls
        : buildBatchConsoleUrlsFromStep(batchInfo);
    const totalCount =
      batchInfo != null && batchInfo.totalRequests > 0
        ? batchInfo.totalRequests
        : (worker?.total ?? 0);
    renderProgressCard(boxId, {
      title: cardTitle,
      phase: 'completed',
      status: 'completed',
      message:
        worker?.message ||
        (hasSubmittedJobs
          ? `Submitted ${batchInfo.jobs.length} Gemini Platform Batch shard(s). Ready to monitor in Step 4.`
          : 'Batch submission complete. Ready to monitor in Step 4.'),
      current: totalCount,
      total: totalCount,
      percent: 100,
      currentItem: null,
      startedAtMs: parseTimestampMs(worker?.startedAt ?? ''),
      links: buildWorkerConsoleLinks(worker?.consoleUrl ?? '', batchUrls),
      action: {
        label: 'Monitor Progress in Step 4',
        className: 'btn btn-primary btn-sm',
        onClick: () => {
          setStep(4);
        },
      },
    });
  }
}

function scheduleExportPoll(
  runId: string,
  fallbackStartMs: number,
  resumedFromRefresh = false,
): void {
  clearExportTimer();
  if (wizardState.activeRunId !== runId) return;
  if (!wizardState.exportInFlight && !resumedFromRefresh) return;
  wizardState.exportTimerId = window.setTimeout(() => {
    void pollExportOnce(runId, fallbackStartMs, resumedFromRefresh);
  }, EXPORT_POLL_INTERVAL_MS);
}

async function pollExportOnce(
  runId: string,
  fallbackStartMs: number,
  resumedFromRefresh = false,
): Promise<void> {
  if (wizardState.activeRunId !== runId) return;
  if (!wizardState.exportInFlight && !resumedFromRefresh) return;
  let payload: Map<string, unknown>;
  try {
    payload = await apiFetch(`/api/runs/${encodeURIComponent(runId)}/progress`);
  } catch (err) {
    if (
      err instanceof Error &&
      wizardState.activeRunId === runId &&
      (wizardState.exportInFlight || resumedFromRefresh)
    ) {
      scheduleExportPoll(runId, fallbackStartMs, resumedFromRefresh);
    }
    return;
  }
  if (wizardState.activeRunId !== runId) return;
  const progress = parseProgressResponse(payload);
  const ws = progress.workerStatus;
  if (ws != null && ws.step === 'export') {
    const startMs = parseTimestampMs(ws.startedAt) ?? fallbackStartMs;
    if (resumedFromRefresh && ws.status === 'completed') {
      clearExportTimer();
      renderProgressCard('export-progress-card', {
        title: 'Unpacking Outputs & Building ZIPs',
        phase: 'completed',
        status: 'completed',
        message: ws.message || 'Export complete — deliverables ready below.',
        current: ws.current,
        total: ws.total,
        percent: 100,
        currentItem: null,
        startedAtMs: startMs,
      });
      await handleRefreshStatus(true);
      return;
    }
    if (resumedFromRefresh && ws.status === 'failed') {
      clearExportTimer();
      renderProgressCard('export-progress-card', {
        title: 'Unpacking Outputs & Building ZIPs',
        phase: 'failed',
        status: 'failed',
        message: ws.error || ws.message || 'Export failed.',
        current: ws.current,
        total: ws.total,
        percent: ws.percent,
        currentItem: null,
        startedAtMs: startMs,
      });
      return;
    }
    renderProgressCard('export-progress-card', {
      title: 'Unpacking Outputs & Building ZIPs',
      phase: ws.phase || 'polling_batch',
      status: normalizeWorkerStatusState(ws.status),
      message: ws.message || 'Checking Gemini Platform Batch outputs...',
      current: ws.current,
      total: ws.total,
      percent: ws.percent,
      currentItem: ws.currentItem,
      startedAtMs: startMs,
    });
  }
  if (wizardState.exportInFlight || resumedFromRefresh) {
    scheduleExportPoll(runId, fallbackStartMs, resumedFromRefresh);
  }
}

function formatShortTimestamp(iso: string): string {
  const ms = parseTimestampMs(iso);
  if (ms == null) return '';
  const dt = new Date(ms);
  const pad2 = (n: number): string => String(n).padStart(2, '0');
  return (
    `${dt.getFullYear()}-${pad2(dt.getMonth() + 1)}-${pad2(dt.getDate())} ` +
    `${pad2(dt.getHours())}:${pad2(dt.getMinutes())}`
  );
}

function setTargetSizeSelectValue(targetSize: string): void {
  const select = getSelectElement('target-size-select');
  if (!select) return;
  for (const option of Array.from(
    select.querySelectorAll('option[data-custom-size="true"]'),
  )) {
    option.remove();
  }
  const desired = TARGET_SIZE_RE.test(targetSize)
    ? targetSize
    : DEFAULT_TARGET_SIZE;
  const hasOption = Array.from(select.options).some(
    (opt) => opt.value === desired,
  );
  if (!hasOption) {
    const customOpt = document.createElement('option');
    customOpt.value = desired;
    customOpt.textContent = `${desired} (Saved Run)`;
    customOpt.setAttribute('data-custom-size', 'true');
    select.appendChild(customOpt);
  }
  select.value = desired;
}

function readCurrentStep1Config(): Step1ConfigSnapshot {
  return {
    targetSize: getControlValue('target-size-select') || DEFAULT_TARGET_SIZE,
    fitMode: getControlValue('fit-mode-select') || DEFAULT_FIT_MODE,
    upscaleModel:
      getControlValue('upscale-model-select') || DEFAULT_UPSCALE_MODEL,
    generationModel:
      getControlValue('gen-model-select') || DEFAULT_GENERATION_MODEL,
  };
}

function resetDropzoneVisual(): void {
  document.getElementById('dropzone')?.classList.remove('bound');
  const titleEl = document.getElementById('csv-dropzone-title');
  if (titleEl) {
    titleEl.textContent = DEFAULT_DROPZONE_TITLE;
  }
  const subEl = document.getElementById('csv-file-name');
  if (subEl) {
    subEl.textContent = DEFAULT_DROPZONE_SUB;
  }
}

function resetStep1Form(): void {
  wizardState.activeRunMeta = null;
  wizardState.editingRunName = false;
  wizardState.selectedFile = null;
  const fileInput = getInputElement('csv-file-input');
  if (fileInput) {
    fileInput.value = '';
  }
  resetDropzoneVisual();
  setControlValue('run-name-input', '');
  setControlValue('sheet-url-input', '');
  setControlValue('sheet-tab-input', '');
  setSourceMode('csv', false);
  setTargetSizeSelectValue(DEFAULT_TARGET_SIZE);
  setControlValue('fit-mode-select', DEFAULT_FIT_MODE);
  setControlValue('upscale-model-select', DEFAULT_UPSCALE_MODEL);
  setControlValue('gen-model-select', DEFAULT_GENERATION_MODEL);

  setControlValue('pilot-count-input', String(DEFAULT_PILOT_COUNT));
  setControlValue('pilot-upscale-model', DEFAULT_UPSCALE_MODEL);
  setControlValue('pilot-gen-model', DEFAULT_GENERATION_MODEL);
  setControlValue('pilot-fit-mode', DEFAULT_FIT_MODE);
  setControlValue('batch-upscale-model', DEFAULT_UPSCALE_MODEL);
  setControlValue('batch-upscale-scope', 'all');
  setCheckboxChecked('batch-upscale-retry', false);
  setCheckboxChecked('batch-upscale-force', false);
  setControlValue('batch-gen-model', DEFAULT_GENERATION_MODEL);
  setCheckboxChecked('batch-gen-lifestyle', true);
  setCheckboxChecked('batch-gen-additional', true);
  setCheckboxChecked('batch-gen-retry', false);
  setCheckboxChecked('batch-gen-force', false);

  syncStep1BindingUi();
}

function createGoogleSheetLink(
  rawUrl: string,
  label: string,
  className = 'btn btn-secondary btn-sm',
): HTMLAnchorElement | null {
  const safeUrl = sanitizeGoogleSheetUrl(rawUrl);
  if (!safeUrl) return null;
  const link = document.createElement('a');
  link.href = safeUrl;
  link.target = '_blank';
  link.rel = 'noopener noreferrer';
  link.className = className;
  link.textContent = label;
  return link;
}

function syncStep1BindingUi(): void {
  const banner = document.getElementById('bound-run-banner');
  const saveBtn = getButtonElement('save-run-config-btn');
  const createBtn = getButtonElement('create-run-btn');
  const runMeta = wizardState.activeRunMeta;

  if (runMeta == null || !wizardState.activeRunId) {
    if (banner) {
      banner.classList.add('hidden');
      banner.classList.remove('dirty');
      banner.replaceChildren();
    }
    if (saveBtn) {
      saveBtn.classList.add('hidden');
      saveBtn.disabled = true;
      saveBtn.textContent = 'Save Run Config';
    }
    if (createBtn && !createBtn.disabled) {
      createBtn.textContent = 'Validate & Probe Catalog';
      createBtn.classList.add('btn-primary');
      createBtn.classList.remove('btn-secondary');
    }
    return;
  }

  const binding = resolveRunInputBinding(runMeta);
  const configDirty = hasUnsavedConfigChanges(
    runMeta,
    readCurrentStep1Config(),
  );
  const sourceModified = hasModifiedInputSource(
    runMeta,
    wizardState.sourceMode,
    wizardState.selectedFile != null,
    getControlValue('sheet-url-input'),
    getControlValue('sheet-tab-input'),
  );

  if (banner) {
    banner.classList.remove('hidden');
    banner.classList.toggle('dirty', configDirty || sourceModified);
    banner.replaceChildren();

    const info = createEl('div', {className: 'bound-run-info'});
    const head = createEl('div', {className: 'bound-run-head'});
    head.appendChild(
      createEl('span', {className: 'pill pill-info'}, 'BOUND TO RUN'),
    );
    if (wizardState.editingRunName) {
      const editRow = createEl('div', {className: 'bound-name-edit-row'});
      const nameInput = document.createElement('input');
      nameInput.type = 'text';
      nameInput.id = 'bound-run-name-input';
      nameInput.className = 'text-input bound-name-input';
      nameInput.maxLength = MAX_RUN_NAME_LENGTH;
      nameInput.placeholder = 'Display name (blank falls back to run ID)';
      nameInput.value = runMeta.runName;
      nameInput.addEventListener('keydown', (ev) => {
        if (ev.key === 'Enter') {
          ev.preventDefault();
          void handleSaveRunName(nameInput.value);
        } else if (ev.key === 'Escape') {
          ev.preventDefault();
          wizardState.editingRunName = false;
          syncStep1BindingUi();
        }
      });
      const saveNameBtn = createEl(
        'button',
        {
          type: 'button',
          id: 'save-run-name-btn',
          className: 'btn btn-primary btn-sm',
        },
        'Save',
      );
      saveNameBtn.addEventListener('click', () => {
        void handleSaveRunName(nameInput.value);
      });
      const cancelNameBtn = createEl(
        'button',
        {
          type: 'button',
          id: 'cancel-run-name-btn',
          className: 'btn btn-secondary btn-sm',
        },
        'Cancel',
      );
      cancelNameBtn.addEventListener('click', () => {
        wizardState.editingRunName = false;
        syncStep1BindingUi();
      });
      editRow.appendChild(nameInput);
      editRow.appendChild(saveNameBtn);
      editRow.appendChild(cancelNameBtn);
      head.appendChild(editRow);
      head.appendChild(
        createEl('code', {className: 'run-id-tag'}, runMeta.runId),
      );
    } else {
      head.appendChild(
        createEl('strong', {}, runMeta.runName || runMeta.runId),
      );
      if (runMeta.runName) {
        head.appendChild(
          createEl('code', {className: 'run-id-tag'}, runMeta.runId),
        );
      }
      const editNameBtn = createEl(
        'button',
        {
          type: 'button',
          id: 'edit-run-name-btn',
          className: 'btn btn-ghost btn-sm',
        },
        'Edit Name',
      );
      editNameBtn.addEventListener('click', () => {
        wizardState.editingRunName = true;
        syncStep1BindingUi();
        getInputElement('bound-run-name-input')?.focus();
      });
      head.appendChild(editNameBtn);
    }
    if (configDirty) {
      head.appendChild(
        createEl(
          'span',
          {className: 'pill pill-warn'},
          'Unsaved config changes',
        ),
      );
    } else if (sourceModified) {
      head.appendChild(
        createEl(
          'span',
          {className: 'pill pill-warn'},
          'New catalog source staged',
        ),
      );
    } else {
      head.appendChild(createEl('span', {className: 'pill pill-ok'}, 'Saved'));
    }
    info.appendChild(head);

    const metaParts: string[] = [];
    if (runMeta.sourceLabel) {
      metaParts.push(runMeta.sourceLabel);
    }
    if (binding.rowCount > 0) {
      metaParts.push(`${binding.rowCount} SKU(s)`);
    }
    const createdLabel = formatShortTimestamp(runMeta.createdAt);
    if (createdLabel) {
      metaParts.push(`Created ${createdLabel}`);
    }
    if (configDirty) {
      metaParts.push(
        'Click "Save Run Config" to persist settings to this run.',
      );
    } else if (sourceModified) {
      metaParts.push(
        'Click "Create New Run & Probe" to start a new run from this input.',
      );
    }
    info.appendChild(
      createEl('div', {className: 'bound-run-meta'}, metaParts.join(' · ')),
    );
    banner.appendChild(info);

    const actions = createEl('div', {className: 'bound-run-actions'});
    if (binding.sourceMode === 'sheet' && binding.sheetUrl) {
      const sheetLink = createGoogleSheetLink(
        binding.sheetUrl,
        'Open Google Sheet ↗',
      );
      if (sheetLink) {
        actions.appendChild(sheetLink);
      }
    } else if (binding.sourceMode === 'csv' && binding.csvArtifactPath) {
      actions.appendChild(
        createDownloadLink(
          `/api/runs/${encodeURIComponent(runMeta.runId)}/artifact/${
            binding.csvArtifactPath
          }`,
          'btn btn-secondary btn-sm',
          'Download Saved CSV',
        ),
      );
    }
    const newRunBtn = createEl(
      'button',
      {type: 'button', className: 'btn btn-ghost btn-sm'},
      '+ New Run',
    );
    newRunBtn.addEventListener('click', () => {
      const select = getSelectElement('run-select');
      if (select) {
        select.value = '';
      }
      void loadRun('');
    });
    actions.appendChild(newRunBtn);
    banner.appendChild(actions);
  }

  if (saveBtn) {
    saveBtn.classList.remove('hidden');
    saveBtn.disabled = !configDirty;
    saveBtn.textContent = configDirty ? 'Save Run Config' : 'Config Saved';
    saveBtn.classList.toggle('btn-primary', configDirty);
    saveBtn.classList.toggle('btn-secondary', !configDirty);
  }

  if (createBtn && !createBtn.disabled) {
    createBtn.textContent = 'Create New Run & Probe';
    const prioritizeSave = configDirty && !sourceModified;
    createBtn.classList.toggle('btn-primary', !prioritizeSave);
    createBtn.classList.toggle('btn-secondary', prioritizeSave);
  }
}

function hydrateStep1FromRun(runMeta: RunMetadata): void {
  wizardState.activeRunMeta = runMeta;
  wizardState.editingRunName = false;
  wizardState.selectedFile = null;
  setControlValue('run-name-input', '');
  const fileInput = getInputElement('csv-file-input');
  if (fileInput) {
    fileInput.value = '';
  }

  const binding = resolveRunInputBinding(runMeta);
  setSourceMode(binding.sourceMode, false);

  if (binding.sourceMode === 'sheet') {
    resetDropzoneVisual();
    setControlValue('sheet-url-input', binding.sheetUrl);
    setControlValue('sheet-tab-input', binding.sheetTab);
  } else {
    setControlValue('sheet-url-input', '');
    setControlValue('sheet-tab-input', '');
    document.getElementById('dropzone')?.classList.add('bound');
    const titleEl = document.getElementById('csv-dropzone-title');
    if (titleEl) {
      titleEl.textContent = binding.csvFilename
        ? `Saved Input File: ${binding.csvFilename}`
        : 'Saved CSV/TSV Catalog Bound to Run';
    }
    const subParts: string[] = [];
    if (binding.csvSizeBytes > 0) {
      subParts.push(formatBytes(binding.csvSizeBytes));
    }
    if (binding.rowCount > 0) {
      subParts.push(`${binding.rowCount} valid SKU(s) bound to this run`);
    }
    subParts.push('Drop or click to choose a new file for a new run');
    const subEl = document.getElementById('csv-file-name');
    if (subEl) {
      subEl.textContent = subParts.join(' · ');
    }
  }

  setTargetSizeSelectValue(binding.targetSize);
  setControlValue('fit-mode-select', binding.fitMode);
  setControlValue('upscale-model-select', binding.upscaleModel);
  setControlValue('gen-model-select', binding.generationModel);

  syncStep1BindingUi();
}

async function handleSaveRunConfig(): Promise<void> {
  const runId = wizardState.activeRunId;
  if (!runId) return;
  const saveBtn = getButtonElement('save-run-config-btn');
  if (saveBtn) {
    saveBtn.disabled = true;
    saveBtn.textContent = 'Saving...';
  }
  const current = readCurrentStep1Config();
  let payload: Map<string, unknown>;
  try {
    payload = await apiFetch(`/api/runs/${encodeURIComponent(runId)}/config`, {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({
        target_size: current.targetSize,
        fit_mode: current.fitMode,
        upscale_model: current.upscaleModel,
        generation_model: current.generationModel,
      }),
    });
  } catch (err) {
    showToast(`Failed saving config: ${readErrorMessage(err)}`, 'error');
    syncStep1BindingUi();
    return;
  }
  if (wizardState.activeRunId !== runId) return;
  const runMap = readMapOrNull(payload, 'run');
  if (runMap != null) {
    const updatedRun = parseRunMetadata(runMap);
    wizardState.activeRunMeta = updatedRun;
    setControlValue('pilot-upscale-model', updatedRun.upscaleModel);
    setControlValue('pilot-gen-model', updatedRun.generationModel);
    setControlValue('pilot-fit-mode', updatedRun.fitMode);
    setControlValue('batch-upscale-model', updatedRun.upscaleModel);
    setControlValue('batch-gen-model', updatedRun.generationModel);
    renderGaps(updatedRun);
  }
  syncStep1BindingUi();
  const runs = await fetchRunsOrEmpty();
  if (wizardState.activeRunId === runId) {
    renderRunSelector(runs);
  }
  showToast(`Saved configuration to ${runId}.`, 'success');
}

async function handleSaveRunName(rawValue: string): Promise<void> {
  const runId = wizardState.activeRunId;
  if (!runId) return;
  const trimmed = rawValue.trim();
  if (trimmed.length > MAX_RUN_NAME_LENGTH) {
    showToast(
      `Run name must be ${MAX_RUN_NAME_LENGTH} characters or fewer.`,
      'error',
    );
    return;
  }
  if (CONTROL_CHARS_INLINE_RE.test(trimmed)) {
    showToast('Run name must not contain control characters.', 'error');
    return;
  }
  const saveBtn = getButtonElement('save-run-name-btn');
  if (saveBtn) {
    saveBtn.disabled = true;
    saveBtn.textContent = 'Saving...';
  }
  let payload: Map<string, unknown>;
  try {
    payload = await apiFetch(`/api/runs/${encodeURIComponent(runId)}/name`, {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({run_name: trimmed}),
    });
  } catch (err) {
    showToast(`Failed updating run name: ${readErrorMessage(err)}`, 'error');
    if (saveBtn) {
      saveBtn.disabled = false;
      saveBtn.textContent = 'Save';
    }
    return;
  }
  if (wizardState.activeRunId !== runId) return;
  const runMap = readMapOrNull(payload, 'run');
  if (runMap != null) {
    const updatedRun = parseRunMetadata(runMap);
    wizardState.activeRunMeta = updatedRun;
    renderGaps(updatedRun);
  }
  wizardState.editingRunName = false;
  syncStep1BindingUi();
  const runs = await fetchRunsOrEmpty();
  if (wizardState.activeRunId === runId) {
    renderRunSelector(runs);
  }
  showToast(
    trimmed
      ? `Renamed run to "${trimmed}".`
      : `Cleared custom name for ${runId}.`,
    'success',
  );
}

async function loadRun(runId: string): Promise<void> {
  clearAllTimers();
  wizardState.autoRefreshUserDisabled = false;
  const loadVersion = ++wizardState.runLoadVersion;
  // Set activeRunId synchronously BEFORE awaiting network I/O so any stale
  // in-flight polls from a previous run fail their activeRunId guards.
  wizardState.activeRunId = runId;
  syncUrlState();
  const toggle = getInputElement('auto-refresh-toggle');
  if (toggle) toggle.checked = true;

  if (!runId) {
    resetRunPanels();
    resetStep1Form();
    return;
  }
  let payload: Map<string, unknown>;
  try {
    payload = await apiFetch(`/api/runs/${encodeURIComponent(runId)}`);
  } catch (err) {
    if (loadVersion === wizardState.runLoadVersion) {
      wizardState.activeRunId = '';
      syncUrlState();
      resetRunPanels();
      resetStep1Form();
    }
    showToast(`Failed loading run: ${readErrorMessage(err)}`, 'error');
    return;
  }
  if (loadVersion !== wizardState.runLoadVersion) return;
  const detail = parseRunDetail(payload);
  if (detail == null) {
    wizardState.activeRunId = '';
    syncUrlState();
    resetRunPanels();
    resetStep1Form();
    return;
  }
  resetRunPanels();

  const runMeta = detail.run;
  hydrateStep1FromRun(runMeta);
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

  // Hydrate Step 3 batch cards independently from per-step persisted state.
  hydrateStep3BatchBox(
    runId,
    'upscale',
    detail.batchWorkers.upscale ??
      (detail.workerStatusObj?.step === 'submit_upscale'
        ? detail.workerStatusObj
        : null),
    detail.upscaleBatchJobs,
  );
  hydrateStep3BatchBox(
    runId,
    'generate',
    detail.batchWorkers.generate ??
      (detail.workerStatusObj?.step === 'submit_generate'
        ? detail.workerStatusObj
        : null),
    detail.generateBatchJobs,
  );

  // Hydrate Step 4 immediately from exportSummary and/or persisted batch jobs.
  const effectiveSummary = mergeExportSummaryWithPersistedJobs(
    detail.exportSummary,
    detail.upscaleBatchJobs,
    detail.generateBatchJobs,
  );
  if (effectiveSummary != null) {
    renderExportSummary(
      effectiveSummary,
      detail.workerStatusObj,
      detail.batchWorkers,
    );
  }

  // Trigger a silent live /status refresh whenever any batch job or batch
  // worker is submitted and not yet terminal so Step 4 seamlessly recovers.
  const isStepNonTerminal = (stepInfo: BatchStepInfo | null): boolean =>
    stepInfo != null &&
    (stepInfo.isActive ||
      (stepInfo.jobs.length > 0 &&
        stepInfo.stage !== 'succeeded' &&
        stepInfo.stage !== 'failed' &&
        stepInfo.stage !== 'partial'));
  const isWorkerRunning = (w: WorkerStatus | null): boolean =>
    w != null &&
    !w.isStale &&
    (w.status === 'queued' || w.status === 'running');
  if (
    isStepNonTerminal(effectiveSummary?.upscaleBatch ?? null) ||
    isStepNonTerminal(effectiveSummary?.generateBatch ?? null) ||
    isWorkerRunning(detail.batchWorkers.upscale) ||
    isWorkerRunning(detail.batchWorkers.generate)
  ) {
    void handleRefreshStatus(true);
  }

  // Resume active probe, pilot, or export progress cards.
  const ws = detail.workerStatusObj;
  const isGlobalWorkerActive = isWorkerRunning(ws);
  if (!runMeta.probed && (isGlobalWorkerActive || ws == null)) {
    const startMs = parseTimestampMs(ws?.startedAt ?? '') ?? Date.now();
    renderProgressCard('probe-progress-card', {
      title: 'Catalog Image Dimension Audit',
      phase: ws?.phase || 'probing',
      status: normalizeWorkerStatusState(ws?.status || 'running'),
      message: ws?.message || 'Probing source image dimensions...',
      current: ws?.current ?? 0,
      total: ws?.total ?? 0,
      percent: ws?.percent ?? null,
      currentItem: ws?.currentItem ?? null,
      startedAtMs: startMs,
    });
    scheduleProbePoll(runId, PROBE_MAX_ATTEMPTS);
  } else if (isGlobalWorkerActive && ws != null) {
    const startMs = parseTimestampMs(ws.startedAt) ?? Date.now();
    if (ws.step === 'pilot_upscale' || ws.step === 'pilot_generate') {
      const pilotStep: PilotStep =
        ws.step === 'pilot_upscale' ? 'upscale' : 'generate';
      renderProgressCard('pilot-progress-card', {
        title:
          pilotStep === 'upscale'
            ? 'Step 2A: Main Upscale Pilot'
            : 'Step 3A: Studio & Lifestyle Pilot',
        phase: ws.phase || ws.step,
        status: normalizeWorkerStatusState(ws.status),
        message: ws.message || 'Generating pilot previews...',
        current: ws.current,
        total: ws.total,
        percent: ws.percent,
        currentItem: ws.currentItem,
        startedAtMs: startMs,
      });
      schedulePilotPoll(runId, pilotStep, startMs);
    } else if (ws.step === 'export') {
      renderProgressCard('export-progress-card', {
        title: 'Unpacking Outputs & Building ZIPs',
        phase: ws.phase || 'polling_batch',
        status: normalizeWorkerStatusState(ws.status),
        message: ws.message || 'Checking Gemini Platform Batch outputs...',
        current: ws.current,
        total: ws.total,
        percent: ws.percent,
        currentItem: ws.currentItem,
        startedAtMs: startMs,
      });
      scheduleExportPoll(runId, startMs, true);
    }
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
  const startMs = Date.now();
  renderProgressCard('probe-progress-card', {
    title: 'Catalog Image Dimension Audit',
    phase: 'probing',
    status: 'running',
    message: 'Validating catalog schema and probing source image dimensions...',
    current: 0,
    total: 0,
    percent: null,
    currentItem: null,
    startedAtMs: startMs,
  });
  try {
    const payload = await apiFetch('/api/runs', {
      method: 'POST',
      body: formData,
    });
    const runMap = readMapOrNull(payload, 'run');
    if (runMap == null) {
      hideProgressCard('probe-progress-card');
      return;
    }
    const runMeta = parseRunMetadata(runMap);
    wizardState.activeRunId = runMeta.runId;
    await loadConfigAndSchema();
    await loadRun(runMeta.runId);
    if (runMeta.probed && runMeta.gaps != null) {
      hideProgressCard('probe-progress-card');
      showToast(`Catalog audited (${runMeta.runId}).`, 'success');
    } else {
      showToast(
        `Run created (${runMeta.runId}); probing images in background...`,
        'info',
      );
      renderProgressCard('probe-progress-card', {
        title: 'Catalog Image Dimension Audit',
        phase: 'probing',
        status: 'running',
        message: 'Probing source image dimensions in background worker...',
        current: 0,
        total: 0,
        percent: null,
        currentItem: null,
        startedAtMs: startMs,
      });
      scheduleProbePoll(runMeta.runId, PROBE_MAX_ATTEMPTS);
    }
  } catch (err) {
    hideProgressCard('probe-progress-card');
    handleInputError(err);
  } finally {
    if (button) {
      button.disabled = false;
    }
    syncStep1BindingUi();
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
  const runId = wizardState.activeRunId;
  if (!runId) {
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

  const startMs = Date.now();
  const cardTitle =
    step === 'upscale'
      ? 'Step 2A: Main Upscale Pilot'
      : 'Step 3A: Studio & Lifestyle Pilot';
  wizardState.pilotInFlight = true;
  renderProgressCard('pilot-progress-card', {
    title: cardTitle,
    phase: step === 'upscale' ? 'pilot_upscale' : 'pilot_generate',
    status: 'running',
    message: `Starting ${step} pilot for up to ${count} SKU(s)...`,
    current: 0,
    total: 0,
    percent: null,
    currentItem: null,
    startedAtMs: startMs,
  });
  schedulePilotPoll(runId, step, startMs);

  let payload: Map<string, unknown>;
  try {
    payload = await apiFetch(`/api/runs/${encodeURIComponent(runId)}/pilot`, {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({
        step,
        model,
        fit_mode: fitMode,
        count,
        async_job: false,
      }),
    });
  } catch (err) {
    wizardState.pilotInFlight = false;
    clearPilotTimer();
    const errMsg = readErrorMessage(err);
    if (wizardState.activeRunId === runId) {
      renderProgressCard('pilot-progress-card', {
        title: cardTitle,
        phase: 'failed',
        status: 'failed',
        message: errMsg || 'Pilot failed.',
        current: 0,
        total: 0,
        percent: null,
        currentItem: null,
        startedAtMs: startMs,
      });
    }
    showToast(`Pilot failed: ${errMsg}`, 'error');
    return;
  } finally {
    wizardState.pilotInFlight = false;
    clearPilotTimer();
    if (button) {
      button.disabled = false;
      button.textContent = originalText;
    }
  }

  if (wizardState.activeRunId !== runId) return;
  const resultMap = readMapOrNull(payload, 'result');
  let completedMsg = `Pilot (${step}) completed.`;
  let finalCount = 0;
  if (resultMap != null) {
    if (step === 'upscale') {
      const parsed = parsePilotUpscale(resultMap);
      renderPilotUpscale(parsed);
      finalCount = parsed.count;
      completedMsg =
        `Completed ${parsed.okCount}/${parsed.count} main image upscale(s) ` +
        `in ${parsed.wallSec}s ($${parsed.totalCostUsd.toFixed(4)} USD).`;
    } else {
      const parsed = parsePilotGenerate(resultMap);
      renderPilotGenerate(parsed);
      finalCount = parsed.okAssets;
      completedMsg =
        `Generated ${parsed.okAssets} asset(s) across ${parsed.count} SKU(s) ` +
        `in ${parsed.wallSec}s ($${parsed.totalCostUsd.toFixed(4)} USD).`;
    }
  }
  renderProgressCard('pilot-progress-card', {
    title: cardTitle,
    phase: 'completed',
    status: 'completed',
    message: completedMsg,
    current: finalCount,
    total: finalCount,
    percent: 100,
    currentItem: null,
    startedAtMs: startMs,
  });
  showToast(`Pilot (${step}) completed.`, 'success');
}

async function handleRefreshStatus(silent = false): Promise<void> {
  const runId = wizardState.activeRunId;
  if (!runId) {
    if (!silent) {
      showToast('Select or create a run first.', 'error');
    }
    return;
  }
  const button = getButtonElement('refresh-status-btn');
  if (button && !silent) button.disabled = true;
  try {
    const payload = await apiFetch(
      `/api/runs/${encodeURIComponent(runId)}/status`,
    );
    if (wizardState.activeRunId !== runId) return;
    const summaryMap = readMapOrNull(payload, 'summary');
    const workerMap = readMapOrNull(payload, 'worker_status');
    const workerStatus =
      workerMap != null ? parseWorkerStatus(workerMap) : null;
    const batchWorkers = parseBatchWorkers(payload);
    if (summaryMap != null) {
      renderExportSummary(
        parseExportSummary(summaryMap),
        workerStatus,
        batchWorkers,
      );
    }
    if (!silent) {
      showToast('Batch status refreshed.', 'success');
    }
  } catch (err) {
    if (!silent) {
      showToast(`Status refresh failed: ${readErrorMessage(err)}`, 'error');
    } else {
      updateAutoRefreshStatus(
        'paused',
        `Refresh check failed: ${readErrorMessage(err)}`,
      );
    }
  } finally {
    if (button && !silent) button.disabled = false;
  }
}

async function handleTriggerExport(): Promise<void> {
  const runId = wizardState.activeRunId;
  if (!runId) {
    showToast('Select or create a run first.', 'error');
    return;
  }
  const button = getButtonElement('trigger-export-btn');
  if (button) {
    button.disabled = true;
    button.textContent = 'Building ZIPs...';
  }
  const startMs = Date.now();
  wizardState.exportInFlight = true;
  renderProgressCard('export-progress-card', {
    title: 'Unpacking Outputs & Building ZIPs',
    phase: 'polling_batch',
    status: 'running',
    message: 'Checking Gemini Platform Batch job status...',
    current: 0,
    total: 0,
    percent: null,
    currentItem: null,
    startedAtMs: startMs,
  });
  scheduleExportPoll(runId, startMs);

  try {
    const payload = await apiFetch(
      `/api/runs/${encodeURIComponent(runId)}/export`,
      {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({build_zips: true, async_job: false}),
      },
    );
    if (wizardState.activeRunId !== runId) return;
    const resultMap = readMapOrNull(payload, 'result');
    if (resultMap != null) {
      const parsed = parseExportSummary(resultMap);
      renderExportSummary(parsed);
      renderProgressCard('export-progress-card', {
        title: 'Unpacking Outputs & Building ZIPs',
        phase: 'completed',
        status: 'completed',
        message:
          `Export complete — ${parsed.zipFiles.length} ZIP archive(s) and ` +
          'cost manifest CSV ready below.',
        current: parsed.zipFiles.length,
        total: parsed.zipFiles.length,
        percent: 100,
        currentItem: null,
        startedAtMs: startMs,
      });
    }
    showToast('Export complete — deliverables ready below.', 'success');
  } catch (err) {
    const errMsg = readErrorMessage(err);
    if (wizardState.activeRunId === runId) {
      renderProgressCard('export-progress-card', {
        title: 'Unpacking Outputs & Building ZIPs',
        phase: 'failed',
        status: 'failed',
        message: errMsg || 'Export failed.',
        current: 0,
        total: 0,
        percent: null,
        currentItem: null,
        startedAtMs: startMs,
      });
    }
    showToast(`Export failed: ${errMsg}`, 'error');
  } finally {
    wizardState.exportInFlight = false;
    clearExportTimer();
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
  const runId = wizardState.activeRunId;
  if (!runId) {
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
      const startMs = Date.now();
      const payload = await apiFetch(
        `/api/runs/${encodeURIComponent(runId)}/batch`,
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
      if (wizardState.activeRunId !== runId) return;
      const mode = readString(payload, 'mode', 'worker');
      const consoleUrl = sanitizeConsoleUrl(readString(payload, 'console_url'));
      renderProgressCard('upscale-batch-status-box', {
        title: 'Step 2B Batch Staging Worker',
        phase: 'starting',
        status: 'queued',
        message: `Dispatched via ${mode}. Starting worker...`,
        current: 0,
        total: 0,
        percent: null,
        currentItem: null,
        startedAtMs: startMs,
        links: buildWorkerConsoleLinks(consoleUrl),
      });
      scheduleBatchStagePoll(
        runId,
        'upscale',
        startMs,
        BATCH_STAGE_MAX_ATTEMPTS,
        consoleUrl,
      );
      showToast('Step 2B Batch dispatched.', 'success');
    },
  );
}

function promptGenerateBatch(): void {
  const runId = wizardState.activeRunId;
  if (!runId) {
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
      const startMs = Date.now();
      const payload = await apiFetch(
        `/api/runs/${encodeURIComponent(runId)}/batch`,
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
      if (wizardState.activeRunId !== runId) return;
      const mode = readString(payload, 'mode', 'worker');
      const consoleUrl = sanitizeConsoleUrl(readString(payload, 'console_url'));
      renderProgressCard('gen-batch-status-box', {
        title: 'Step 3B Batch Staging Worker',
        phase: 'starting',
        status: 'queued',
        message: `Dispatched via ${mode}. Starting worker...`,
        current: 0,
        total: 0,
        percent: null,
        currentItem: null,
        startedAtMs: startMs,
        links: buildWorkerConsoleLinks(consoleUrl),
      });
      scheduleBatchStagePoll(
        runId,
        'generate',
        startMs,
        BATCH_STAGE_MAX_ATTEMPTS,
        consoleUrl,
      );
      showToast('Step 3B Batch dispatched.', 'success');
    },
  );
}

function setSelectedFile(file: File): void {
  wizardState.selectedFile = file;
  document.getElementById('dropzone')?.classList.remove('bound');
  const titleEl = document.getElementById('csv-dropzone-title');
  if (titleEl) {
    titleEl.textContent = 'Selected File Ready to Upload';
  }
  const label = document.getElementById('csv-file-name');
  if (label) {
    label.textContent = `${file.name} (${formatBytes(file.size)})`;
  }
  if (wizardState.activeRunMeta != null) {
    syncStep1BindingUi();
  }
}

function findSelectedPromptCategory(): EditablePromptCategory | null {
  const pm = wizardState.promptModal;
  if (pm.selectedTarget === 'upscale') return null;
  for (const cat of pm.categories) {
    if (cat.draftId === pm.selectedTarget || cat.key === pm.selectedTarget) {
      return cat;
    }
  }
  return null;
}

function hydratePromptModalFromResponse(
  payload: ReadonlyMap<string, unknown>,
  preferredTarget = '',
): void {
  const pm = wizardState.promptModal;
  const promptsMap = readMapOrNull(payload, 'prompts');
  const defaultsMap = readMapOrNull(payload, 'defaults');
  if (promptsMap != null) {
    const parsed = parsePromptConfig(promptsMap);
    pm.upscalePrompt = parsed.upscalePrompt;
    pm.categories = parsed.categories.map((cat) =>
      toEditablePromptCategory(cat),
    );
  }
  if (defaultsMap != null) {
    pm.defaults = parsePromptConfig(defaultsMap);
  }
  pm.confirmAction = null;
  pm.errorMessage = '';

  const candidate = preferredTarget || pm.selectedTarget || 'upscale';
  if (
    candidate === 'upscale' ||
    pm.categories.some(
      (cat) => cat.draftId === candidate || cat.key === candidate,
    )
  ) {
    pm.selectedTarget = candidate;
  } else {
    pm.selectedTarget = 'upscale';
  }
}

function closePromptsModal(): void {
  const pm = wizardState.promptModal;
  pm.open = false;
  pm.confirmAction = null;
  pm.errorMessage = '';
  document.getElementById('prompts-modal')?.classList.add('hidden');
}

function renderPromptsError(): void {
  const banner = document.getElementById('prompts-error-banner');
  if (!banner) return;
  const msg = wizardState.promptModal.errorMessage;
  if (!msg) {
    banner.classList.add('hidden');
    banner.textContent = '';
    return;
  }
  banner.textContent = msg;
  banner.classList.remove('hidden');
}

function renderPromptsNav(): void {
  const nav = document.getElementById('prompts-nav-list');
  if (!nav) return;
  nav.replaceChildren();
  const pm = wizardState.promptModal;

  const makeNavButton = (
    targetId: string,
    labelText: string,
    badgeText = '',
    badgeClass = 'pill pill-info',
  ): HTMLButtonElement => {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className =
      pm.selectedTarget === targetId
        ? 'prompts-nav-item active'
        : 'prompts-nav-item';
    btn.setAttribute('data-prompt-target', targetId);
    btn.appendChild(
      createEl(
        'span',
        {className: 'prompts-nav-item-label'},
        labelText || 'Untitled Category',
      ),
    );
    if (badgeText) {
      btn.appendChild(createEl('span', {className: badgeClass}, badgeText));
    }
    btn.addEventListener('click', () => {
      pm.selectedTarget = targetId;
      pm.confirmAction = null;
      pm.errorMessage = '';
      renderPromptsModal();
    });
    return btn;
  };

  nav.appendChild(makeNavButton('upscale', 'Main Upscale Prompt'));

  const customCats = pm.categories.filter((cat) => !cat.isBuiltin);
  if (customCats.length > 0) {
    nav.appendChild(
      createEl(
        'div',
        {className: 'prompts-nav-section-label'},
        `Custom Categories (${customCats.length})`,
      ),
    );
    for (const cat of customCats) {
      nav.appendChild(
        makeNavButton(cat.draftId, cat.label || 'New Category', 'Custom'),
      );
    }
  }

  const builtinCats = pm.categories.filter((cat) => cat.isBuiltin);
  if (builtinCats.length > 0) {
    nav.appendChild(
      createEl(
        'div',
        {className: 'prompts-nav-section-label'},
        `Built-in Categories (${builtinCats.length})`,
      ),
    );
    for (const cat of builtinCats) {
      nav.appendChild(
        makeNavButton(
          cat.draftId,
          cat.label,
          cat.isDefaultFallback ? 'Fallback' : '',
          'pill pill-neutral',
        ),
      );
    }
  }
}

function buildPromptTextareaField(
  fieldId: string,
  labelText: string,
  value: string,
  placeholder: string,
  tall: boolean,
  hintText: string,
  onChange: (nextVal: string) => void,
): HTMLElement {
  const wrap = createEl('div', {className: 'field'});
  const head = createEl('div', {className: 'prompts-field-head'});
  head.appendChild(createEl('label', {for: fieldId}, labelText));
  const countEl = createEl(
    'span',
    {className: 'prompts-char-count'},
    `${value.length} / ${MAX_PROMPT_CHARS}`,
  );
  head.appendChild(countEl);
  wrap.appendChild(head);

  const area = document.createElement('textarea');
  area.id = fieldId;
  area.className = tall ? 'prompts-textarea tall' : 'prompts-textarea';
  area.maxLength = MAX_PROMPT_CHARS;
  area.placeholder = placeholder;
  area.value = value;
  area.addEventListener('input', () => {
    onChange(area.value);
    countEl.textContent = `${area.value.length} / ${MAX_PROMPT_CHARS}`;
  });
  wrap.appendChild(area);

  if (hintText) {
    wrap.appendChild(
      createEl('div', {className: 'prompts-field-hint'}, hintText),
    );
  }
  return wrap;
}

function renderPromptsFooter(): void {
  const left = document.getElementById('prompts-footer-left');
  const saveBtn = getButtonElement('prompts-save-btn');
  const pm = wizardState.promptModal;
  if (saveBtn) {
    saveBtn.disabled = pm.saving;
    saveBtn.textContent = pm.saving ? 'Saving...' : 'Save Changes';
  }
  if (!left) return;
  left.replaceChildren();
  if (pm.confirmAction === 'reset_all') {
    left.appendChild(
      createEl(
        'span',
        {},
        'Reset Main Upscale + all 6 built-in categories to defaults?',
      ),
    );
    const okBtn = createEl(
      'button',
      {type: 'button', className: 'btn btn-danger btn-sm'},
      'Confirm Reset All',
    );
    okBtn.addEventListener('click', () => {
      void handleExecutePromptReset('all');
    });
    const cancelBtn = createEl(
      'button',
      {type: 'button', className: 'btn btn-secondary btn-sm'},
      'Cancel',
    );
    cancelBtn.addEventListener('click', () => {
      pm.confirmAction = null;
      renderPromptsFooter();
    });
    left.appendChild(okBtn);
    left.appendChild(cancelBtn);
    return;
  }
  left.appendChild(
    createEl(
      'span',
      {},
      'Global across all runs · Edited prompts regenerate fresh images.',
    ),
  );
  const resetAllBtn = createEl(
    'button',
    {
      type: 'button',
      id: 'prompts-reset-all-btn',
      className: 'btn btn-ghost btn-sm',
    },
    'Reset Built-ins',
  );
  resetAllBtn.addEventListener('click', () => {
    pm.confirmAction = 'reset_all';
    renderPromptsEditor();
    renderPromptsFooter();
  });
  left.appendChild(resetAllBtn);
}

function renderPromptsEditor(): void {
  const pane = document.getElementById('prompts-editor-pane');
  if (!pane) return;
  pane.replaceChildren();
  const pm = wizardState.promptModal;

  if (pm.selectedTarget === 'upscale') {
    const head = createEl('div', {className: 'prompts-editor-head'});
    head.appendChild(createEl('h4', {}, 'Main Upscale Prompt'));
    const resetBtn = createEl(
      'button',
      {
        type: 'button',
        id: 'prompt-reset-upscale-btn',
        className: 'btn btn-secondary btn-sm',
      },
      'Reset to Default',
    );
    resetBtn.addEventListener('click', () => {
      pm.confirmAction = 'reset_current';
      renderPromptsEditor();
      renderPromptsFooter();
    });
    head.appendChild(resetBtn);
    pane.appendChild(head);

    if (pm.confirmAction === 'reset_current') {
      const strip = createEl('div', {className: 'prompts-inline-confirm'});
      strip.appendChild(
        createEl(
          'span',
          {},
          'Reset Main Upscale Prompt to built-in default and save immediately?',
        ),
      );
      const btns = createEl('div', {className: 'btn-group'});
      const confirmBtn = createEl(
        'button',
        {type: 'button', className: 'btn btn-danger btn-sm'},
        'Confirm Reset',
      );
      confirmBtn.addEventListener('click', () => {
        void handleExecutePromptReset('upscale');
      });
      const cancelBtn = createEl(
        'button',
        {type: 'button', className: 'btn btn-secondary btn-sm'},
        'Cancel',
      );
      cancelBtn.addEventListener('click', () => {
        pm.confirmAction = null;
        renderPromptsEditor();
      });
      btns.appendChild(confirmBtn);
      btns.appendChild(cancelBtn);
      strip.appendChild(btns);
      pane.appendChild(strip);
    }

    pane.appendChild(
      buildPromptTextareaField(
        'prompt-upscale-textarea',
        'Super-Resolution Prompt (Step 2A & 2B Gemini Upscaling)',
        pm.upscalePrompt,
        'Enter faithful product super-resolution prompt...',
        true,
        'Applies globally to Gemini main image upscaling across all runs (Lanczos does not use a prompt).',
        (nextVal) => {
          pm.upscalePrompt = nextVal;
        },
      ),
    );
    return;
  }

  const cat = findSelectedPromptCategory();
  if (cat == null) return;

  const head = createEl('div', {className: 'prompts-editor-head'});
  const titleGroup = createEl('div', {className: 'badge-row'});
  titleGroup.appendChild(
    createEl('h4', {}, cat.label || 'New Custom Category'),
  );
  if (cat.isBuiltin) {
    titleGroup.appendChild(
      createEl(
        'span',
        {className: 'pill pill-neutral'},
        cat.isDefaultFallback ? 'Built-in Fallback' : 'Built-in',
      ),
    );
  } else {
    titleGroup.appendChild(
      createEl('span', {className: 'pill pill-info'}, 'Custom Priority'),
    );
  }
  head.appendChild(titleGroup);

  if (cat.isBuiltin) {
    const resetBtn = createEl(
      'button',
      {
        type: 'button',
        id: 'prompt-reset-category-btn',
        className: 'btn btn-secondary btn-sm',
      },
      'Reset to Default',
    );
    resetBtn.addEventListener('click', () => {
      pm.confirmAction = 'reset_current';
      renderPromptsEditor();
      renderPromptsFooter();
    });
    head.appendChild(resetBtn);
  } else {
    const deleteBtn = createEl(
      'button',
      {
        type: 'button',
        id: 'prompt-delete-category-btn',
        className: 'btn btn-danger-ghost btn-sm',
      },
      'Delete Category',
    );
    deleteBtn.addEventListener('click', () => {
      pm.confirmAction = 'delete';
      renderPromptsEditor();
      renderPromptsFooter();
    });
    head.appendChild(deleteBtn);
  }
  pane.appendChild(head);

  if (pm.confirmAction === 'reset_current' && cat.isBuiltin) {
    const strip = createEl('div', {className: 'prompts-inline-confirm'});
    strip.appendChild(
      createEl(
        'span',
        {},
        `Reset "${cat.label}" keywords and prompts to built-in defaults and save immediately?`,
      ),
    );
    const btns = createEl('div', {className: 'btn-group'});
    const confirmBtn = createEl(
      'button',
      {type: 'button', className: 'btn btn-danger btn-sm'},
      'Confirm Reset',
    );
    confirmBtn.addEventListener('click', () => {
      void handleExecutePromptReset(cat.key);
    });
    const cancelBtn = createEl(
      'button',
      {type: 'button', className: 'btn btn-secondary btn-sm'},
      'Cancel',
    );
    cancelBtn.addEventListener('click', () => {
      pm.confirmAction = null;
      renderPromptsEditor();
    });
    btns.appendChild(confirmBtn);
    btns.appendChild(cancelBtn);
    strip.appendChild(btns);
    pane.appendChild(strip);
  } else if (pm.confirmAction === 'delete' && !cat.isBuiltin) {
    const strip = createEl('div', {className: 'prompts-inline-confirm'});
    strip.appendChild(
      createEl(
        'span',
        {},
        `Remove custom category "${cat.label || 'New Category'}"? Click Save Changes to persist.`,
      ),
    );
    const btns = createEl('div', {className: 'btn-group'});
    const confirmBtn = createEl(
      'button',
      {type: 'button', className: 'btn btn-danger btn-sm'},
      'Confirm Delete',
    );
    confirmBtn.addEventListener('click', () => {
      pm.categories = pm.categories.filter(
        (entry) => entry.draftId !== cat.draftId,
      );
      pm.selectedTarget = pm.categories[0]?.draftId ?? 'upscale';
      pm.confirmAction = null;
      pm.errorMessage = '';
      renderPromptsModal();
    });
    const cancelBtn = createEl(
      'button',
      {type: 'button', className: 'btn btn-secondary btn-sm'},
      'Cancel',
    );
    cancelBtn.addEventListener('click', () => {
      pm.confirmAction = null;
      renderPromptsEditor();
    });
    btns.appendChild(confirmBtn);
    btns.appendChild(cancelBtn);
    strip.appendChild(btns);
    pane.appendChild(strip);
  }

  if (cat.isNew) {
    const copyField = createEl('div', {className: 'field'});
    copyField.appendChild(
      createEl(
        'label',
        {for: 'prompt-copy-from-select'},
        'Copy prompts from...',
      ),
    );
    const select = document.createElement('select');
    select.id = 'prompt-copy-from-select';
    select.className = 'select-input';
    const placeholderOpt = document.createElement('option');
    placeholderOpt.value = '';
    placeholderOpt.textContent =
      '-- Select an existing category to pre-fill --';
    select.appendChild(placeholderOpt);
    for (const sourceCat of pm.categories) {
      if (sourceCat.draftId === cat.draftId) continue;
      const opt = document.createElement('option');
      opt.value = sourceCat.draftId;
      opt.textContent = sourceCat.label || sourceCat.key;
      select.appendChild(opt);
    }
    select.addEventListener('change', () => {
      const picked = pm.categories.find(
        (entry) => entry.draftId === select.value,
      );
      if (!picked) return;
      cat.lifestyle = picked.lifestyle;
      cat.additional1 = picked.additional1;
      cat.additional2 = picked.additional2;
      cat.additional3 = picked.additional3;
      renderPromptsEditor();
    });
    copyField.appendChild(select);
    pane.appendChild(copyField);
  }

  const nameField = createEl('div', {className: 'field'});
  nameField.appendChild(
    createEl('label', {for: 'prompt-cat-label-input'}, 'Category Name'),
  );
  const nameInput = document.createElement('input');
  nameInput.type = 'text';
  nameInput.id = 'prompt-cat-label-input';
  nameInput.className = 'text-input';
  nameInput.maxLength = MAX_CATEGORY_LABEL_CHARS;
  nameInput.placeholder = 'e.g. Luxury Watches & Fine Jewelry';
  nameInput.value = cat.label;
  nameInput.addEventListener('input', () => {
    cat.label = nameInput.value;
    const navBtn = document.querySelector(
      `[data-prompt-target="${cat.draftId}"] .prompts-nav-item-label`,
    );
    if (navBtn) {
      navBtn.textContent = cat.label.trim() || 'Untitled Category';
    }
  });
  nameField.appendChild(nameInput);
  pane.appendChild(nameField);

  const kwField = createEl('div', {className: 'field'});
  kwField.appendChild(
    createEl(
      'label',
      {for: 'prompt-cat-keywords-input'},
      'GPC Match Keywords / IDs (comma-separated)',
    ),
  );
  if (cat.isDefaultFallback) {
    kwField.appendChild(
      createEl(
        'div',
        {className: 'prompts-field-hint'},
        'Default fallback category — automatically receives every item whose google_product_category does not match a custom or other built-in category.',
      ),
    );
  } else {
    const kwInput = document.createElement('input');
    kwInput.type = 'text';
    kwInput.id = 'prompt-cat-keywords-input';
    kwInput.className = 'text-input';
    kwInput.placeholder = 'e.g. 201, watches, luxury timepieces, chronographs';
    kwInput.value = cat.keywordsText;
    kwInput.addEventListener('input', () => {
      cat.keywordsText = kwInput.value;
    });
    kwField.appendChild(kwInput);
    kwField.appendChild(
      createEl(
        'div',
        {className: 'prompts-field-hint'},
        'Matches against google_product_category only (case-insensitive path substrings or exact numeric GPC IDs). Custom categories always take priority over built-in categories.',
      ),
    );
  }
  pane.appendChild(kwField);

  pane.appendChild(
    buildPromptTextareaField(
      'prompt-cat-lifestyle-textarea',
      'Lifestyle Prompt (Required)',
      cat.lifestyle,
      'Describe the lifestyle scene for {category_context}...',
      true,
      'Use {category_context} to insert the item resolved Google Product Category.',
      (nextVal) => {
        cat.lifestyle = nextVal;
      },
    ),
  );

  pane.appendChild(
    buildPromptTextareaField(
      'prompt-cat-add1-textarea',
      'Additional Image Prompt 1 (Required)',
      cat.additional1,
      'Primary studio angle prompt for {category_context}...',
      false,
      '',
      (nextVal) => {
        cat.additional1 = nextVal;
      },
    ),
  );

  pane.appendChild(
    buildPromptTextareaField(
      'prompt-cat-add2-textarea',
      'Additional Image Prompt 2 (Optional)',
      cat.additional2,
      'Optional second distinct studio angle...',
      false,
      '',
      (nextVal) => {
        cat.additional2 = nextVal;
      },
    ),
  );

  pane.appendChild(
    buildPromptTextareaField(
      'prompt-cat-add3-textarea',
      'Additional Image Prompt 3 (Optional)',
      cat.additional3,
      'Optional third distinct studio angle...',
      false,
      '',
      (nextVal) => {
        cat.additional3 = nextVal;
      },
    ),
  );
}

function renderPromptsModal(): void {
  renderPromptsError();
  renderPromptsNav();
  renderPromptsEditor();
  renderPromptsFooter();
}

async function openPromptsModal(focusCategoryKey = ''): Promise<void> {
  const modal = document.getElementById('prompts-modal');
  if (!modal) return;
  const pm = wizardState.promptModal;
  pm.errorMessage = '';
  pm.confirmAction = null;

  let payload: Map<string, unknown>;
  try {
    payload = await apiFetch('/api/prompts');
  } catch (err) {
    showToast(
      `Failed loading prompt templates: ${readErrorMessage(err)}`,
      'error',
    );
    return;
  }

  hydratePromptModalFromResponse(payload, focusCategoryKey || 'upscale');
  pm.open = true;
  renderPromptsModal();
  modal.classList.remove('hidden');
}

function handleAddNewPromptCategory(): void {
  const pm = wizardState.promptModal;
  if (pm.categories.length >= MAX_PROMPT_CATEGORIES) {
    pm.errorMessage = `Maximum ${MAX_PROMPT_CATEGORIES} categories allowed.`;
    renderPromptsError();
    return;
  }
  const draftId = `new_cat_${pm.nextDraftCounter++}`;
  const draft: EditablePromptCategory = {
    draftId,
    key: '',
    label: '',
    isBuiltin: false,
    isDefaultFallback: false,
    isNew: true,
    keywordsText: '',
    lifestyle: '',
    additional1: '',
    additional2: '',
    additional3: '',
  };
  pm.categories.unshift(draft);
  pm.selectedTarget = draftId;
  pm.confirmAction = null;
  pm.errorMessage = '';
  renderPromptsModal();
  getInputElement('prompt-cat-label-input')?.focus();
}

function applyRefreshedRunFromPromptResponse(
  payload: ReadonlyMap<string, unknown>,
): void {
  const runMap = readMapOrNull(payload, 'run');
  if (runMap == null) return;
  const updatedRun = parseRunMetadata(runMap);
  if (updatedRun.runId && updatedRun.runId === wizardState.activeRunId) {
    wizardState.activeRunMeta = updatedRun;
    renderGaps(updatedRun);
    syncStep1BindingUi();
  }
}

function mergePromptResetIntoDrafts(
  currentUpscale: string,
  currentCategories: readonly EditablePromptCategory[],
  serverPrompts: PromptConfig,
  target: string,
): {
  readonly upscalePrompt: string;
  readonly categories: EditablePromptCategory[];
} {
  if (target === 'upscale') {
    return {
      upscalePrompt: serverPrompts.upscalePrompt,
      categories: currentCategories.map((cat) => ({...cat})),
    };
  }
  if (target === 'all') {
    const serverBuiltins = new Map<string, EditablePromptCategory>();
    for (const cat of serverPrompts.categories) {
      if (cat.isBuiltin) {
        serverBuiltins.set(cat.key, toEditablePromptCategory(cat));
      }
    }
    const merged: EditablePromptCategory[] = [];
    for (const cat of currentCategories) {
      if (cat.isBuiltin) {
        const replacement = serverBuiltins.get(cat.key);
        merged.push(replacement ?? {...cat});
      } else {
        merged.push({...cat});
      }
    }
    return {
      upscalePrompt: serverPrompts.upscalePrompt,
      categories: merged,
    };
  }
  const serverTarget = serverPrompts.categories.find(
    (cat) => cat.key === target,
  );
  if (!serverTarget) {
    return {
      upscalePrompt: currentUpscale,
      categories: currentCategories.map((cat) => ({...cat})),
    };
  }
  return {
    upscalePrompt: currentUpscale,
    categories: currentCategories.map((cat) =>
      cat.key === target ? toEditablePromptCategory(serverTarget) : {...cat},
    ),
  };
}

async function handleSavePrompts(): Promise<void> {
  const pm = wizardState.promptModal;
  if (pm.saving) return;
  const built = buildPromptSavePayload(
    pm.upscalePrompt,
    pm.categories,
    wizardState.activeRunId,
  );
  if (built.error || built.payload == null) {
    pm.errorMessage = built.error || 'Please fix validation errors.';
    renderPromptsError();
    return;
  }

  pm.saving = true;
  pm.errorMessage = '';
  renderPromptsError();
  renderPromptsFooter();

  try {
    const payload = await apiFetch('/api/prompts', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(built.payload),
    });
    hydratePromptModalFromResponse(payload);
    applyRefreshedRunFromPromptResponse(payload);
    const skipped = readString(payload, 'run_refresh_skipped');
    closePromptsModal();
    showToast(
      skipped === 'probing'
        ? 'Global prompt templates saved. Active run will apply them when probing finishes.'
        : 'Global prompt templates saved.',
      'success',
    );
  } catch (err) {
    pm.errorMessage =
      readErrorMessage(err) || 'Failed saving prompt templates.';
    renderPromptsError();
  } finally {
    pm.saving = false;
    renderPromptsFooter();
  }
}

async function handleExecutePromptReset(target: string): Promise<void> {
  const pm = wizardState.promptModal;
  if (pm.saving) return;
  pm.saving = true;
  pm.errorMessage = '';
  renderPromptsError();
  renderPromptsFooter();
  try {
    const payload = await apiFetch('/api/prompts/reset', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({
        target,
        active_run_id: wizardState.activeRunId || null,
      }),
    });
    const promptsMap = readMapOrNull(payload, 'prompts');
    const defaultsMap = readMapOrNull(payload, 'defaults');
    if (defaultsMap != null) {
      pm.defaults = parsePromptConfig(defaultsMap);
    }
    if (promptsMap != null) {
      const serverPrompts = parsePromptConfig(promptsMap);
      const merged = mergePromptResetIntoDrafts(
        pm.upscalePrompt,
        pm.categories,
        serverPrompts,
        target,
      );
      pm.upscalePrompt = merged.upscalePrompt;
      pm.categories = merged.categories;
    }
    pm.confirmAction = null;
    pm.errorMessage = '';
    applyRefreshedRunFromPromptResponse(payload);
    renderPromptsModal();
    const skipped = readString(payload, 'run_refresh_skipped');
    const baseMsg =
      target === 'all'
        ? 'Reset built-in prompts to defaults.'
        : 'Reset prompt template to default.';
    showToast(
      skipped === 'probing'
        ? `${baseMsg} Active run will apply changes when probing finishes.`
        : baseMsg,
      'success',
    );
  } catch (err) {
    pm.errorMessage = readErrorMessage(err) || 'Failed resetting prompts.';
    renderPromptsError();
  } finally {
    pm.saving = false;
    renderPromptsFooter();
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

  document.getElementById('open-prompts-btn')?.addEventListener('click', () => {
    void openPromptsModal('upscale');
  });
  document
    .getElementById('edit-prompts-gap-btn')
    ?.addEventListener('click', () => {
      void openPromptsModal('upscale');
    });
  document
    .getElementById('prompts-close-btn')
    ?.addEventListener('click', closePromptsModal);
  document
    .getElementById('prompts-cancel-btn')
    ?.addEventListener('click', closePromptsModal);
  document
    .getElementById('prompts-new-cat-btn')
    ?.addEventListener('click', handleAddNewPromptCategory);
  document.getElementById('prompts-save-btn')?.addEventListener('click', () => {
    void handleSavePrompts();
  });
  document.getElementById('prompts-modal')?.addEventListener('click', (ev) => {
    if (ev.target instanceof HTMLElement && ev.target.id === 'prompts-modal') {
      closePromptsModal();
    }
  });
  document.addEventListener('keydown', (ev) => {
    if (ev.key === 'Escape' && wizardState.promptModal.open) {
      closePromptsModal();
    }
  });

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
  document
    .getElementById('save-run-config-btn')
    ?.addEventListener('click', () => {
      void handleSaveRunConfig();
    });
  document.getElementById('create-run-btn')?.addEventListener('click', () => {
    void handleCreateRun();
  });
  for (const configId of [
    'target-size-select',
    'fit-mode-select',
    'upscale-model-select',
    'gen-model-select',
  ]) {
    document.getElementById(configId)?.addEventListener('change', () => {
      if (wizardState.activeRunMeta != null) {
        syncStep1BindingUi();
      }
    });
  }
  for (const sheetInputId of ['sheet-url-input', 'sheet-tab-input']) {
    document.getElementById(sheetInputId)?.addEventListener('input', () => {
      if (wizardState.activeRunMeta != null) {
        syncStep1BindingUi();
      }
    });
  }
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
      void handleRefreshStatus(false);
    });
  document
    .getElementById('auto-refresh-toggle')
    ?.addEventListener('change', (ev) => {
      if (!(ev.target instanceof HTMLInputElement)) return;
      if (ev.target.checked) {
        wizardState.autoRefreshUserDisabled = false;
        if (wizardState.activeRunId) {
          void handleRefreshStatus(true);
        }
      } else {
        wizardState.autoRefreshUserDisabled = true;
        clearAutoRefreshTimer();
        updateAutoRefreshStatus(
          'paused',
          `Auto-refresh paused · ${formatClockTime(new Date())}`,
        );
      }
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
  batchStageToMeta,
  buildBatchConsoleUrlsFromStep,
  buildCanonicalSheetUrl,
  buildPromptSavePayload,
  buildUpdatedUrlSearch,
  buildWorkerConsoleLinks,
  clearAllTimers,
  clearBatchStageTimer,
  computeBatchStepperStates,
  extractSheetIdFromInput,
  formatBytes,
  formatClockTime,
  formatDuration,
  formatGapRunSubtitle,
  formatRunSelectOptionLabel,
  formatShortTimestamp,
  hasModifiedInputSource,
  hasUnsavedConfigChanges,
  mergeExportSummaryWithPersistedJobs,
  mergePromptResetIntoDrafts,
  parseBatchWorkers,
  parseExportSummary,
  parseGapAuditSummary,
  parsePilotGenerate,
  parsePilotUpscale,
  parsePositiveInt,
  parseProgressResponse,
  parsePromptCategory,
  parsePromptConfig,
  parseRunDetail,
  parseRunList,
  parseRunMetadata,
  parseSchemaColumns,
  parseServerConfig,
  parseSourceMeta,
  parseTimestampMs,
  parseUrlRunAndStep,
  parseValidationSummary,
  parseWorkerStatus,
  phaseToLabel,
  readErrorMessage,
  resolveRunInputBinding,
  sanitizeConsoleUrl,
  sanitizeGoogleSheetUrl,
  sanitizeInputArtifactPath,
  scheduleBatchStagePoll,
  splitKeywordInput,
  toEditablePromptCategory,
  toFieldMap,
  wizardState,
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
