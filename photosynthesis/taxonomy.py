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
"""Public Google Product Taxonomy loader and category prompt router."""

import logging
import re
from typing import Any

import requests

logger = logging.getLogger(__name__)

PUBLIC_GPC_TAXONOMY_URL = (
    "https://www.google.com/basepages/producttype/taxonomy-with-ids.en-US.txt"
)
_DIGITS_RE = re.compile(r"\d+")
_PREFIX_GPC_RE = re.compile(r"(\d+)\s*-\s*(.+)")

FALLBACK_L1_GPC_MAP: dict[str, str] = {
    "1": "Animals & Pet Supplies",
    "8": "Arts & Entertainment",
    "111": "Business & Industrial",
    "141": "Cameras & Optics",
    "166": "Apparel & Accessories",
    "222": "Electronics",
    "412": "Food, Beverages & Tobacco",
    "436": "Furniture",
    "469": "Health & Beauty",
    "536": "Home & Garden",
    "537": "Baby & Toddler",
    "632": "Hardware",
    "772": "Mature",
    "783": "Media",
    "888": "Vehicles & Parts",
    "922": "Office Supplies",
    "988": "Sporting Goods",
    "1239": "Toys & Games",
    "2092": "Software",
    "5181": "Luggage & Bags",
    "5605": "Religious & Ceremonial",
}

BUILTIN_CATEGORY_KEYS: tuple[str, ...] = (
    "packaged_cpg_beauty",
    "media_books_print",
    "apparel_accessories",
    "furniture_home_garden",
    "electronics_hardware",
    "general_retail",
)

BUILTIN_PRIORITY_KEYWORDS: dict[str, tuple[str, ...]] = {
    "furniture_home_garden": (
        "air purifier",
        "humidifier",
        "dehumidifier",
        "water purifier",
        "water filter",
        "wallpaper",
        "wall murals",
    ),
}

BUILTIN_CATEGORY_KEYWORDS: dict[str, tuple[str, ...]] = {
    "media_books_print": (
        "media >",
        "books",
        "e-books",
        "magazines",
        "newspapers",
        "music & sound recordings",
        "dvds & videos",
        "video games",
        "software",
        "notebooks & notepads",
        "paper products",
        "posters, prints, & visual artwork",
        "calendars",
        "greeting & note cards",
        "bookmarks",
    ),
    "packaged_cpg_beauty": (
        "health & beauty",
        "food, beverages & tobacco",
        "household supplies",
        "cosmetics",
        "skin care",
        "hair care",
        "vitamins",
        "pharmaceuticals",
        "medication",
        "personal care",
        "fragrance",
        "nutrition",
        "pet food",
        "baby food",
        "baby formula",
        "diapering",
    ),
    "apparel_accessories": (
        "apparel & accessories",
        "luggage & bags",
        "clothing",
        "shoes",
        "footwear",
        "handbags",
        "jewelry",
        "watches",
        "sunglasses",
        "eyewear",
        "baby & toddler > baby clothing",
    ),
    "furniture_home_garden": (
        "air purifier",
        "humidifier",
        "dehumidifier",
        "water purifier",
        "water filter",
        "wallpaper",
        "wall murals",
        "furniture",
        "home & garden",
        "bedding",
        "home decor",
        "lighting",
        "kitchen & dining",
        "lawn & garden",
        "bathroom accessories",
        "rugs",
    ),
    "electronics_hardware": (
        "electronics",
        "cameras & optics",
        "hardware",
        "vehicles & parts",
        "business & industrial",
        "appliances",
        "power tools",
        "computers",
        "cell phones",
        "audio",
        "television",
        "video game consoles",
    ),
    "general_retail": (),
}


def parse_taxonomy_text(raw_text: str) -> dict[str, str]:
  """Parses taxonomy-with-ids.en-US.txt lines into {id_str: full_path}."""
  gpc_map = dict(FALLBACK_L1_GPC_MAP)
  for line in raw_text.splitlines():
    stripped = line.strip()
    if not stripped or stripped.startswith("#") or " - " not in stripped:
      continue
    cid_str, full_path = stripped.split(" - ", 1)
    cid_clean = cid_str.strip()
    if cid_clean.isdigit():
      gpc_map[cid_clean] = full_path.strip()
  return gpc_map


def load_public_gpc_taxonomy(
    session: requests.Session | None = None,
    cache_reader: Any = None,
    cache_writer: Any = None,
) -> dict[str, str]:
  """Loads the public Google Product Taxonomy map with optional GCS caching."""
  if cache_reader is not None:
    cached = cache_reader()
    if isinstance(cached, dict) and len(cached) > 100:
      return cached

  sess = session or requests.Session()
  try:
    resp = sess.get(PUBLIC_GPC_TAXONOMY_URL, timeout=15)
    if resp.status_code == 200:
      gpc_map = parse_taxonomy_text(resp.text)
      if len(gpc_map) > 100 and cache_writer is not None:
        cache_writer(gpc_map)
      return gpc_map
  except requests.RequestException as exc:
    logger.warning(
        "Could not fetch live GPC taxonomy (%s); using built-in L1 fallback.",
        exc,
    )
  return dict(FALLBACK_L1_GPC_MAP)


def extract_raw_gpc_ids(raw_gpc: Any) -> set[str]:
  """Extracts exact numeric GPC IDs from raw, bracketed, or prefixed GPC text."""
  text = str(raw_gpc or "").strip()
  if not text:
    return set()
  if text.startswith("[") and text.endswith("]"):
    return set(_DIGITS_RE.findall(text))
  if text.isdigit():
    return {text}
  prefix_match = _PREFIX_GPC_RE.fullmatch(text)
  if prefix_match:
    return {prefix_match.group(1).strip()}
  return set()


def _matches_category_keywords(
    resolved_low: str,
    raw_gpc_ids: set[str],
    keywords: list[str] | tuple[str, ...],
    gpc_map: dict[str, str],
) -> bool:
  """Matches resolved GPC text or exact numeric GPC IDs against keywords."""
  for raw_kw in keywords:
    kw = str(raw_kw or "").strip()
    if not kw:
      continue
    if kw.isdigit():
      if kw in raw_gpc_ids:
        return True
      mapped = gpc_map.get(kw)
      if mapped:
        mapped_low = mapped.lower()
        if resolved_low == mapped_low or resolved_low.startswith(
            f"{mapped_low} >"
        ):
          return True
      continue
    kw_low = kw.lower()
    if kw_low in resolved_low:
      return True
    if kw_low == "media >" and resolved_low == "media":
      return True
  return False


def route_resolved_gpc(
    resolved: str,
    raw_gpc_ids: set[str],
    gpc_map: dict[str, str],
    prompt_config: dict[str, Any] | None = None,
) -> tuple[str, str]:
  """Routes an already-resolved GPC path + extracted raw GPC IDs to profile_key."""
  clean_resolved = str(resolved or "").strip()
  low = clean_resolved.lower()
  if (not low or low == "general merchandise") and not raw_gpc_ids:
    return "general merchandise", "general_retail"
  display_resolved = clean_resolved or "general merchandise"

  # Prepare custom categories (always evaluated first) and built-in keyword
  # overrides from prompt_config if supplied.
  custom_categories: list[dict[str, Any]] = []
  builtin_keywords: dict[str, list[str]] = {
      k: list(v) for k, v in BUILTIN_CATEGORY_KEYWORDS.items()
  }
  if isinstance(prompt_config, dict):
    for cat in prompt_config.get("categories") or []:
      if not isinstance(cat, dict):
        continue
      key = str(cat.get("key") or "").strip()
      if not key:
        continue
      kws = [
          str(k).strip() for k in cat.get("keywords") or [] if str(k).strip()
      ]
      if key in builtin_keywords:
        builtin_keywords[key] = kws
      elif not cat.get("is_default_fallback"):
        custom_categories.append({"key": key, "keywords": kws})

  # 0. Custom categories ALWAYS take priority over built-in categories.
  for custom_cat in custom_categories:
    if _matches_category_keywords(
        low, raw_gpc_ids, custom_cat["keywords"], gpc_map
    ):
      return display_resolved, str(custom_cat["key"])

  # 1. Books, Media, Print & Flat Paper Stationery first.
  if _matches_category_keywords(
      low, raw_gpc_ids, builtin_keywords["media_books_print"], gpc_map
  ):
    return display_resolved, "media_books_print"

  # 2. Packaged CPG, Beauty, Food & Health.
  if _matches_category_keywords(
      low, raw_gpc_ids, builtin_keywords["packaged_cpg_beauty"], gpc_map
  ):
    return display_resolved, "packaged_cpg_beauty"

  # 3. Apparel, Footwear, Luggage & Accessories.
  if _matches_category_keywords(
      low, raw_gpc_ids, builtin_keywords["apparel_accessories"], gpc_map
  ):
    return display_resolved, "apparel_accessories"

  # 4. Indoor Air/Water Purifiers, Filters & Home Decor before 'appliances'.
  furn_all = builtin_keywords["furniture_home_garden"]
  furn_priority_set = {
      kw.lower() for kw in BUILTIN_PRIORITY_KEYWORDS["furniture_home_garden"]
  }
  furn_priority = [kw for kw in furn_all if kw.lower() in furn_priority_set]
  if furn_priority and _matches_category_keywords(
      low, raw_gpc_ids, furn_priority, gpc_map
  ):
    return display_resolved, "furniture_home_garden"

  # 5. Electronics, Office Tech, Hardware & Automotive.
  if _matches_category_keywords(
      low, raw_gpc_ids, builtin_keywords["electronics_hardware"], gpc_map
  ):
    return display_resolved, "electronics_hardware"

  # 6. Furniture, Home & Garden.
  if _matches_category_keywords(low, raw_gpc_ids, furn_all, gpc_map):
    return display_resolved, "furniture_home_garden"

  return display_resolved, "general_retail"


def resolve_and_route_gpc(
    raw_gpc: Any,
    raw_product_type: Any,
    gpc_map: dict[str, str],
    prompt_config: dict[str, Any] | None = None,
) -> tuple[str, str]:
  """Resolves raw google_product_category to (resolved_path, profile_key)."""
  text = str(raw_gpc or "").strip()
  raw_gpc_ids = extract_raw_gpc_ids(text)
  resolved = ""
  if text:
    if text.startswith("[") and text.endswith("]"):
      nums = _DIGITS_RE.findall(text)
      for candidate_id in reversed(nums):
        if candidate_id in gpc_map:
          resolved = gpc_map[candidate_id]
          break
    elif text.isdigit():
      resolved = gpc_map.get(text, "")
    else:
      prefix_match = _PREFIX_GPC_RE.fullmatch(text)
      if prefix_match:
        resolved = prefix_match.group(2).strip()
      else:
        resolved = text

  if not resolved and raw_product_type:
    resolved = str(raw_product_type).strip()

  return route_resolved_gpc(
      resolved, raw_gpc_ids, gpc_map, prompt_config=prompt_config
  )
