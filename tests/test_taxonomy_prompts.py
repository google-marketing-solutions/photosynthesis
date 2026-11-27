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

from photosynthesis.models import CatalogItem
from photosynthesis.prompts import build_additional_prompt
from photosynthesis.prompts import build_lifestyle_prompt
from photosynthesis.prompts import CATEGORY_PROMPT_PROFILES
from photosynthesis.prompts import UPSCALE_PROMPT
from photosynthesis.taxonomy import FALLBACK_L1_GPC_MAP
from photosynthesis.taxonomy import parse_taxonomy_text
from photosynthesis.taxonomy import resolve_and_route_gpc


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
