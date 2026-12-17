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
import struct
from unittest import mock
import zlib

from photosynthesis import prober
from photosynthesis.prober import download_pil_rgb
from photosynthesis.prober import extract_image_metadata
from photosynthesis.prober import fit_to_target
from photosynthesis.prober import probe_url_dimensions
from photosynthesis.prober import probe_urls_concurrent
from photosynthesis.prober import resize_image_bytes_to_jpeg
from photosynthesis.prober import verify_dns_public_ip
from PIL import Image
from PIL import IptcImagePlugin
from PIL import PngImagePlugin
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


_SAMPLE_GEMINI_XMP = (
    b'<x:xmpmeta xmlns:x="adobe:ns:meta/">'
    b'<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
    b"<rdf:Description "
    b'xmlns:Iptc4xmpExt="http://iptc.org/std/Iptc4xmpExt/2008-02-29/" '
    b'xmlns:photoshop="http://ns.adobe.com/photoshop/1.0/" '
    b"Iptc4xmpExt:DigitalSourceType="
    b'"http://cv.iptc.org/newscodes/digitalsourcetype/trainedAlgorithmicMedia" '
    b'photoshop:Credit="Made with Google AI"/>'
    b"</rdf:RDF></x:xmpmeta>"
)


def _make_sample_iptc_iim(credit: bytes = b"Made with Google AI") -> bytes:
  """Builds a minimal IPTC-IIM dataset (2:110 Credit)."""
  return b"\x1c\x02\x6e" + struct.pack(">H", len(credit)) + credit


def _make_photoshop_8bim_iptc(iptc_iim: bytes) -> bytes:
  """Wraps raw IPTC-IIM bytes inside a Photoshop 8BIM 0x0404 resource block."""
  pad = b"\x00" if len(iptc_iim) % 2 else b""
  return (
      b"8BIM\x04\x04\x00\x00"
      + struct.pack(">I", len(iptc_iim))
      + iptc_iim
      + pad
  )


def _append_png_chunk_before_iend(
    png_bytes: bytes, chunk_type: bytes, payload: bytes
) -> bytes:
  """Inserts a valid PNG chunk immediately before the trailing IEND chunk."""
  iend_len = 12  # 4-byte length + b"IEND" + 4-byte CRC32
  crc = zlib.crc32(chunk_type + payload) & 0xFFFFFFFF
  chunk = (
      struct.pack(">I", len(payload))
      + chunk_type
      + payload
      + struct.pack(">I", crc)
  )
  return png_bytes[:-iend_len] + chunk + png_bytes[-iend_len:]


def _make_gemini_png_bytes(
    w: int = 800,
    h: int = 600,
    *,
    raw_iptc_without_8bim: bool = False,
    exif_orientation: int | None = None,
    xmp_after_idat: bool = False,
) -> bytes:
  """Builds a Gemini-style PNG fixture containing XMP, IPTC, and EXIF chunks."""
  iptc_iim = _make_sample_iptc_iim()
  iptc_blob = (
      iptc_iim if raw_iptc_without_8bim else _make_photoshop_8bim_iptc(iptc_iim)
  )
  pnginfo = PngImagePlugin.PngInfo()
  if not xmp_after_idat:
    pnginfo.add_itxt("XML:com.adobe.xmp", _SAMPLE_GEMINI_XMP.decode("utf-8"))
  pnginfo.add_text(
      "Raw profile type iptc",
      f"\nIPTC profile\n{len(iptc_blob):8d}\n{iptc_blob.hex()}\n",
      zip=True,
  )
  exif_obj = Image.Exif()
  exif_obj[0x013B] = "Made with Google AI"  # Artist
  if exif_orientation is not None:
    exif_obj[0x0112] = exif_orientation
  exif_bytes = exif_obj.tobytes()
  pnginfo.add_text(
      "Raw profile type APP1",
      f"\ngeneric profile\n{len(exif_bytes):8d}\n{exif_bytes.hex()}\n",
      zip=True,
  )
  buf = io.BytesIO()
  src_im = Image.new("RGB", (w, h), color=(240, 240, 240))
  # Paint a red top band so orientation transposes are observable in pixels.
  for y in range(min(40, h)):
    for x in range(w):
      src_im.putpixel((x, y), (220, 20, 20))
  src_im.save(buf, format="PNG", pnginfo=pnginfo)
  data = buf.getvalue()
  if xmp_after_idat:
    itxt_payload = b"XML:com.adobe.xmp\x00\x00\x00\x00\x00" + _SAMPLE_GEMINI_XMP
    data = _append_png_chunk_before_iend(data, b"iTXt", itxt_payload)
  return data


@pytest.mark.parametrize("fit_mode", ("pad", "crop"))
@pytest.mark.parametrize("raw_iptc_without_8bim", (False, True))
def test_resize_image_bytes_to_jpeg_preserves_png_xmp_iptc_and_exif(
    fit_mode: str,
    raw_iptc_without_8bim: bool,
):
  """Verifies PNG-to-JPEG resize preserves XMP, IPTC-IIM, and upright EXIF."""
  png_bytes = _make_gemini_png_bytes(
      800,
      600,
      raw_iptc_without_8bim=raw_iptc_without_8bim,
      exif_orientation=6,
  )
  jpeg_bytes, dims = resize_image_bytes_to_jpeg(
      png_bytes, 1500, 1500, fit_mode=fit_mode, quality=92
  )
  assert dims == (1500, 1500)

  with Image.open(io.BytesIO(jpeg_bytes)) as out_im:
    assert out_im.format == "JPEG"
    assert out_im.size == (1500, 1500)
    assert out_im.info.get("xmp") == _SAMPLE_GEMINI_XMP
    assert IptcImagePlugin.getiptcinfo(out_im) == {
        (2, 110): b"Made with Google AI"
    }
    out_exif = out_im.getexif()
    assert out_exif.get(0x013B) == "Made with Google AI"
    # Orientation must be normalized to upright after exif_transpose.
    assert out_exif.get(0x0112) == 1
    if fit_mode == "crop":
      # Orientation 6 rotates 90 deg CW: original red top band moves to right.
      right_px = out_im.getpixel((1485, 750))
      top_px = out_im.getpixel((750, 15))
      assert right_px[0] > 180 and right_px[1] < 80
      assert top_px[0] > 200 and top_px[1] > 200


def test_extract_image_metadata_reads_post_idat_png_chunks():
  """Verifies post-IDAT PNG iTXt XMP chunks are loaded before extraction."""
  png_bytes = _make_gemini_png_bytes(400, 400, xmp_after_idat=True)
  with Image.open(io.BytesIO(png_bytes)) as opened_im:
    # Before load(), Pillow has not scanned chunks after IDAT.
    assert "xmp" not in opened_im.info
    meta = extract_image_metadata(opened_im)
  assert meta.xmp == _SAMPLE_GEMINI_XMP

  jpeg_bytes, dims = resize_image_bytes_to_jpeg(png_bytes, 800, 800)
  assert dims == (800, 800)
  with Image.open(io.BytesIO(jpeg_bytes)) as out_im:
    assert out_im.info.get("xmp") == _SAMPLE_GEMINI_XMP


def test_resize_image_bytes_to_jpeg_preserves_jpeg_xmp_and_app13_and_fastpath():
  """Verifies JPEG resize keeps XMP/APP13 and same-size JPEG passes through."""
  iptc_iim = _make_sample_iptc_iim()
  app13_payload = b"Photoshop 3.0\x00" + _make_photoshop_8bim_iptc(iptc_iim)
  app13_seg = (
      b"\xff\xed" + struct.pack(">H", len(app13_payload) + 2) + app13_payload
  )
  src_buf = io.BytesIO()
  Image.new("RGB", (1024, 1024), color=(200, 210, 220)).save(
      src_buf,
      format="JPEG",
      quality=92,
      xmp=_SAMPLE_GEMINI_XMP,
      extra=app13_seg,
  )
  src_jpeg = src_buf.getvalue()

  # Resized JPEG retains XMP and APP13 IPTC-IIM.
  resized_bytes, dims = resize_image_bytes_to_jpeg(
      src_jpeg, 1500, 1500, fit_mode="pad", quality=92
  )
  assert dims == (1500, 1500)
  with Image.open(io.BytesIO(resized_bytes)) as out_im:
    assert out_im.size == (1500, 1500)
    assert out_im.info.get("xmp") == _SAMPLE_GEMINI_XMP
    assert IptcImagePlugin.getiptcinfo(out_im) == {
        (2, 110): b"Made with Google AI"
    }

  # Exact same-dimension upright JPEG takes lossless passthrough fast-path.
  same_bytes, same_dims = resize_image_bytes_to_jpeg(
      src_jpeg, 1024, 1024, fit_mode="pad", quality=92
  )
  assert same_dims == (1024, 1024)
  assert same_bytes == src_jpeg


def test_extract_image_metadata_handles_oversized_xmp_and_corrupt_profiles():
  """Verifies oversized XMP, malformed profiles, and non-RGB ICC are skipped."""
  im = Image.new("RGB", (64, 64), color=(10, 20, 30))
  im.info["xmp"] = b"x" * 70000  # Exceeds JPEG APP1 65504-byte limit.
  im.info["Raw profile type iptc"] = "\nIPTC profile\n      10\nnot-hex!!\n"
  im.info["Raw profile type APP1"] = "\ngeneric profile\n     999\nabcd\n"
  im.info["icc_profile"] = b"\x00" * 16 + b"CMYK" + b"\x00" * 16

  meta = extract_image_metadata(im)
  assert meta.xmp is None
  assert meta.app13_segments is None
  assert meta.exif is None
  assert meta.icc_profile is None

  rgb_icc = b"\x00" * 16 + b"RGB " + b"\x00" * 16
  im.info["icc_profile"] = rgb_icc
  assert extract_image_metadata(im).icc_profile == rgb_icc
