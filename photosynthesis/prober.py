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
"""SSRF-safe HTTP image dimension probing and RGB image downloading."""

from collections.abc import Callable
from collections.abc import Iterator
import concurrent.futures as cf
import contextlib
import dataclasses
import io
import ipaddress
import logging
import socket
import struct
from typing import Any
from urllib.parse import urljoin
from urllib.parse import urlparse

from photosynthesis.schema import is_safe_public_url
from PIL import Image
from PIL import ImageFile
from PIL import ImageOps
import requests
from urllib3.util.retry import Retry

logger = logging.getLogger(__name__)

MAX_IMAGE_DOWNLOAD_BYTES = 25 * 1024 * 1024  # 25 MB per image DoS cap.
MAX_HEADER_PROBE_BYTES = 512 * 1024  # 512 KB cap when streaming image header.
MAX_IMAGE_PIXELS = 25_000_000  # 25 MP cap against decompression bombs.
MAX_REDIRECT_HOPS = 5

_JPEG_MAX_SEGMENT_PAYLOAD = 65533  # 0xFFFF minus 2-byte big-endian length.
_JPEG_XMP_HEADER_LEN = 29  # len(b"http://ns.adobe.com/xap/1.0/\x00")
_JPEG_APP13_MARKER = b"\xff\xed"
_PHOTOSHOP_APP13_PREFIX = b"Photoshop 3.0\x00"
_PNG_IPTC_PROFILE_KEYS = ("Raw profile type iptc", "Raw profile type 8bim")
_PNG_EXIF_PROFILE_KEYS = ("Raw profile type APP1", "Raw profile type exif")
_PNG_XMP_PROFILE_KEYS = ("Raw profile type xmp",)
_MAX_PNG_RAW_PROFILE_BYTES = 4 * 1024 * 1024
_EXIF_ORIENTATION_TAG = 0x0112
_EXIF_PARSE_ERRORS = (
    OSError,
    ValueError,
    TypeError,
    KeyError,
    IndexError,
    struct.error,
    SyntaxError,
)


@dataclasses.dataclass(frozen=True)
class PreservedImageMetadata:
  r"""Metadata segments preserved across Pillow resize and JPEG re-encoding.

  Attributes:
    xmp: Raw XMP XML bytes (carries IPTC Photo Metadata such as
      `Iptc4xmpExt:DigitalSourceType` and `photoshop:Credit`).
    app13_segments: Pre-framed JPEG APP13 (`0xFFED`) Photoshop/IPTC-IIM marker
      segment bytes suitable for Pillow's `extra=` parameter.
    exif: Sanitized EXIF payload starting with `Exif\x00\x00`.
    icc_profile: Raw ICC color profile bytes.
  """

  xmp: bytes | None = None
  app13_segments: bytes | None = None
  exif: bytes | None = None
  icc_profile: bytes | None = None


def _decode_png_raw_profile(raw_value: Any) -> bytes | None:
  """Decodes ImageMagick/Twix hex-encoded PNG `Raw profile type *` chunks."""
  if isinstance(raw_value, bytes):
    text = raw_value.decode("latin-1", errors="ignore")
  elif isinstance(raw_value, str):
    text = raw_value
  else:
    return None

  lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
  if len(lines) < 3:
    return None
  try:
    expected_len = int(lines[1])
  except ValueError:
    return None
  if expected_len <= 0 or expected_len > _MAX_PNG_RAW_PROFILE_BYTES:
    return None

  try:
    decoded = bytes.fromhex("".join(lines[2:]))
  except ValueError:
    return None
  if len(decoded) != expected_len:
    return None
  return decoded


def _build_app13_marker(payload: bytes) -> bytes | None:
  """Frames a JPEG APP13 segment payload with marker and 16-bit length."""
  if not payload or len(payload) > _JPEG_MAX_SEGMENT_PAYLOAD:
    return None
  return _JPEG_APP13_MARKER + struct.pack(">H", len(payload) + 2) + payload


def _wrap_iptc_as_app13(raw_iptc: bytes) -> bytes | None:
  """Wraps raw Photoshop 8BIM or IPTC-IIM bytes into a JPEG APP13 marker."""
  if not raw_iptc:
    return None
  if raw_iptc.startswith(_PHOTOSHOP_APP13_PREFIX):
    payload = raw_iptc
  elif raw_iptc.startswith(b"8BIM"):
    payload = _PHOTOSHOP_APP13_PREFIX + raw_iptc
  elif raw_iptc.startswith(b"\x1c"):
    # Wrap raw IPTC-IIM dataset bytes inside Photoshop 8BIM 0x0404 (IPTC-NAA).
    pad = b"\x00" if len(raw_iptc) % 2 else b""
    bim = (
        b"8BIM\x04\x04\x00\x00"
        + struct.pack(">I", len(raw_iptc))
        + raw_iptc
        + pad
    )
    payload = _PHOTOSHOP_APP13_PREFIX + bim
  else:
    return None
  return _build_app13_marker(payload)


def _sanitize_exif_for_upright_jpeg(raw_exif: bytes) -> bytes | None:
  """Ensures EXIF has valid header, fits in APP1, and won't double-rotate."""
  if not raw_exif:
    return None
  if raw_exif.startswith((b"II*\x00", b"MM\x00*")):
    raw_exif = b"Exif\x00\x00" + raw_exif
  if not raw_exif.startswith(b"Exif\x00\x00"):
    return None

  try:
    exif_obj = Image.Exif()
    exif_obj.load(raw_exif)
    orientation = exif_obj.get(_EXIF_ORIENTATION_TAG)
    if orientation not in (None, 1):
      exif_obj[_EXIF_ORIENTATION_TAG] = 1
      raw_exif = exif_obj.tobytes()
  except _EXIF_PARSE_ERRORS:
    logger.debug("Dropping unparseable EXIF block to avoid stale orientation.")
    return None

  if len(raw_exif) > _JPEG_MAX_SEGMENT_PAYLOAD:
    logger.warning(
        "Skipping oversized EXIF segment (%d bytes > %d).",
        len(raw_exif),
        _JPEG_MAX_SEGMENT_PAYLOAD,
    )
    return None
  return raw_exif


def extract_image_metadata(im: Image.Image) -> PreservedImageMetadata:
  """Extracts XMP, IPTC-IIM (APP13), EXIF, and ICC metadata before transforms.

  Must be called on the freshly opened Pillow image before `.convert("RGB")` or
  `fit_to_target()`, which drop JPEG `applist` and PNG/JPEG `info` segments.
  C2PA chunks (`caBX`/`APP11`) are intentionally excluded because pixel edits
  invalidate cryptographic C2PA hashes.

  Args:
    im: Open Pillow `Image.Image` (PNG, JPEG, or WebP).

  Returns:
    Immutable `PreservedImageMetadata` ready for `encode_jpeg_with_metadata()`.
  """
  # Force Pillow to finish scanning post-IDAT PNG chunks (e.g. trailing iTXt/
  # zTXt XMP/IPTC metadata) before reading `im.info`.
  im.load()
  info = im.info or {}

  # 1. XMP (carries Iptc4xmpExt:DigitalSourceType + photoshop:Credit).
  xmp_raw = info.get("xmp") or info.get("XML:com.adobe.xmp")
  xmp_bytes: bytes | None = None
  if isinstance(xmp_raw, (bytes, bytearray)):
    xmp_bytes = bytes(xmp_raw)
  elif isinstance(xmp_raw, str) and xmp_raw:
    xmp_bytes = xmp_raw.encode("utf-8")
  else:
    for key in _PNG_XMP_PROFILE_KEYS:
      if key in info:
        xmp_bytes = _decode_png_raw_profile(info[key])
        if xmp_bytes:
          break

  max_xmp_len = _JPEG_MAX_SEGMENT_PAYLOAD - _JPEG_XMP_HEADER_LEN
  if xmp_bytes and len(xmp_bytes) > max_xmp_len:
    logger.warning(
        "Skipping oversized XMP segment (%d bytes > %d).",
        len(xmp_bytes),
        max_xmp_len,
    )
    xmp_bytes = None

  # 2. Legacy IPTC-IIM / Photoshop APP13 (JPEG applist or PNG raw profile).
  app13_parts: list[bytes] = []
  for seg_name, seg_payload in getattr(im, "applist", ()) or ():
    if seg_name == "APP13" and isinstance(seg_payload, (bytes, bytearray)):
      framed = _build_app13_marker(bytes(seg_payload))
      if framed:
        app13_parts.append(framed)
  if not app13_parts:
    for key in _PNG_IPTC_PROFILE_KEYS:
      if key in info:
        raw_iptc = _decode_png_raw_profile(info[key])
        if raw_iptc:
          framed = _wrap_iptc_as_app13(raw_iptc)
          if framed:
            app13_parts.append(framed)
            break
  app13_segments = b"".join(app13_parts) if app13_parts else None

  # 3. EXIF (JPEG/PNG eXIf or PNG Raw profile type APP1/exif).
  exif_raw = info.get("exif")
  exif_bytes: bytes | None = None
  if isinstance(exif_raw, (bytes, bytearray)):
    exif_bytes = _sanitize_exif_for_upright_jpeg(bytes(exif_raw))
  else:
    for key in _PNG_EXIF_PROFILE_KEYS:
      if key in info:
        decoded_exif = _decode_png_raw_profile(info[key])
        if decoded_exif:
          exif_bytes = _sanitize_exif_for_upright_jpeg(decoded_exif)
          if exif_bytes:
            break

  # 4. ICC color profile (only retain RGB profiles since output is RGB JPEG).
  icc_raw = info.get("icc_profile")
  icc_bytes = bytes(icc_raw) if isinstance(icc_raw, (bytes, bytearray)) else b""
  icc_profile = (
      icc_bytes
      if len(icc_bytes) >= 20 and icc_bytes[16:20] == b"RGB "
      else None
  )

  return PreservedImageMetadata(
      xmp=xmp_bytes or None,
      app13_segments=app13_segments,
      exif=exif_bytes,
      icc_profile=icc_profile,
  )


def encode_jpeg_with_metadata(
    im: Image.Image,
    *,
    quality: int = 92,
    metadata: PreservedImageMetadata | None = None,
) -> bytes:
  """Encodes an image as JPEG while preserving extracted IPTC/XMP/EXIF/ICC.

  Args:
    im: Pillow image to convert to RGB and encode as JPEG.
    quality: JPEG compression quality (`1`–`95`).
    metadata: Optional extracted metadata segments to embed in the JPEG output.
      Passing `None` encodes the JPEG without attaching any XMP, IPTC APP13,
      EXIF, or ICC metadata segments.

  Returns:
    Encoded JPEG image bytes.
  """
  save_kwargs: dict[str, Any] = {"format": "JPEG", "quality": quality}
  if metadata is not None:
    if metadata.xmp:
      save_kwargs["xmp"] = metadata.xmp
    if metadata.app13_segments:
      save_kwargs["extra"] = metadata.app13_segments
    if metadata.exif:
      save_kwargs["exif"] = metadata.exif
    if metadata.icc_profile:
      save_kwargs["icc_profile"] = metadata.icc_profile

  buf = io.BytesIO()
  im.convert("RGB").save(buf, **save_kwargs)
  return buf.getvalue()


def resize_image_bytes_to_jpeg(
    raw_bytes: bytes,
    target_w: int,
    target_h: int,
    fit_mode: str = "pad",
    quality: int = 92,
) -> tuple[bytes, tuple[int, int]]:
  """Resizes raw image bytes to target dimensions as JPEG, keeping IPTC/XMP.

  When `raw_bytes` is already an upright RGB JPEG matching `(target_w,
  target_h)`, returns the original bytes unchanged (avoiding recompression and
  preserving all original provenance markers verbatim).

  Args:
    raw_bytes: Encoded PNG, JPEG, or WebP bytes (e.g. from Gemini output).
    target_w: Target output width in pixels.
    target_h: Target output height in pixels.
    fit_mode: Aspect fitting mode (`pad` or `crop`).
    quality: JPEG quality when re-encoding.

  Returns:
    Tuple of `(jpeg_bytes, (width, height))`.
  """
  with Image.open(io.BytesIO(raw_bytes)) as opened_im:
    opened_im.load()
    # Pillow's getexif()/exif_transpose() only inspects `exif` and
    # `Raw profile type exif`, ignoring Twix's `Raw profile type APP1`.
    # Mirror valid APP1 EXIF into `info["exif"]` so orientation transpose runs.
    if (
        "exif" not in opened_im.info
        and "Raw profile type exif" not in opened_im.info
        and "Raw profile type APP1" in opened_im.info
    ):
      raw_app1_exif = _decode_png_raw_profile(
          opened_im.info["Raw profile type APP1"]
      )
      if raw_app1_exif:
        if raw_app1_exif.startswith((b"II*\x00", b"MM\x00*")):
          raw_app1_exif = b"Exif\x00\x00" + raw_app1_exif
        if raw_app1_exif.startswith(b"Exif\x00\x00"):
          opened_im.info["exif"] = raw_app1_exif

    orientation: int | None = None
    try:
      orientation = opened_im.getexif().get(_EXIF_ORIENTATION_TAG)
    except _EXIF_PARSE_ERRORS:
      orientation = None

    if (
        opened_im.format == "JPEG"
        and opened_im.mode == "RGB"
        and opened_im.size == (target_w, target_h)
        and orientation in (None, 1)
    ):
      return raw_bytes, (target_w, target_h)

    metadata = extract_image_metadata(opened_im)
    try:
      oriented = ImageOps.exif_transpose(opened_im)
    except _EXIF_PARSE_ERRORS:
      logger.debug("Skipping EXIF transpose for malformed EXIF sub-IFD.")
      oriented = opened_im
    # ImageOps.exif_transpose strips stale XMP tiff:Orientation on `oriented`.
    oriented_xmp = oriented.info.get("xmp")
    if (
        isinstance(oriented_xmp, (bytes, bytearray))
        and oriented_xmp
        and len(oriented_xmp)
        <= _JPEG_MAX_SEGMENT_PAYLOAD - _JPEG_XMP_HEADER_LEN
    ):
      metadata = dataclasses.replace(metadata, xmp=bytes(oriented_xmp))
    if oriented.mode in ("RGBA", "LA", "P"):
      rgba = oriented.convert("RGBA")
      raw_rgb = Image.new("RGB", rgba.size, (255, 255, 255))
      raw_rgb.paste(rgba, mask=rgba.split()[-1])
    else:
      raw_rgb = oriented.convert("RGB")

  fin_im = fit_to_target(raw_rgb, target_w, target_h, fit_mode)
  jpeg_bytes = encode_jpeg_with_metadata(
      fin_im, quality=quality, metadata=metadata
  )
  return jpeg_bytes, fin_im.size


def verify_dns_public_ip(url: str) -> None:
  """Verifies URL syntax and resolves DNS to reject non-global IPs.

  Raises:
    ValueError: If the URL fails static checks or resolves to a non-global IP.
  """
  ok, reason = is_safe_public_url(url)
  if not ok:
    raise ValueError(f"Unsafe URL blocked: {reason}")
  parsed = urlparse(url)
  host = parsed.hostname or ""
  port = parsed.port or (443 if parsed.scheme == "https" else 80)
  try:
    addrinfos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
  except socket.gaierror as exc:
    raise ValueError(f"Could not resolve host '{host}': {exc}") from exc

  if not addrinfos:
    raise ValueError(f"No DNS records returned for host '{host}'.")

  for _, _, _, _, sockaddr in addrinfos:
    ip_str = sockaddr[0]
    ip_obj = ipaddress.ip_address(ip_str)
    mapped = getattr(ip_obj, "ipv4_mapped", None)
    target = mapped if mapped is not None else ip_obj
    if (not target.is_global) or target.is_multicast:
      raise ValueError(
          f"DNS resolution for '{host}' returned blocked non-public IP"
          f" '{ip_str}'."
      )


def make_http_session(pool_size: int = 48) -> requests.Session:
  """Creates a pooled HTTP session with retries and custom User-Agent."""
  sess = requests.Session()
  sess.headers["User-Agent"] = "Photosynthesis-GMC-Image-Optimiser/1.0"
  adapter = requests.adapters.HTTPAdapter(
      pool_connections=pool_size,
      pool_maxsize=pool_size,
      max_retries=Retry(total=2, backoff_factor=0.1),
  )
  sess.mount("https://", adapter)
  sess.mount("http://", adapter)
  return sess


@contextlib.contextmanager
def _safe_get_stream(
    sess: requests.Session,
    url: str,
    timeout: int,
    check_dns: bool,
) -> Iterator[requests.Response]:
  """Streams GET response while validating every redirect hop before follow."""
  current_url = url
  for _ in range(MAX_REDIRECT_HOPS + 1):
    if check_dns:
      verify_dns_public_ip(current_url)
    else:
      ok, reason = is_safe_public_url(current_url)
      if not ok:
        raise ValueError(f"Unsafe URL blocked: {reason}")

    resp = sess.get(
        current_url, stream=True, timeout=timeout, allow_redirects=False
    )
    if resp.status_code in (301, 302, 303, 307, 308):
      location = resp.headers.get("Location", "")
      resp.close()
      if not location:
        raise ValueError("HTTP redirect response missing Location header.")
      current_url = urljoin(current_url, location)
      continue

    try:
      yield resp
    finally:
      resp.close()
    return

  raise ValueError(f"Too many HTTP redirects (>{MAX_REDIRECT_HOPS}).")


def probe_url_dimensions(
    url: str,
    sess: requests.Session,
    timeout: int = 10,
    check_dns: bool = True,
) -> list[int] | None:
  """Streams minimal image header bytes to return [width, height] or None."""
  ok, _ = is_safe_public_url(url)
  if not ok:
    return None
  try:
    with _safe_get_stream(
        sess, url, timeout=timeout, check_dns=check_dns
    ) as resp:
      if resp.status_code != 200:
        return None
      parser = ImageFile.Parser()
      bytes_read = 0
      for chunk in resp.iter_content(chunk_size=4096):
        if not chunk:
          break
        bytes_read += len(chunk)
        parser.feed(chunk)
        if parser.image:
          return [int(parser.image.size[0]), int(parser.image.size[1])]
        if bytes_read >= MAX_HEADER_PROBE_BYTES:
          break
  except (requests.RequestException, ValueError, OSError) as exc:
    host = urlparse(url).hostname or "<unknown>"
    logger.debug(
        "Dimension probe failed for host=%s (%s)", host, type(exc).__name__
    )
  return None


def probe_urls_concurrent(
    urls: list[str],
    existing_cache: dict[str, list[int] | None] | None = None,
    max_workers: int = 48,
    check_dns: bool = True,
    progress_cb: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, list[int] | None]:
  """Probes uncached image URLs concurrently and returns updated cache map.

  Args:
    urls: Candidate image URLs to probe for pixel dimensions.
    existing_cache: Optional pre-populated URL-to-dimensions cache; passing None
      starts from an empty cache.
    max_workers: Maximum concurrent HTTP probes.
    check_dns: Whether to validate resolved public IP addresses (SSRF guard).
    progress_cb: Optional callback receiving progress event dicts (`phase`,
      `message`, `current`, `total`); passing None disables progress events.

  Returns:
    Dictionary mapping each unique URL to `[width, height]` or None on failure.
  """
  cache = dict(existing_cache or {})
  missing = [u for u in dict.fromkeys(urls) if u and u not in cache]
  total = len(missing)
  if not missing:
    if progress_cb is not None:
      progress_cb({
          "phase": "probing",
          "message": "All source image dimensions already cached.",
          "current": len(cache),
          "total": len(cache),
          "force": True,
      })
    return cache
  if progress_cb is not None:
    progress_cb({
        "phase": "probing",
        "message": f"Probing source image dimensions (0/{total})...",
        "current": 0,
        "total": total,
        "force": True,
    })
  done = 0
  with make_http_session(pool_size=max_workers + 8) as sess:
    with cf.ThreadPoolExecutor(max_workers=max_workers) as executor:
      future_to_url = {
          executor.submit(
              probe_url_dimensions, url, sess, check_dns=check_dns
          ): url
          for url in missing
      }
      for future in cf.as_completed(future_to_url):
        url = future_to_url[future]
        cache[url] = future.result()
        done += 1
        if progress_cb is not None:
          progress_cb({
              "phase": "probing",
              "message": f"Probing source image dimensions ({done}/{total})...",
              "current": done,
              "total": total,
              "force": done == total,
          })
  return cache


def download_pil_rgb(
    url: str,
    sess: requests.Session,
    timeout: int = 25,
    max_bytes: int = MAX_IMAGE_DOWNLOAD_BYTES,
    check_dns: bool = True,
) -> Image.Image:
  """Safely downloads an image URL with byte and pixel caps and returns RGB."""
  with _safe_get_stream(
      sess, url, timeout=timeout, check_dns=check_dns
  ) as resp:
    resp.raise_for_status()
    content_len = resp.headers.get("Content-Length")
    if content_len and content_len.isdigit() and int(content_len) > max_bytes:
      raise ValueError(
          f"Image exceeds max allowed size ({int(content_len)} > {max_bytes})."
      )

    buf = io.BytesIO()
    total = 0
    for chunk in resp.iter_content(chunk_size=65536):
      if not chunk:
        continue
      total += len(chunk)
      if total > max_bytes:
        raise ValueError(
            f"Image download exceeded max allowed size ({max_bytes} bytes)."
        )
      buf.write(chunk)

  with Image.open(io.BytesIO(buf.getvalue())) as raw_im:
    width, height = raw_im.size
    if width * height > MAX_IMAGE_PIXELS:
      raise ValueError(
          f"Image dimensions {width}x{height} exceed decompression cap"
          f" ({MAX_IMAGE_PIXELS} pixels)."
      )
    im = ImageOps.exif_transpose(raw_im)
    if im.mode in ("RGBA", "LA", "P"):
      rgba = im.convert("RGBA")
      bg = Image.new("RGB", rgba.size, (255, 255, 255))
      bg.paste(rgba, mask=rgba.split()[-1])
      return bg
    return im.convert("RGB")


def fit_to_target(
    im: Image.Image,
    target_w: int,
    target_h: int,
    fit_mode: str = "pad",
) -> Image.Image:
  """Resizes an image to target dimensions using 'pad' (default) or 'crop'.

  'pad' preserves 100% of non-square products without clipping edges, sampling
  the corner pixel color (typically #FFFFFF on studio packshots) for margins.
  """
  rgb = im.convert("RGB")
  if fit_mode == "crop":
    return ImageOps.fit(
        rgb,
        (target_w, target_h),
        method=Image.Resampling.LANCZOS,
        centering=(0.5, 0.5),
    )
  corner = rgb.getpixel((min(2, rgb.width - 1), min(2, rgb.height - 1)))
  return ImageOps.pad(
      rgb,
      (target_w, target_h),
      method=Image.Resampling.LANCZOS,
      color=corner,
  )
