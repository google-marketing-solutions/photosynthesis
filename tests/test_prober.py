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
"""Unit tests for SSRF-safe prober, image download cap, and pad/crop sizing."""

import io
from unittest import mock

from photosynthesis import prober
from photosynthesis.prober import download_pil_rgb
from photosynthesis.prober import fit_to_target
from photosynthesis.prober import probe_url_dimensions
from photosynthesis.prober import probe_urls_concurrent
from photosynthesis.prober import verify_dns_public_ip
from PIL import Image
import pytest


def _make_jpeg_bytes(w: int, h: int, color=(255, 255, 255)) -> bytes:
  im = Image.new("RGB", (w, h), color=color)
  buf = io.BytesIO()
  im.save(buf, format="JPEG")
  return buf.getvalue()


def test_verify_dns_public_ip_blocks_private_resolution():
  with mock.patch(
      "socket.getaddrinfo",
      return_value=[(2, 1, 6, "", ("169.254.169.254", 443))],
  ):
    with pytest.raises(ValueError, match="blocked non-public IP"):
      verify_dns_public_ip("https://evil-rebind.example.com/img.jpg")

  with mock.patch(
      "socket.getaddrinfo",
      return_value=[(2, 1, 6, "", ("93.184.216.34", 443))],
  ):
    verify_dns_public_ip("https://cdn.example.com/img.jpg")


def test_probe_url_dimensions_reads_header():
  jpg = _make_jpeg_bytes(753, 502)
  mock_resp = mock.MagicMock()
  mock_resp.status_code = 200
  mock_resp.url = "https://cdn.example.com/item.jpg"
  mock_resp.iter_content.return_value = [jpg]
  mock_resp.__enter__.return_value = mock_resp

  sess = mock.MagicMock()
  sess.get.return_value = mock_resp
  dims = probe_url_dimensions(
      "https://cdn.example.com/item.jpg", sess, check_dns=False
  )
  assert dims == [753, 502]


def test_download_pil_rgb_enforces_size_limit():
  mock_resp = mock.MagicMock()
  mock_resp.url = "https://cdn.example.com/huge.jpg"
  mock_resp.headers = {"Content-Length": "99999999"}
  mock_resp.__enter__.return_value = mock_resp

  sess = mock.MagicMock()
  sess.get.return_value = mock_resp
  with pytest.raises(ValueError, match="exceeds max allowed size"):
    download_pil_rgb(
        "https://cdn.example.com/huge.jpg",
        sess,
        max_bytes=1024,
        check_dns=False,
    )


def test_fit_to_target_defaults_to_pad_preserving_edges():
  # Create a tall 200x400 image with a red center stripe and white border.
  im = Image.new("RGB", (200, 400), color=(255, 255, 255))
  for y in range(20, 380):
    for x in range(80, 120):
      im.putpixel((x, y), (220, 0, 0))

  padded = fit_to_target(im, 1500, 1500)  # default fit_mode='pad'
  assert padded.size == (1500, 1500)
  # Left/right padded edges should stay pure white (sampled from corner).
  assert padded.getpixel((5, 750)) == (255, 255, 255)
  # Top/bottom red stripe inside vertical extent must remain unclipped.
  assert padded.getpixel((750, 100))[0] > 180

  cropped = fit_to_target(im, 1500, 1500, fit_mode="crop")
  assert cropped.size == (1500, 1500)


def test_redirect_to_metadata_blocked_before_following():
  redirect_resp = mock.MagicMock()
  redirect_resp.status_code = 302
  redirect_resp.headers = {
      "Location": "http://169.254.169.254/latest/meta-data/"
  }

  sess = mock.MagicMock()
  sess.get.return_value = redirect_resp
  with pytest.raises(ValueError, match="Unsafe URL blocked"):
    download_pil_rgb("https://cdn.example.com/start.jpg", sess, check_dns=False)
  # Only the initial request was made; metadata hop was blocked before GET.
  assert sess.get.call_count == 1


def test_probe_urls_concurrent_emits_progress_events():
  """Verifies concurrent probing emits start, completion, and cached events."""
  events: list[dict[str, object]] = []
  urls = [
      "https://cdn.example.com/1.jpg",
      "https://cdn.example.com/2.jpg",
      "https://cdn.example.com/3.jpg",
  ]
  with mock.patch.object(
      prober,
      "probe_url_dimensions",
      autospec=True,
      return_value=[800, 600],
  ):
    result = probe_urls_concurrent(
        urls,
        existing_cache={},
        max_workers=2,
        check_dns=False,
        progress_cb=events.append,
    )

  assert len(result) == 3
  assert events[0]["phase"] == "probing"
  assert events[0]["current"] == 0
  assert events[0]["total"] == 3
  assert events[0]["force"]
  assert events[-1]["current"] == 3
  assert events[-1]["total"] == 3
  assert events[-1]["force"]
  assert "Probing source image dimensions (3/3)" in str(events[-1]["message"])

  # Cached URLs immediately report cached completion.
  cached_events: list[dict[str, object]] = []
  probe_urls_concurrent(
      urls,
      existing_cache=result,
      check_dns=False,
      progress_cb=cached_events.append,
  )
  assert len(cached_events) == 1
  assert "already cached" in str(cached_events[0]["message"]).lower()
