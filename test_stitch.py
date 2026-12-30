#!/usr/bin/env python3
"""Uji algoritma gabung Smart Scan F4 dengan gambar sintetis.

Jalankan:  python3 test_stitch.py
Tidak butuh scanner dan tidak butuh layar.
"""

import tempfile
from pathlib import Path

import numpy as np
from PIL import Image

from scanly import (fit_to_f4, make_demo_document, save_image,
                       split_for_demo, stitch_images)


def test_exact_overlap() -> None:
    doc = make_demo_document(width=900, height=1400)
    top, bottom = split_for_demo(doc, overlap=260)
    result = stitch_images(top, bottom)
    print(f"[overlap pas] hasil {result.image.width}x{result.image.height}, "
          f"overlap terdeteksi {result.overlap_px} (seharusnya 260), "
          f"shift {result.x_shift_px}")
    assert result.image.height == doc.height
    assert abs(result.overlap_px - 260) <= 3
    # Isi hasil gabung harus sama dengan dokumen asli (selisih piksel kecil).
    diff = np.abs(np.asarray(result.image, dtype=np.int16)
                  - np.asarray(doc, dtype=np.int16))
    print(f"[overlap pas] selisih piksel rata-rata {diff.mean():.3f}")
    assert diff.mean() < 1.0


def test_shifted_bottom() -> None:
    """Potongan bawah bergeser 14 piksel ke kanan, seperti dokumen miring
    sedikit saat diletakkan ulang di kaca scanner."""
    doc = make_demo_document(width=900, height=1400)
    top, bottom = split_for_demo(doc, overlap=300)
    shifted = Image.new("RGB", bottom.size, "white")
    shifted.paste(bottom, (14, 0))
    result = stitch_images(top, shifted)
    # Isi potongan bawah bergeser +14 di dalam gambarnya, jadi untuk
    # meluruskannya potongan itu harus diletakkan pada x = -14.
    print(f"[geser kanan] hasil {result.image.width}x{result.image.height}, "
          f"overlap {result.overlap_px} (seharusnya 300), "
          f"shift terdeteksi {result.x_shift_px} (seharusnya -14)")
    assert result.image.height == doc.height
    assert abs(result.overlap_px - 300) <= 3
    assert abs(result.x_shift_px - (-14)) <= 3


def test_manual_overlap() -> None:
    doc = make_demo_document(width=800, height=1200)
    top, bottom = split_for_demo(doc, overlap=200)
    result = stitch_images(top, bottom, overlap_px=200, x_shift_px=0)
    assert result.image.height == doc.height
    print("[manual] overlap manual 200 -> tinggi hasil benar")


def test_save_f4() -> None:
    doc = make_demo_document(width=900, height=1400)
    fitted = fit_to_f4(doc, dpi=150)
    # F4 215x330 mm pada 150 DPI = 1270 x 1949 piksel (dibulatkan).
    print(f"[F4] kanvas 150 DPI: {fitted.width}x{fitted.height}")
    assert fitted.width == round(215 / 25.4 * 150)
    assert fitted.height == round(330 / 25.4 * 150)
    with tempfile.TemporaryDirectory() as tmp:
        for name in ("hasil.pdf", "hasil.jpg", "hasil.png"):
            path = save_image(doc, Path(tmp) / name, dpi=150)
            assert path.exists() and path.stat().st_size > 1000
            print(f"[F4] {name} tersimpan ({path.stat().st_size} byte)")


if __name__ == "__main__":
    test_exact_overlap()
    test_shifted_bottom()
    test_manual_overlap()
    test_save_f4()
    print("SEMUA UJI GABUNG LULUS")
