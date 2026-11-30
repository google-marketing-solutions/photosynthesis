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

import re

from photosynthesis.models import CatalogItem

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


def get_profile_label(profile_key: str) -> str:
  """Returns the human-readable label for a GPC prompt profile key."""
  prof = CATEGORY_PROMPT_PROFILES.get(
      profile_key, CATEGORY_PROMPT_PROFILES["general_retail"]
  )
  return str(prof["label"])


def _sanitize_category_context(raw_context: str) -> str:
  """Sanitizes and truncates untrusted feed taxonomy text before prompting."""
  cleaned = re.sub(r"[\r\n\t]+", " ", (raw_context or "general merchandise"))
  cleaned = cleaned.replace('"""', "'''").strip()
  cleaned = re.sub(r"[^A-Za-z0-9 &>/,'()_-]+", " ", cleaned).strip()
  return f'"{(cleaned or "general merchandise")[:120]}"'


def build_lifestyle_prompt(item: CatalogItem) -> str:
  """Builds the category-routed lifestyle generation prompt for a SKU."""
  prof = CATEGORY_PROMPT_PROFILES.get(
      item.prompt_profile, CATEGORY_PROMPT_PROFILES["general_retail"]
  )
  template = str(prof["lifestyle"])
  return template.format(
      category_context=_sanitize_category_context(item.gpc_resolved),
  )


def build_additional_prompt(item: CatalogItem, slot_idx: int) -> str:
  """Builds the slot-specific studio additional generation prompt for a SKU."""
  prof = CATEGORY_PROMPT_PROFILES.get(
      item.prompt_profile, CATEGORY_PROMPT_PROFILES["general_retail"]
  )
  templates = list(prof["additional"])
  return str(templates[slot_idx % len(templates)]).format(
      category_context=_sanitize_category_context(item.gpc_resolved),
  )
