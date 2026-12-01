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
"""Category-routed anti-hallucination prompts for GMC product imagery.

Prompt improvements over the initial prototype (validated on 100-SKU retail
catalog QA):
  1. Removed explicit photography gear words (e.g. 'softbox') that caused the
     model to render visible studio light fixtures at the top of the frame.
  2. Differentiated additional_1 (clean eye-level studio sweep) vs.
     additional_2 (distinct elevated 30-degree three-quarter gallery angle on
     warm stone/neutral surface) vs. additional_3 (crisp close-up material and
     craftsmanship perspective still keeping logos intact) to prevent duplicate
     camera angles.
"""

from collections.abc import Mapping
import logging
import re
from typing import Any
from typing import Protocol
from typing import TypedDict

from photosynthesis.models import CatalogItem
from photosynthesis.taxonomy import BUILTIN_CATEGORY_KEYS
from photosynthesis.taxonomy import BUILTIN_CATEGORY_KEYWORDS
from photosynthesis.taxonomy import extract_raw_gpc_ids
from photosynthesis.taxonomy import resolve_and_route_gpc
from photosynthesis.taxonomy import route_resolved_gpc

logger = logging.getLogger(__name__)


class PromptCategoryProfile(TypedDict):
  """Schema for a single built-in or custom GPC prompt category."""

  key: str
  label: str
  is_builtin: bool
  is_default_fallback: bool
  keywords: list[str]
  lifestyle: str
  additional: list[str]


class PromptConfig(TypedDict):
  """Schema for the global prompt configuration stored in root GCS."""

  upscale_prompt: str
  categories: list[PromptCategoryProfile]


class PromptStore(Protocol):
  """Minimal GCS store interface required for global prompt persistence."""

  def read_json(self, rel_path: str, default: Any = None) -> Any:
    """Reads a JSON object or returns default when absent."""

  def write_json(self, rel_path: str, payload: Any) -> str:
    """Serializes and writes a JSON object."""

  def root_store(self) -> "PromptStore":
    """Returns the bucket root store shared across runs."""


PROMPT_PROFILES_REL_PATH = "config/prompt_profiles.json"
MAX_PROMPT_CHARS = 4000
MAX_CATEGORY_LABEL_CHARS = 80
MAX_CATEGORIES = 30
MAX_KEYWORDS_PER_CATEGORY = 100
MAX_KEYWORD_CHARS = 120
MAX_ADDITIONAL_PROMPTS = 3
CATEGORY_KEY_RE = re.compile(r"^[a-z0-9_]{2,64}$")
RESERVED_CATEGORY_KEYS = frozenset({"upscale", "all"})
_CONTROL_CHARS_INLINE_RE = re.compile(r"[\x00-\x1f\x7f]")
_CONTROL_CHARS_MULTILINE_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

UPSCALE_PROMPT = (
    "Upscale this product photo to a crisp high-resolution version. This is a"
    " strict, faithful super-resolution task, not a creative edit: keep the"
    " exact same product, geometry, framing, camera angle, and proportions."
    " Lock every component color and material finish exactly as shown (never"
    " darken white plastic caps, trim, or piping to black/grey, or vice"
    " versa). Preserve all readable words, brand wordmarks, numbers, units,"
    " country-of-origin markings, and logos character-for-character—never"
    " rewrite, translate, or substitute claims or letters; if tiny fine print"
    " or foreign characters are too blurry to read in the source image, keep"
    " them softly blurred rather than inventing letters. Keep solid #FFFFFF"
    " white backgrounds pure uniform #FFFFFF white without adding floor lines,"
    " gradients, or shadows, and never crop off edges of the subject."
)

_PACKAGING_STATE_LOCK = (
    "Strictly preserve the exact packaging state shown in the reference photo:"
    " if the product is shown bare/unboxed, keep it bare/unboxed and NEVER"
    " invent or add any cardboard box, retail carton, blister card, case, or"
    " plastic bag around it; conversely, if the reference photo shows a closed"
    " box, carton, or wrapper, keep that exact outer package sealed and NEVER"
    " unbox, open, or generate internal contents. Never substitute or invent"
    " brand names, logos, QR codes, or numeric specifications."
)

_CLEAN_FRAME_GUARD = (
    "Use invisible, even diffused studio illumination with a completely empty"
    " upper background—show zero ceiling fixtures, lamps, stands, frames,"
    " doors, windows, or borders."
)

CATEGORY_PROMPT_PROFILES: dict[str, dict[str, object]] = {
    "packaged_cpg_beauty": {
        "label": "Packaged Goods, Beauty, Food & Health",
        "lifestyle": (
            "Place the exact subject from the reference image (category:"
            " {category_context}) upright in the foreground of a clean,"
            " realistic surface appropriate for {category_context} (such as a"
            " stone countertop, vanity, or kitchen surface) with a natural"
            " contact shadow and a softly blurred, unbranded"
            " shallow-depth-of-field background. "
            + _PACKAGING_STATE_LOCK
            + " Show 100% of the uncropped item in its exact visible front"
            " orientation with locked height-to-width proportions, realistic"
            " physical scale relative to distant background elements, and every"
            " visible word, weight/volume number, and logo unaltered. Include"
            " no people, hands, extra product copies, text overlays,"
            " watermarks, or borders."
        ),
        "additional": [
            (
                "Generate a clean, high-resolution eye-level straight-on studio"
                " photograph showing 100% of the complete, uncropped subject"
                " from the reference image (category: {category_context})"
                " centered on a minimalist matte off-white seamless surface"
                " with soft directional side illumination and a subtle contact"
                " shadow. "
                + _PACKAGING_STATE_LOCK
                + " "
                + _CLEAN_FRAME_GUARD
                + " Lock exact proportions, colors, and printed label copy."
            ),
            (
                "Generate a distinct elevated 30-degree high-angle studio"
                " gallery photograph showing 100% of the complete, uncropped"
                " subject from the reference image (category:"
                " {category_context}) positioned slightly off-center on a"
                " smooth warm-sandstone studio plinth against a plain warm-grey"
                " seamless backdrop with gentle directional daylight shadows. "
                + _PACKAGING_STATE_LOCK
                + " "
                + _CLEAN_FRAME_GUARD
                + " Clearly vary camera height and composition from a flat"
                " front packshot while keeping all visible text/logos verbatim."
            ),
            (
                "Generate a clean low-angle editorial studio photograph showing"
                " 100% of the complete, uncropped subject from the reference"
                " image (category: {category_context}) resting on a cool-slate"
                " matte seamless surface with crisp edge highlights and subtle"
                " surface reflection. "
                + _PACKAGING_STATE_LOCK
                + " "
                + _CLEAN_FRAME_GUARD
            ),
        ],
    },
    "media_books_print": {
        "label": "Books, Media, Print & Stationery",
        "lifestyle": (
            "Place the exact book, publication, notepad, media item, or printed"
            " product from the reference image (category: {category_context})"
            " resting flat or at a natural supported reading angle on a clean"
            " wooden desk, coffee table, or study surface with soft natural"
            " daylight, realistic contact shadow, and a softly blurred,"
            " unbranded background—NEVER balance a thin book or pad vertically"
            " at 90 degrees on its bottom edge without support. "
            + _PACKAGING_STATE_LOCK
            + " Strictly preserve the exact flat/glued or bound geometry,"
            " rectangular aspect ratio, cover artwork, and every printed word"
            " verbatim. No people, hands, text overlays, or borders."
        ),
        "additional": [
            (
                "Generate a clean overhead flat-lay studio photograph showing"
                " 100% of the complete, uncropped item from the reference image"
                " (category: {category_context}) lying flat on a plain matte"
                " off-white seamless studio surface with soft directional"
                " daylight and a crisp contact shadow. "
                + _PACKAGING_STATE_LOCK
                + " "
                + _CLEAN_FRAME_GUARD
            ),
            (
                "Generate a distinct 30-degree angled tabletop studio"
                " photograph showing 100% of the complete, uncropped item from"
                " the reference image (category: {category_context}) resting"
                " naturally on a warm light-oak tabletop against a featureless"
                " neutral backdrop with shallow depth of field. "
                + _PACKAGING_STATE_LOCK
                + " "
                + _CLEAN_FRAME_GUARD
            ),
            (
                "Generate a clean studio catalog photograph showing 100% of the"
                " complete, uncropped item from the reference image (category:"
                " {category_context}) resting on a minimalist cool-grey gallery"
                " surface with balanced daylight illumination. "
                + _PACKAGING_STATE_LOCK
                + " "
                + _CLEAN_FRAME_GUARD
            ),
        ],
    },
    "apparel_accessories": {
        "label": "Apparel, Footwear, Bags & Accessories",
        "lifestyle": (
            "Present the exact item from the reference image (category:"
            " {category_context}) in a clean, natural retail lifestyle setting"
            " appropriate for {category_context}—using a clean styled surface,"
            " bench, or boutique display without identifiable faces or hands. "
            + _PACKAGING_STATE_LOCK
            + " Enforce true real-world full-product physical scale: NEVER"
            " place oversized mugs, vases, or towels nearby that make the item"
            " look miniature, and NEVER invent unshown brand cases, tags, or"
            " extra pouches. Keep 100% of the subject uncropped with locked"
            " proportions, fabric weave, stitching, hardware, colors, and"
            " logos/wordmarks verbatim. No text overlays or borders."
        ),
        "additional": [
            (
                "Generate a clean eye-level studio catalog photograph showing"
                " 100% of the complete, uncropped subject from the reference"
                " image (category: {category_context}) resting naturally on a"
                " plain matte light-grey seamless studio surface with soft"
                " editorial side illumination and a realistic contact shadow. "
                + _PACKAGING_STATE_LOCK
                + " "
                + _CLEAN_FRAME_GUARD
                + " Preserve exact colors, trim/piping, and brand lettering."
            ),
            (
                "Generate a distinct elevated 30-degree overhead-angled studio"
                " gallery photograph showing 100% of the complete, uncropped"
                " subject from the reference image (category:"
                " {category_context}) resting naturally on a warm travertine"
                " stone surface against a plain warm-beige backdrop with crisp"
                " fabric and hardware texture detail. "
                + _PACKAGING_STATE_LOCK
                + " "
                + _CLEAN_FRAME_GUARD
                + " Clearly vary viewing elevation and surface tone from an"
                " eye-level shot while keeping brand emblems character-exact."
            ),
            (
                "Generate a clean studio presentation showing 100% of the"
                " complete, uncropped subject from the reference image"
                " (category: {category_context}) resting on a seamless"
                " cool-neutral studio sweep with crisp directional edge"
                " illumination. "
                + _PACKAGING_STATE_LOCK
                + " "
                + _CLEAN_FRAME_GUARD
            ),
        ],
    },
    "furniture_home_garden": {
        "label": "Furniture, Home, Indoor Filters & Decor",
        "lifestyle": (
            "Place the exact product from the reference image (category:"
            " {category_context}) into a realistic, naturally lit residential"
            " interior room or patio setting appropriate for {category_context}"
            " at true full-size residential scale (standard 2.4-meter ceiling"
            " height; never oversized doors or miniature proportions). Do not"
            " attach extra matching furniture pieces that look bundled with"
            " the product. CRITICAL: if the product is wallpaper or a wall"
            " mural, display it flat across a room wall; if the reference photo"
            " is already a room scene, compose a fresh distinct room around the"
            " exact same primary product. "
            + _PACKAGING_STATE_LOCK
            + " Lock exact leg count, frame geometry, upholstery color, and"
            " bedding/surface colors without recoloring elements. No people,"
            " hands, text overlays, or borders."
        ),
        "additional": [
            (
                "Generate a clean eye-level studio catalog photograph isolating"
                " 100% of the complete, uncropped primary product from the"
                " reference image (category: {category_context}) resting on the"
                " floor of a featureless seamless matte off-white studio"
                " cyclorama sweep with soft side daylight and a realistic floor"
                " contact shadow. Remove all surrounding room walls,"
                " nightstands, lamps, curtains, rugs, and badges. "
                + _PACKAGING_STATE_LOCK
                + " "
                + _CLEAN_FRAME_GUARD
                + " Preserve exact leg count, colors, and frame geometry."
            ),
            (
                "Generate a distinct elevated 30-degree wide gallery studio"
                " photograph isolating 100% of the complete, uncropped primary"
                " product from the reference image (category:"
                " {category_context}) positioned on a wide, flat warm-grey"
                " seamless studio floor sweep with ample margin all around. "
                + _PACKAGING_STATE_LOCK
                + " "
                + _CLEAN_FRAME_GUARD
                + " Clearly vary camera elevation and floor tone from the"
                " eye-level shot while keeping exact leg count and materials."
            ),
            (
                "Generate a clean three-quarter low-angle studio photograph"
                " isolating 100% of the complete, uncropped primary product"
                " from the reference image (category: {category_context}) on a"
                " plain seamless warm-stone floor sweep. "
                + _PACKAGING_STATE_LOCK
                + " "
                + _CLEAN_FRAME_GUARD
            ),
        ],
    },
    "electronics_hardware": {
        "label": "Electronics, Office Tech, Hardware & Auto",
        "lifestyle": (
            "Place the exact subject from the reference image (category:"
            " {category_context}) into a clean, realistic environment strictly"
            " matched to {category_context}: use a clean modern office desk or"
            " studio table for cameras, calculators, printers, computers, and"
            " consumer electronics; use a clean home interior/exterior context"
            " for appliances; and use a clean driveway/garage floor only for"
            " ground-rated automotive/vehicle hardware. "
            + _PACKAGING_STATE_LOCK
            + " Rest slim devices flat or supported naturally, treat"
            " multi-view composites as a single product, and lock 100% of"
            " visible proportions, markings, and numbers without inventing"
            " extra ports or cords. No people, hands, text overlays, or"
            " borders."
        ),
        "additional": [
            (
                "Generate a clean eye-level studio product photograph showing"
                " 100% of the complete, uncropped subject from the reference"
                " image (category: {category_context}) resting stably on a"
                " plain matte light-grey seamless studio sweep with crisp rim"
                " illumination and a natural contact shadow. "
                + _PACKAGING_STATE_LOCK
                + " "
                + _CLEAN_FRAME_GUARD
            ),
            (
                "Generate a distinct elevated 30-degree tabletop gallery studio"
                " photograph showing 100% of the complete, uncropped subject"
                " from the reference image (category: {category_context})"
                " resting naturally on a smooth warm-slate matte surface"
                " against a plain neutral backdrop with clear top-edge depth. "
                + _PACKAGING_STATE_LOCK
                + " "
                + _CLEAN_FRAME_GUARD
            ),
            (
                "Generate a clean studio photograph showing 100% of the"
                " complete, uncropped subject from the reference image"
                " (category: {category_context}) on a seamless off-white studio"
                " surface with subtle contact shadow. "
                + _PACKAGING_STATE_LOCK
                + " "
                + _CLEAN_FRAME_GUARD
            ),
        ],
    },
    "general_retail": {
        "label": "General Retail, Sports, Baby, Pet & Toys",
        "lifestyle": (
            "Place the exact subject from the reference image (category:"
            " {category_context}) into a realistic, well-lit real-world"
            " environment appropriate for {category_context} at accurate"
            " physical scale (small items like jewelry or 2cm bullion bars must"
            " appear realistically small resting flat; large floor items like"
            " bikes or quad bikes must appear full-size in a realistic outdoor"
            " or residential garage setting). "
            + _PACKAGING_STATE_LOCK
            + " Enforce realistic gravity and physical support: flat items rest"
            " flat (never balanced impossibly upright on a rounded edge), and"
            " floor gear rests stably on the ground. Lock exact proportions,"
            " colors, and printed decals. No people, hands, faces, text"
            " overlays, or borders."
        ),
        "additional": [
            (
                "Generate a clean eye-level studio product photograph showing"
                " 100% of the complete, uncropped subject from the reference"
                " image (category: {category_context}) resting stably on a"
                " plain matte light-neutral seamless studio sweep with soft"
                " directional side illumination and a natural contact shadow. "
                + _PACKAGING_STATE_LOCK
                + " "
                + _CLEAN_FRAME_GUARD
            ),
            (
                "Generate a distinct elevated 30-degree gallery perspective"
                " studio photograph showing 100% of the complete, uncropped"
                " subject from the reference image (category:"
                " {category_context}) resting stably on a wide, flat warm-stone"
                " matte studio surface against a plain warm-grey backdrop with"
                " generous margin. "
                + _PACKAGING_STATE_LOCK
                + " "
                + _CLEAN_FRAME_GUARD
                + " Clearly vary viewing elevation and backdrop tone from the"
                " eye-level shot."
            ),
            (
                "Generate a clean low-angle studio photograph showing 100% of"
                " the complete, uncropped subject from the reference image"
                " (category: {category_context}) resting stably on a seamless"
                " cool-neutral studio sweep. "
                + _PACKAGING_STATE_LOCK
                + " "
                + _CLEAN_FRAME_GUARD
            ),
        ],
    },
}


def get_default_category_entry(profile_key: str) -> PromptCategoryProfile:
  """Returns a deep copy of a single built-in default category entry."""
  if profile_key not in CATEGORY_PROMPT_PROFILES:
    raise ValueError(f"Unknown built-in category key: '{profile_key}'.")
  prof = CATEGORY_PROMPT_PROFILES[profile_key]
  return {
      "key": profile_key,
      "label": str(prof["label"]),
      "is_builtin": True,
      "is_default_fallback": profile_key == "general_retail",
      "keywords": list(BUILTIN_CATEGORY_KEYWORDS.get(profile_key, ())),
      "lifestyle": str(prof["lifestyle"]),
      "additional": [str(t) for t in list(prof["additional"])],
  }


def get_default_prompt_config() -> PromptConfig:
  """Returns a fresh copy of the default global prompt configuration."""
  return {
      "upscale_prompt": UPSCALE_PROMPT,
      "categories": [
          get_default_category_entry(k) for k in BUILTIN_CATEGORY_KEYS
      ],
  }


def slugify_category_key(label: str, existing_keys: set[str]) -> str:
  """Auto-generates a unique ^[a-z0-9_]{2,64}$ key from a category label."""
  slug = re.sub(r"[^a-z0-9]+", "_", (label or "").strip().lower()).strip("_")
  slug = re.sub(r"_+", "_", slug)
  if len(slug) < 2:
    slug = f"cat_{slug}" if slug else "custom_cat"
  base = slug[:58]
  candidate = base
  suffix = 2
  while (
      candidate in existing_keys
      or candidate in BUILTIN_CATEGORY_KEYS
      or candidate in RESERVED_CATEGORY_KEYS
  ):
    candidate = f"{base}_{suffix}"[:64]
    suffix += 1
  return candidate


def _validate_multiline_prompt(value: Any, field_label: str) -> str:
  """Validates a non-empty prompt template (1..4000 chars, no bad controls)."""
  if not isinstance(value, str):
    raise ValueError(f"{field_label} must be a string.")
  cleaned = value.strip()
  if not cleaned:
    raise ValueError(f"{field_label} cannot be empty.")
  if len(cleaned) > MAX_PROMPT_CHARS:
    raise ValueError(
        f"{field_label} exceeds maximum length of {MAX_PROMPT_CHARS}"
        " characters."
    )
  if _CONTROL_CHARS_MULTILINE_RE.search(cleaned):
    raise ValueError(f"{field_label} contains disallowed control characters.")
  return cleaned


def _validate_keywords(raw_keywords: Any, label: str) -> list[str]:
  """Validates and deduplicates category GPC match keywords/IDs."""
  if raw_keywords is None:
    return []
  if not isinstance(raw_keywords, (list, tuple)):
    raise ValueError(f"Keywords for '{label}' must be a list of strings.")
  seen_low: set[str] = set()
  cleaned_list: list[str] = []
  for item in raw_keywords:
    if not isinstance(item, str):
      raise ValueError(f"Keywords for '{label}' must be strings.")
    kw = item.strip()
    if not kw:
      continue
    if len(kw) > MAX_KEYWORD_CHARS:
      raise ValueError(
          f"Keyword '{kw[:30]}...' in '{label}' exceeds {MAX_KEYWORD_CHARS}"
          " characters."
      )
    if _CONTROL_CHARS_INLINE_RE.search(kw):
      raise ValueError(
          f"Keyword in '{label}' contains disallowed control characters."
      )
    low = kw.lower()
    if low not in seen_low:
      seen_low.add(low)
      cleaned_list.append(kw)
  if len(cleaned_list) > MAX_KEYWORDS_PER_CATEGORY:
    raise ValueError(
        f"Category '{label}' has too many keywords (max"
        f" {MAX_KEYWORDS_PER_CATEGORY})."
    )
  return cleaned_list


def validate_and_normalize_prompt_config(
    raw_config: Any,
    *,
    require_all_builtins: bool = True,
) -> PromptConfig:
  """Validates and normalizes a global prompt configuration payload."""
  if not isinstance(raw_config, dict):
    raise ValueError("Prompt configuration must be a JSON object.")

  upscale_prompt = _validate_multiline_prompt(
      raw_config.get("upscale_prompt", UPSCALE_PROMPT), "Main upscale prompt"
  )

  raw_categories = raw_config.get("categories")
  if not isinstance(raw_categories, list) or not raw_categories:
    raise ValueError("Prompt configuration must include at least one category.")
  if len(raw_categories) > MAX_CATEGORIES:
    raise ValueError(
        f"Too many prompt categories (maximum allowed is {MAX_CATEGORIES})."
    )

  reserved_keys: set[str] = set(BUILTIN_CATEGORY_KEYS) | set(
      RESERVED_CATEGORY_KEYS
  )
  for raw_cat in raw_categories:
    if isinstance(raw_cat, dict):
      explicit_key = str(raw_cat.get("key") or "").strip().lower()
      if explicit_key:
        reserved_keys.add(explicit_key)

  seen_keys: set[str] = set()
  custom_entries: list[PromptCategoryProfile] = []
  builtin_by_key: dict[str, PromptCategoryProfile] = {}

  for idx, raw_cat in enumerate(raw_categories):
    if not isinstance(raw_cat, dict):
      raise ValueError(f"Category at index {idx} must be an object.")
    raw_label = raw_cat.get("label")
    if not isinstance(raw_label, str):
      raise ValueError(f"Category at index {idx} is missing a valid label.")
    label = raw_label.strip()
    if not label or len(label) > MAX_CATEGORY_LABEL_CHARS:
      raise ValueError(
          f"Category label must be 1-{MAX_CATEGORY_LABEL_CHARS} characters."
      )
    if _CONTROL_CHARS_INLINE_RE.search(label):
      raise ValueError(
          f"Category label '{label}' contains disallowed control characters."
      )

    raw_key = str(raw_cat.get("key") or "").strip().lower()
    if raw_key:
      if not CATEGORY_KEY_RE.fullmatch(raw_key):
        raise ValueError(
            f"Invalid category key '{raw_key}'. Expected 2-64 chars matching"
            " [a-z0-9_]."
        )
      if raw_key in RESERVED_CATEGORY_KEYS:
        raise ValueError(f"Category key '{raw_key}' is reserved.")
      key = raw_key
    else:
      key = slugify_category_key(label, reserved_keys | seen_keys)

    if key in seen_keys:
      raise ValueError(f"Duplicate category key '{key}'.")
    seen_keys.add(key)
    reserved_keys.add(key)

    is_builtin = key in BUILTIN_CATEGORY_KEYS
    is_default_fallback = key == "general_retail"

    keywords = (
        []
        if is_default_fallback
        else _validate_keywords(raw_cat.get("keywords"), label)
    )
    if not is_builtin and not keywords:
      raise ValueError(
          f"Custom category '{label}' requires at least one GPC match keyword"
          " or numeric GPC ID."
      )

    lifestyle = _validate_multiline_prompt(
        raw_cat.get("lifestyle"), f"Lifestyle prompt for '{label}'"
    )

    raw_additional = raw_cat.get("additional")
    if not isinstance(raw_additional, list):
      raise ValueError(
          f"Additional prompts for '{label}' must be a list of 1-"
          f"{MAX_ADDITIONAL_PROMPTS} strings."
      )
    additional: list[str] = []
    for add_idx, add_tmpl in enumerate(raw_additional):
      if not isinstance(add_tmpl, str):
        raise ValueError(
            f"Additional prompt {add_idx + 1} for '{label}' must be a string."
        )
      trimmed = add_tmpl.strip()
      if not trimmed:
        continue
      additional.append(
          _validate_multiline_prompt(
              trimmed, f"Additional prompt {add_idx + 1} for '{label}'"
          )
      )
    if not (1 <= len(additional) <= MAX_ADDITIONAL_PROMPTS):
      raise ValueError(
          f"Category '{label}' must define between 1 and"
          f" {MAX_ADDITIONAL_PROMPTS} non-empty additional image prompts."
      )

    normalized = {
        "key": key,
        "label": label,
        "is_builtin": is_builtin,
        "is_default_fallback": is_default_fallback,
        "keywords": keywords,
        "lifestyle": lifestyle,
        "additional": additional,
    }
    if is_builtin:
      builtin_by_key[key] = normalized
    else:
      custom_entries.append(normalized)

  missing_builtins = [
      k for k in BUILTIN_CATEGORY_KEYS if k not in builtin_by_key
  ]
  if missing_builtins:
    if require_all_builtins:
      raise ValueError(
          "Built-in categories cannot be deleted (missing:"
          f" {', '.join(missing_builtins)})."
      )
    for k in missing_builtins:
      builtin_by_key[k] = get_default_category_entry(k)

  ordered_categories = custom_entries + [
      builtin_by_key[k] for k in BUILTIN_CATEGORY_KEYS
  ]
  if len(ordered_categories) > MAX_CATEGORIES:
    raise ValueError(
        f"Too many prompt categories (maximum allowed is {MAX_CATEGORIES})."
    )

  return {
      "upscale_prompt": upscale_prompt,
      "categories": ordered_categories,
  }


def _resolve_root_store(store: PromptStore | None) -> PromptStore | None:
  if store is None:
    return None
  if hasattr(store, "root_store"):
    return store.root_store()
  return store


def load_prompt_config(store: PromptStore | None) -> PromptConfig:
  """Loads the global prompt config from root GCS, falling back to defaults."""
  root = _resolve_root_store(store)
  if root is None:
    return get_default_prompt_config()
  try:
    raw = root.read_json(PROMPT_PROFILES_REL_PATH, default=None)
  except Exception as exc:
    logger.warning(
        "Failed reading %s (%s); using built-in defaults.",
        PROMPT_PROFILES_REL_PATH,
        exc,
    )
    return get_default_prompt_config()
  if not raw:
    return get_default_prompt_config()
  try:
    return validate_and_normalize_prompt_config(raw, require_all_builtins=False)
  except ValueError as exc:
    logger.warning(
        "Stored %s is invalid (%s); using built-in defaults.",
        PROMPT_PROFILES_REL_PATH,
        exc,
    )
    return get_default_prompt_config()


def save_prompt_config(
    store: PromptStore, raw_config: Mapping[str, Any]
) -> PromptConfig:
  """Validates and persists the global prompt configuration to root GCS."""
  normalized = validate_and_normalize_prompt_config(
      raw_config, require_all_builtins=True
  )
  root = _resolve_root_store(store)
  if root is None:
    raise ValueError("A GCS store is required to persist prompt configuration.")
  root.write_json(PROMPT_PROFILES_REL_PATH, normalized)
  return normalized


def reset_prompt_config(
    store: PromptStore, target: str = "all"
) -> PromptConfig:
  """Resets upscale prompt, one built-in category, or all built-ins to default."""
  clean_target = (target or "all").strip().lower()
  current = load_prompt_config(store)

  if clean_target == "upscale":
    current["upscale_prompt"] = UPSCALE_PROMPT
  elif clean_target == "all":
    custom_cats = [c for c in current["categories"] if not c.get("is_builtin")]
    defaults = get_default_prompt_config()
    current = {
        "upscale_prompt": defaults["upscale_prompt"],
        "categories": custom_cats + defaults["categories"],
    }
  elif clean_target in BUILTIN_CATEGORY_KEYS:
    default_entry = get_default_category_entry(clean_target)
    current["categories"] = [
        default_entry if c.get("key") == clean_target else c
        for c in current["categories"]
    ]
  else:
    raise ValueError(
        f"Invalid reset target '{target}'. Expected 'all', 'upscale', or a"
        f" built-in category key ({', '.join(BUILTIN_CATEGORY_KEYS)})."
    )

  return save_prompt_config(store, current)


def _lookup_category_entry(
    profile_key: str, prompt_config: dict[str, Any] | None = None
) -> dict[str, Any]:
  """Looks up a category entry by key from prompt_config or built-in defaults."""
  if isinstance(prompt_config, dict):
    fallback: dict[str, Any] | None = None
    for cat in prompt_config.get("categories") or []:
      if not isinstance(cat, dict):
        continue
      if cat.get("key") == profile_key:
        return cat
      if cat.get("key") == "general_retail":
        fallback = cat
    if fallback is not None:
      return fallback
  if profile_key in CATEGORY_PROMPT_PROFILES:
    return get_default_category_entry(profile_key)
  return get_default_category_entry("general_retail")


def get_upscale_prompt(prompt_config: dict[str, Any] | None = None) -> str:
  """Returns the active main image upscale prompt template."""
  if isinstance(prompt_config, dict):
    val = str(prompt_config.get("upscale_prompt") or "").strip()
    if val:
      return val
  return UPSCALE_PROMPT


def get_profile_label(
    profile_key: str, prompt_config: dict[str, Any] | None = None
) -> str:
  """Returns the human-readable label for a GPC prompt profile key."""
  entry = _lookup_category_entry(profile_key, prompt_config)
  return str(entry.get("label") or profile_key)


def _sanitize_category_context(raw_context: str) -> str:
  """Sanitizes and truncates untrusted feed taxonomy text before prompting."""
  cleaned = re.sub(r"[\r\n\t]+", " ", (raw_context or "general merchandise"))
  cleaned = cleaned.replace('"""', "'''").strip()
  cleaned = re.sub(r"[^A-Za-z0-9 &>/,'()_-]+", " ", cleaned).strip()
  return f'"{(cleaned or "general merchandise")[:120]}"'


def _render_prompt_template(template: str, gpc_resolved: str) -> str:
  """Safely substitutes {category_context} without str.format brace errors."""
  return template.replace(
      "{category_context}", _sanitize_category_context(gpc_resolved)
  )


def build_lifestyle_prompt(
    item: CatalogItem, prompt_config: dict[str, Any] | None = None
) -> str:
  """Builds the category-routed lifestyle generation prompt for a SKU."""
  prof = _lookup_category_entry(item.prompt_profile, prompt_config)
  template = str(prof["lifestyle"])
  return _render_prompt_template(template, item.gpc_resolved)


def build_additional_prompt(
    item: CatalogItem,
    slot_idx: int,
    prompt_config: dict[str, Any] | None = None,
) -> str:
  """Builds the slot-specific studio additional generation prompt for a SKU."""
  prof = _lookup_category_entry(item.prompt_profile, prompt_config)
  templates = list(prof["additional"])
  template = str(templates[slot_idx % len(templates)])
  return _render_prompt_template(template, item.gpc_resolved)


def reroute_catalog_items(
    items: list[CatalogItem],
    gpc_map: dict[str, str],
    prompt_config: dict[str, Any] | None = None,
) -> None:
  """Re-routes CatalogItems against active prompts without degrading gpc_resolved."""
  for item in items:
    existing_resolved = (item.gpc_resolved or "").strip()
    if existing_resolved and existing_resolved.lower() != "general merchandise":
      raw_ids = extract_raw_gpc_ids(item.gpc_raw)
      _, item.prompt_profile = route_resolved_gpc(
          existing_resolved,
          raw_ids,
          gpc_map,
          prompt_config=prompt_config,
      )
    else:
      item.gpc_resolved, item.prompt_profile = resolve_and_route_gpc(
          item.gpc_raw,
          "",
          gpc_map,
          prompt_config=prompt_config,
      )
