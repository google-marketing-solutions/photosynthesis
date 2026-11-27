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
"""Public Google Product Taxonomy loader and 6-vertical prompt router."""

import logging
import re
from typing import Any

import requests

logger = logging.getLogger(__name__)

PUBLIC_GPC_TAXONOMY_URL = (
    "https://www.google.com/basepages/producttype/taxonomy-with-ids.en-US.txt"
)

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


def resolve_and_route_gpc(
    raw_gpc: Any, raw_product_type: Any, gpc_map: dict[str, str]
) -> tuple[str, str]:
  """Resolves raw google_product_category to (resolved_path, profile_key)."""
  text = str(raw_gpc or "").strip()
  resolved = ""
  if text:
    if text.startswith("[") and text.endswith("]"):
      nums = re.findall(r"\d+", text)
      for candidate_id in reversed(nums):
        if candidate_id in gpc_map:
          resolved = gpc_map[candidate_id]
          break
    elif text.isdigit():
      resolved = gpc_map.get(text, "")
    else:
      prefix_match = re.match(r"^(\d+)\s*-\s*(.+)$", text)
      if prefix_match:
        resolved = prefix_match.group(2).strip()
      else:
        resolved = text

  if not resolved and raw_product_type:
    resolved = str(raw_product_type).strip()

  low = resolved.lower()
  if not low:
    return "general merchandise", "general_retail"

  # 1. Books, Media, Print & Flat Paper Stationery first.
  if any(
      kw in low
      for kw in (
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
      )
  ) or low in ("media", "software"):
    return resolved, "media_books_print"

  # 2. Packaged CPG, Beauty, Food & Health.
  if any(
      kw in low
      for kw in (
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
      )
  ):
    return resolved, "packaged_cpg_beauty"

  # 3. Apparel, Footwear, Luggage & Accessories.
  if any(
      kw in low
      for kw in (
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
      )
  ):
    return resolved, "apparel_accessories"

  # 4. Indoor Air/Water Purifiers, Filters & Home Decor before 'appliances'.
  if any(
      kw in low
      for kw in (
          "air purifier",
          "humidifier",
          "dehumidifier",
          "water purifier",
          "water filter",
          "wallpaper",
          "wall murals",
      )
  ):
    return resolved, "furniture_home_garden"

  # 5. Electronics, Office Tech, Hardware & Automotive.
  if any(
      kw in low
      for kw in (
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
      )
  ):
    return resolved, "electronics_hardware"

  # 6. Furniture, Home & Garden.
  if any(
      kw in low
      for kw in (
          "furniture",
          "home & garden",
          "bedding",
          "home decor",
          "lighting",
          "kitchen & dining",
          "lawn & garden",
          "bathroom accessories",
          "rugs",
      )
  ):
    return resolved, "furniture_home_garden"

  return resolved, "general_retail"
