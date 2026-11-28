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
import io
import ipaddress
import logging
import socket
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
