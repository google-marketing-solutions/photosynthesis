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
"""Static security and serving tests for the TypeScript/HTML/CSS frontend."""

from pathlib import Path
import re

from backend.main import app
from fastapi.testclient import TestClient

FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"


def test_frontend_zero_unsafe_dom_sinks_and_no_native_dialogs():
  ts_text = (FRONTEND_DIR / "app.ts").read_text(encoding="utf-8")
  forbidden_patterns = (
      r"\.innerHTML\b",
      r"\.outerHTML\b",
      r"\binsertAdjacentHTML\b",
      r"\bdocument\.write\b",
      r"\beval\s*\(",
      r"\bnew\s+Function\b",
      r"\b(?:window\.)?(?:alert|confirm|prompt)\s*\(",
  )
  for pattern in forbidden_patterns:
    assert not re.search(
        pattern, ts_text
    ), f"Forbidden sink or dialog matched in frontend/app.ts: {pattern}"

  # Enforce strict TypeScript readability hygiene (zero as/any/new Promise).
  strict_forbidden = (
      r"\bas\s+[A-Z_a-z]",
      r":\s*any\b",
      r"\bnew\s+Promise\b",
  )
  for pattern in strict_forbidden:
    assert not re.search(
        pattern, ts_text
    ), f"Forbidden TS pattern matched in frontend/app.ts: {pattern}"


def test_index_html_csp_compliant_no_inline_scripts_or_handlers():
  """Verifies index.html stays CSP-safe and exposes required progress IDs."""
  html_text = (FRONTEND_DIR / "index.html").read_text(encoding="utf-8")
  # Ensure script tags only load via src= and no inline event handlers exist.
  assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", html_text, re.I)
  assert not re.search(r"\son[a-z]+\s*=", html_text, re.I)
  assert 'href="/static/styles.css"' in html_text
  assert 'type="module" src="/static/dist/app.js"' in html_text
  # Verify progress UI, Step 1 run-binding, run name, prompt manager, and
  # auto-refresh controls exist.
  for required_id in (
      "bound-run-banner",
      "run-name-input",
      "open-prompts-btn",
      "edit-prompts-gap-btn",
      "prompts-modal",
      "csv-dropzone-title",
      "save-run-config-btn",
      "probe-progress-card",
      "pilot-progress-card",
      "export-progress-card",
      "batch-steppers-container",
      "auto-refresh-toggle",
      "auto-refresh-status",
  ):
    assert f'id="{required_id}"' in html_text

  assert "1500x1500 (Recommended)" in html_text
  assert "1500x1500 (GMC BFM)" not in html_text
  assert "Prompt Category Count" in html_text
  assert "GPC 6-Vertical Prompt Routing" not in html_text
  assert (
      html_text.count('<option value="gemini-3.1-flash-lite-image" selected>')
      == 6
  )

  ts_text = (FRONTEND_DIR / "app.ts").read_text(encoding="utf-8")
  assert "Additional Images Needed" in ts_text
  assert "Est. Full Batch (50% cost)" in ts_text
  assert "Additional Studio Needed" not in ts_text


def test_styles_respect_reduced_motion_and_pure_english_ui():
  """Verifies reduced-motion CSS fallbacks and pure English UI text."""
  css_text = (FRONTEND_DIR / "styles.css").read_text(encoding="utf-8")
  assert "prefers-reduced-motion: reduce" in css_text
  assert "@keyframes progress-shimmer" in css_text
  assert "@keyframes pulse-ring" in css_text

  # Ensure all frontend UI text is pure English (zero CJK characters).
  cjk_re = re.compile(r"[\u4e00-\u9fff]")
  for filename in ("index.html", "app.ts", "styles.css"):
    content = (FRONTEND_DIR / filename).read_text(encoding="utf-8")
    assert not cjk_re.search(content), f"Non-English CJK found in {filename}"


def test_fastapi_serves_frontend_and_static_assets_with_security_headers():
  client = TestClient(app)
  idx = client.get("/")
  assert idx.status_code == 200
  assert "Photosynthesis" in idx.text
  assert idx.headers["X-Frame-Options"] == "DENY"
  assert "script-src 'self'" in idx.headers["Content-Security-Policy"]

  css = client.get("/static/styles.css")
  assert css.status_code == 200
  assert "--primary" in css.text


def test_no_legacy_branding_in_source_and_docs():
  """Ensures Gemini Platform branding replaces legacy product names."""
  repo_root = FRONTEND_DIR.parent
  legacy_re = re.compile(
      r"(?:"
      + r"vertex\s+"
      + r"ai|"
      + r"gemini\s+enterprise\s+"
      + r"agent\s+platform|"
      + r"\bge"
      + r"ap\b)",
      re.IGNORECASE,
  )
  static_files = [
      repo_root / "frontend" / "index.html",
      repo_root / "frontend" / "app.ts",
      repo_root / "frontend" / "styles.css",
      repo_root / "frontend" / "app_test.ts",
      repo_root / "README.md",
      repo_root / "DESIGN.md",
      repo_root / "pyproject.toml",
      repo_root / "deploy.sh",
  ]
  # Google3-only metadata files are excluded by Copybara when exported to GoB.
  optional_internal_files = [p for p in (repo_root / "GTECH",) if p.is_file()]
  py_files = sorted(
      list((repo_root / "photosynthesis").glob("*.py"))
      + list((repo_root / "backend").glob("*.py"))
      + list((repo_root / "tests").glob("*.py"))
  )

  for file_path in static_files + optional_internal_files + py_files:
    text = file_path.read_text(encoding="utf-8")
    assert not legacy_re.search(
        text
    ), f"Legacy branding found in {file_path.relative_to(repo_root)}"

  for branded_path in (
      repo_root / "frontend" / "index.html",
      repo_root / "frontend" / "app.ts",
      repo_root / "README.md",
      repo_root / "DESIGN.md",
      repo_root / "pyproject.toml",
      repo_root / "deploy.sh",
  ):
    assert "Gemini Platform" in branded_path.read_text(encoding="utf-8")
