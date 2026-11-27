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


def test_index_html_csp_compliant_no_inline_scripts_or_handlers():
  html_text = (FRONTEND_DIR / "index.html").read_text(encoding="utf-8")
  # Ensure script tags only load via src= and no inline event handlers exist.
  assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", html_text, re.I)
  assert not re.search(r"\son[a-z]+\s*=", html_text, re.I)
  assert 'href="/static/styles.css"' in html_text
  assert 'type="module" src="/static/dist/app.js"' in html_text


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
