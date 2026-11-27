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
"""Google Sheets reader with friendly permission and worksheet diagnostics."""

import re
from typing import Any
from urllib.parse import urlparse

import google.auth
import gspread

SHEETS_SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets.readonly",
    "https://www.googleapis.com/auth/drive.readonly",
    "https://www.googleapis.com/auth/cloud-platform",
]

SHEET_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{15,120}$")
SHEET_URL_PATH_RE = re.compile(r"/spreadsheets/d/([a-zA-Z0-9_-]{15,120})")


class SheetsAccessError(RuntimeError):
  """Structured error raised when reading a Google Sheet fails."""

  def __init__(
      self,
      code: str,
      message: str,
      suggestion: str = "",
      available_tabs: list[str] | None = None,
      service_account_email: str = "",
  ):
    super().__init__(message)
    self.code = code
    self.message = message
    self.suggestion = suggestion
    self.available_tabs = available_tabs or []
    self.service_account_email = service_account_email

  def to_dict(self) -> dict[str, Any]:
    """Serializes the error into an API-friendly diagnostic payload."""
    return {
        "code": self.code,
        "message": self.message,
        "suggestion": self.suggestion,
        "available_tabs": list(self.available_tabs),
        "service_account_email": self.service_account_email,
    }


def extract_spreadsheet_id(sheet_url_or_id: str) -> str:
  """Extracts and validates a Google Spreadsheet ID from a URL or raw ID."""
  raw = (sheet_url_or_id or "").strip()
  if not raw:
    raise SheetsAccessError(
        code="INVALID_SHEET_ID",
        message="Google Sheet URL or ID is empty.",
        suggestion=(
            "Paste a docs.google.com/spreadsheets/d/<ID> URL or spreadsheet ID."
        ),
    )

  if raw.startswith(("http://", "https://")):
    parsed = urlparse(raw)
    if (parsed.hostname or "").lower() != "docs.google.com":
      raise SheetsAccessError(
          code="INVALID_SHEET_ID",
          message=(
              "Only https://docs.google.com/spreadsheets/d/<ID> URLs are"
              " supported."
          ),
          suggestion="Paste a valid Google Sheets URL or spreadsheet ID.",
      )
    match = SHEET_URL_PATH_RE.search(parsed.path or "")
    if not match:
      raise SheetsAccessError(
          code="INVALID_SHEET_ID",
          message="Could not find a spreadsheet ID inside the provided URL.",
          suggestion=(
              "Expected format:"
              " https://docs.google.com/spreadsheets/d/<ID>/edit"
          ),
      )
    return match.group(1)

  if not SHEET_ID_RE.fullmatch(raw):
    raise SheetsAccessError(
        code="INVALID_SHEET_ID",
        message=f"'{raw[:40]}' does not look like a valid Google Sheet ID.",
        suggestion=(
            "Copy the ID between '/d/' and '/edit' in your Google Sheet URL."
        ),
    )
  return raw


def read_google_sheet(
    sheet_url_or_id: str,
    tab_name: str = "",
    credentials: Any = None,
    service_account_email: str = "",
) -> tuple[list[dict[str, str]], dict[str, Any]]:
  """Reads rows from a Google Sheet using ADC with friendly error messages."""
  sheet_id = extract_spreadsheet_id(sheet_url_or_id)
  creds = credentials
  if creds is None:
    creds, _ = google.auth.default(scopes=SHEETS_SCOPES)
  sa_email = service_account_email or getattr(
      creds, "service_account_email", ""
  )

  try:
    gc = gspread.authorize(creds)
    spreadsheet = gc.open_by_key(sheet_id)
  except PermissionError as exc:
    raise SheetsAccessError(
        code="PERMISSION_DENIED",
        message=(
            "The Cloud Run service account does not have read access to"
            f" spreadsheet '{sheet_id}'."
        ),
        suggestion=(
            f"Share this Google Sheet (Viewer) with '{sa_email}' and retry."
            if sa_email
            else (
                "Share this Google Sheet (Viewer) with the deployed Cloud Run"
                " service account and retry."
            )
        ),
        service_account_email=sa_email,
    ) from exc
  except gspread.exceptions.SpreadsheetNotFound as exc:
    raise SheetsAccessError(
        code="NOT_FOUND",
        message=f"Google Sheet '{sheet_id}' was not found or is inaccessible.",
        suggestion=(
            "Verify the spreadsheet ID and confirm it is shared (Viewer) with"
            f" '{sa_email}'."
            if sa_email
            else "Verify the spreadsheet ID and sharing permissions."
        ),
        service_account_email=sa_email,
    ) from exc
  except gspread.exceptions.APIError as exc:
    status_code = getattr(getattr(exc, "response", None), "status_code", 0)
    if status_code == 403:
      raise SheetsAccessError(
          code="PERMISSION_DENIED",
          message=(
              "Permission denied when accessing Google Sheet"
              f" '{sheet_id}' (HTTP 403)."
          ),
          suggestion=(
              f"Share this Google Sheet (Viewer) with '{sa_email}' and confirm"
              " sheets.googleapis.com is enabled."
              if sa_email
              else (
                  "Share the Sheet (Viewer) with the service account and"
                  " confirm Google Sheets API is enabled."
              )
          ),
          service_account_email=sa_email,
      ) from exc
    raise SheetsAccessError(
        code="SHEETS_API_ERROR",
        message=f"Google Sheets API error: {str(exc)[:220]}",
        suggestion=(
            "Confirm sheets.googleapis.com and drive.googleapis.com are"
            " enabled on the GCP project."
        ),
        service_account_email=sa_email,
    ) from exc

  tabs = [ws.title for ws in spreadsheet.worksheets()]
  wanted_tab = (tab_name or "").strip()
  if wanted_tab:
    try:
      worksheet = spreadsheet.worksheet(wanted_tab)
    except gspread.exceptions.WorksheetNotFound as exc:
      raise SheetsAccessError(
          code="TAB_NOT_FOUND",
          message=f"Tab '{wanted_tab}' was not found in '{spreadsheet.title}'.",
          suggestion=(
              f"Available tabs: {', '.join(tabs)}. Select one of these tab"
              " names or leave Tab blank to use the first sheet."
          ),
          available_tabs=tabs,
          service_account_email=sa_email,
      ) from exc
  else:
    worksheet = spreadsheet.sheet1

  values = worksheet.get_all_values()
  meta = {
      "sheet_id": sheet_id,
      "spreadsheet_title": spreadsheet.title,
      "tab_name": worksheet.title,
      "available_tabs": tabs,
  }
  if len(values) < 2:
    return [], meta

  headers = [h.strip() for h in values[0]]
  rows: list[dict[str, str]] = []
  for raw_row in values[1:]:
    if not any(cell.strip() for cell in raw_row):
      continue
    padded = raw_row + [""] * max(0, len(headers) - len(raw_row))
    rows.append(dict(zip(headers, padded[: len(headers)])))
  return rows, meta
