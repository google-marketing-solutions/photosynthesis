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
"""Unit tests for GPC taxonomy routing and anti-hallucination prompts."""

from photosynthesis.gcs_store import GcsRunStore
from photosynthesis.models import CatalogItem
from photosynthesis.prompts import build_additional_prompt
from photosynthesis.prompts import build_lifestyle_prompt
from photosynthesis.prompts import CATEGORY_PROMPT_PROFILES
from photosynthesis.prompts import get_default_prompt_config
from photosynthesis.prompts import get_upscale_prompt
from photosynthesis.prompts import load_prompt_config
from photosynthesis.prompts import PROMPT_PROFILES_REL_PATH
from photosynthesis.prompts import reroute_catalog_items
from photosynthesis.prompts import reset_prompt_config
from photosynthesis.prompts import save_prompt_config
from photosynthesis.prompts import UPSCALE_PROMPT
from photosynthesis.prompts import validate_and_normalize_prompt_config
from photosynthesis.taxonomy import FALLBACK_L1_GPC_MAP
from photosynthesis.taxonomy import parse_taxonomy_text
from photosynthesis.taxonomy import resolve_and_route_gpc
import pytest
from tests.test_vertex_runner import FakeBucket


def test_parse_taxonomy_text_and_routing():
  sample = (
      "# Google_Product_Taxonomy_Version: 2021-09-21\n"
      "4299 - Furniture > Chairs > Stools\n"
      "2334 - Home & Garden > Decor > Wallpaper\n"
      "178 - Apparel & Accessories > Clothing Accessories > Sunglasses\n"
      "784 - Media > Books\n"
      "3018 - Vehicles & Parts > Vehicles > All-Terrain Vehicles\n"
  )
  gpc_map = parse_taxonomy_text(sample)
  assert (
      resolve_and_route_gpc("4299", "", gpc_map)[1] == "furniture_home_garden"
  )
  assert (
      resolve_and_route_gpc("2334", "", gpc_map)[1] == "furniture_home_garden"
  )
  assert resolve_and_route_gpc("178", "", gpc_map)[1] == "apparel_accessories"
  assert resolve_and_route_gpc("784", "", gpc_map)[1] == "media_books_print"
  assert resolve_and_route_gpc("3018", "", gpc_map)[1] == "electronics_hardware"
  assert (
      resolve_and_route_gpc("469", "", FALLBACK_L1_GPC_MAP)[1]
      == "packaged_cpg_beauty"
  )
  assert (
      resolve_and_route_gpc("[166, 178]", "", gpc_map)[1]
      == "apparel_accessories"
  )
  assert resolve_and_route_gpc("", "", gpc_map) == (
      "general merchandise",
      "general_retail",
  )


def test_prompts_eliminate_softbox_and_differentiate_angles():
  assert "softbox" not in UPSCALE_PROMPT.lower()
  for profile_key, prof in CATEGORY_PROMPT_PROFILES.items():
    lifestyle = str(prof["lifestyle"]).lower()
    assert "softbox" not in lifestyle, f"softbox found in {profile_key}"
    additional_list = list(prof["additional"])
    assert len(additional_list) == 3
    for tmpl in additional_list:
      assert "softbox" not in str(tmpl).lower()
    # Additional slot 0 (eye-level/flat-lay) and slot 1 (elevated 30-deg) must differ.
    assert additional_list[0] != additional_list[1]

  item = CatalogItem(
      id="11052464",
      title="White Stool",
      image_link="https://cdn.example.com/stool.jpg",
      gpc_resolved="Furniture > Chairs > Stools",
      prompt_profile="furniture_home_garden",
  )
  p_life = build_lifestyle_prompt(item)
  p_add0 = build_additional_prompt(item, 0)
  p_add1 = build_additional_prompt(item, 1)
  assert "Furniture > Chairs > Stools" in p_life
  assert p_add0 != p_add1
  assert "30-degree" in p_add1


def test_custom_category_precedence_numeric_gpc_ids_and_safe_formatting():
  """Verifies custom category precedence, numeric GPC IDs, and brace safety."""
  sample = (
      "4299 - Furniture > Chairs > Stools\n"
      "178 - Apparel & Accessories > Clothing Accessories > Sunglasses\n"
      "2334 - Home & Garden > Decor > Wallpaper\n"
      "4555 - Home & Garden > Household Appliances > Air Purifiers\n"
  )
  gpc_map = parse_taxonomy_text(sample)

  # Default precedence keeps air purifiers & wallpaper in furniture_home_garden.
  assert (
      resolve_and_route_gpc("4555", "", gpc_map)[1] == "furniture_home_garden"
  )
  assert (
      resolve_and_route_gpc("2334", "", gpc_map)[1] == "furniture_home_garden"
  )

  # Custom category overrides built-in apparel_accessories via ID or keyword.
  cfg = get_default_prompt_config()
  cfg["categories"].insert(
      0,
      {
          "key": "",
          "label": "Luxury Eyewear",
          "keywords": ["178", "luxury eyewear"],
          "lifestyle": (
              "Place {brand} product ({category_context}) on marble {surface}."
          ),
          "additional": ["Studio {angle_1} for {category_context}"],
      },
  )
  normalized = validate_and_normalize_prompt_config(cfg)
  custom_key = normalized["categories"][0]["key"]
  assert custom_key == "luxury_eyewear"
  assert not normalized["categories"][0]["is_builtin"]

  # Exact numeric ID matches raw, bracketed, and prefixed GPC IDs.
  assert resolve_and_route_gpc("178", "", gpc_map, normalized)[1] == custom_key
  assert (
      resolve_and_route_gpc("[166, 178]", "", gpc_map, normalized)[1]
      == custom_key
  )
  assert (
      resolve_and_route_gpc(
          "178 - Apparel & Accessories > Sunglasses", "", gpc_map, normalized
      )[1]
      == custom_key
  )
  # Non-matching GPC ID does not match custom category even if substring of ID.
  cfg_short = get_default_prompt_config()
  cfg_short["categories"].insert(
      0,
      {
          "key": "short_id",
          "label": "Short ID",
          "keywords": ["17"],
          "lifestyle": "Custom lifestyle",
          "additional": ["Custom studio"],
      },
  )
  norm_short = validate_and_normalize_prompt_config(cfg_short)
  assert (
      resolve_and_route_gpc("178", "", gpc_map, norm_short)[1]
      == "apparel_accessories"
  )

  # Safe prompt rendering preserves literal braces without KeyError/ValueError.
  item = CatalogItem(
      id="SKU-EYE",
      title="Aviator Sunglasses",
      image_link="https://cdn.example.com/eye.jpg",
      gpc_raw="178",
      gpc_resolved="Apparel & Accessories > Clothing Accessories > Sunglasses",
      prompt_profile=custom_key,
  )
  life_prompt = build_lifestyle_prompt(item, normalized)
  add_prompt = build_additional_prompt(item, 2, normalized)
  assert "{brand}" in life_prompt
  assert "{surface}" in life_prompt
  assert (
      '"Apparel & Accessories > Clothing Accessories > Sunglasses"'
      in life_prompt
  )
  assert "{angle_1}" in add_prompt


def test_prompt_config_validation_persistence_and_reset():
  """Verifies prompt config validation, root GCS persistence, and resets."""
  bucket = FakeBucket("test-bucket")
  run_store = GcsRunStore(bucket=bucket, prefix="photosynthesis/runs/run-1")
  root_store = run_store.root_store()
  assert root_store.prefix == "photosynthesis"

  # Built-ins cannot be deleted.
  bad_cfg = get_default_prompt_config()
  bad_cfg["categories"] = [
      c for c in bad_cfg["categories"] if c["key"] != "general_retail"
  ]
  with pytest.raises(ValueError, match="cannot be deleted"):
    validate_and_normalize_prompt_config(bad_cfg)

  # Custom category requires non-empty keywords.
  bad_custom = get_default_prompt_config()
  bad_custom["categories"].insert(
      0,
      {
          "key": "no_kw",
          "label": "Missing Keywords",
          "keywords": [],
          "lifestyle": "Lifestyle",
          "additional": ["Angle 1"],
      },
  )
  with pytest.raises(ValueError, match="at least one GPC match keyword"):
    validate_and_normalize_prompt_config(bad_custom)

  # Save via run_store writes to root config/prompt_profiles.json.
  cfg = get_default_prompt_config()
  cfg["upscale_prompt"] = "Custom global upscale prompt"
  cfg["categories"].insert(
      0,
      {
          "key": "pet_treats",
          "label": "Pet Treats",
          "keywords": ["pet supplies", "1"],
          "lifestyle": "Place pet treat on clean wooden floor.",
          "additional": ["Studio shot 1"],
      },
  )
  saved = save_prompt_config(run_store, cfg)
  assert root_store.exists(PROMPT_PROFILES_REL_PATH)
  assert not run_store.exists(PROMPT_PROFILES_REL_PATH)
  loaded = load_prompt_config(run_store)
  assert get_upscale_prompt(loaded) == "Custom global upscale prompt"
  assert any(c["key"] == "pet_treats" for c in loaded["categories"])

  # Reset upscale only preserves custom category.
  after_up_reset = reset_prompt_config(run_store, target="upscale")
  assert get_upscale_prompt(after_up_reset) == UPSCALE_PROMPT
  assert any(c["key"] == "pet_treats" for c in after_up_reset["categories"])

  # Reset all built-ins preserves custom categories while restoring defaults.
  after_all_reset = reset_prompt_config(run_store, target="all")
  assert get_upscale_prompt(after_all_reset) == UPSCALE_PROMPT
  assert any(c["key"] == "pet_treats" for c in after_all_reset["categories"])
  assert len(saved["categories"]) == len(after_all_reset["categories"])


def test_custom_key_slugification_avoids_collision_with_later_explicit_keys():
  """Reproduces unshifted new draft whose slug matches an existing later key."""
  cfg = get_default_prompt_config()
  # Simulate existing "Wine" renamed to "Red Wine" (key stays "wine") followed
  # by a newly unshifted blank-key draft named "Wine" at index 0.
  cfg["categories"].insert(
      0,
      {
          "key": "wine",
          "label": "Red Wine",
          "keywords": ["red wine"],
          "lifestyle": "Red wine lifestyle {category_context}",
          "additional": ["Red wine studio 1"],
      },
  )
  cfg["categories"].insert(
      0,
      {
          "key": "",
          "label": "Wine",
          "keywords": ["white wine"],
          "lifestyle": "White wine lifestyle {category_context}",
          "additional": ["White wine studio 1"],
      },
  )
  # Also ensure reserved label "Upscale" auto-slugifies without colliding.
  cfg["categories"].insert(
      0,
      {
          "key": "",
          "label": "Upscale",
          "keywords": ["luxury"],
          "lifestyle": "Luxury lifestyle {category_context}",
          "additional": ["Luxury studio 1"],
      },
  )
  normalized = validate_and_normalize_prompt_config(cfg)
  keys_by_label = {c["label"]: c["key"] for c in normalized["categories"]}
  assert keys_by_label["Red Wine"] == "wine"
  assert keys_by_label["Wine"] == "wine_2"
  assert keys_by_label["Upscale"] == "upscale_2"

  # Explicit reserved keys are rejected.
  bad_reserved = get_default_prompt_config()
  bad_reserved["categories"].insert(
      0,
      {
          "key": "upscale",
          "label": "Reserved Test",
          "keywords": ["luxury"],
          "lifestyle": "Lifestyle",
          "additional": ["Angle 1"],
      },
  )
  with pytest.raises(ValueError, match="reserved"):
    validate_and_normalize_prompt_config(bad_reserved)


def test_reroute_catalog_items_preserves_resolved_path_under_fallback_map():
  """Verifies rerouting with degraded fallback map never downgrades gpc_resolved."""
  wine_path = (
      "Food, Beverages & Tobacco > Beverages > Alcoholic Beverages > Wine"
  )
  purifier_path = (
      "Home & Garden > Household Appliances > Climate Control Appliances"
      " > Air Purifiers"
  )
  items = [
      CatalogItem(
          id="SKU-WINE",
          title="Merlot",
          image_link="https://cdn.example.com/wine.jpg",
          gpc_raw="499676",
          gpc_resolved=wine_path,
          prompt_profile="packaged_cpg_beauty",
      ),
      CatalogItem(
          id="SKU-AIR",
          title="HEPA Purifier",
          image_link="https://cdn.example.com/air.jpg",
          gpc_raw="604",
          gpc_resolved=purifier_path,
          prompt_profile="furniture_home_garden",
      ),
      CatalogItem(
          id="SKU-BRACKET",
          title="Sparkling Wine",
          image_link="https://cdn.example.com/sparkling.jpg",
          gpc_raw="[166, 499676]",
          gpc_resolved=wine_path,
          prompt_profile="packaged_cpg_beauty",
      ),
  ]

  # Reroute using ONLY the 21-entry fallback map (simulating expired cache).
  reroute_catalog_items(items, FALLBACK_L1_GPC_MAP, get_default_prompt_config())
  assert items[0].gpc_resolved == wine_path
  assert items[0].prompt_profile == "packaged_cpg_beauty"
  assert items[1].gpc_resolved == purifier_path
  assert items[1].prompt_profile == "furniture_home_garden"
  assert items[2].gpc_resolved == wine_path
  assert items[2].prompt_profile == "packaged_cpg_beauty"

  # Custom numeric keyword "499676" still matches under the fallback map!
  custom_cfg = get_default_prompt_config()
  custom_cfg["categories"].insert(
      0,
      {
          "key": "wine_custom",
          "label": "Wine Custom",
          "keywords": ["499676"],
          "lifestyle": "Wine scene {category_context}",
          "additional": ["Wine studio {category_context}"],
      },
  )
  normalized = validate_and_normalize_prompt_config(custom_cfg)
  reroute_catalog_items(items, FALLBACK_L1_GPC_MAP, normalized)
  assert items[0].prompt_profile == "wine_custom"
  assert items[0].gpc_resolved == wine_path
  assert items[1].prompt_profile == "furniture_home_garden"
  assert items[2].prompt_profile == "wine_custom"
  assert items[2].gpc_resolved == wine_path
