#!/usr/bin/env python3
"""Uji algoritma gabung Smart Scan F4 dengan gambar sintetis.

Jalankan:  python3 test_stitch.py
Tidak butuh scanner dan tidak butuh layar.
"""

import re
import tempfile
import time
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from scanly import (enhance_image, fit_to_f4, make_demo_document,
                       resolve_save_path, save_image, save_multipage_pdf,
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


def make_landscape_table(width: int = 2480, height: int = 1754) -> Image.Image:
    """Dokumen landscape lebar berisi tabel, mirip formulir F4 pengguna."""
    img = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(img)
    rng = np.random.default_rng(11)
    draw.text((70, 55), "DATA KELUARGA - FORMULIR F4 LANDSCAPE",
              fill=(20, 20, 20))
    cols = [70, 260, 760, 1120, 1420, 1760, 2080, width - 70]
    y = 130
    row = 0
    while y < height - 110:
        row_h = int(rng.integers(58, 96))
        for x in cols:
            draw.line([x, y, x, y + row_h], fill=(60, 60, 60), width=3)
        draw.line([cols[0], y, cols[-1], y], fill=(60, 60, 60), width=3)
        for c in range(len(cols) - 1):
            # Isi sel menyerupai tulisan dengan panjang acak per sel.
            x = cols[c] + 18
            while x < cols[c + 1] - 70:
                word_w = int(rng.integers(35, 110))
                draw.rectangle(
                    [x, y + row_h // 2 - 8,
                     min(x + word_w, cols[c + 1] - 16), y + row_h // 2 + 8],
                    fill=(35, 35, 35))
                x += word_w + 20
        draw.text((cols[0] + 12, y + 10), str(row), fill=(160, 30, 30))
        y += row_h
        row += 1
    draw.line([cols[0], y, cols[-1], y], fill=(60, 60, 60), width=3)
    return img


def test_landscape_large_shift() -> None:
    """Geseran mendatar besar (belasan persen lebar) + overlap beragam.

    Ini kasus hasil scan asli yang sebelumnya berbayang: batas geser lama
    hanya 5% lebar, jadi sambungan tidak pernah ketemu dan blend seluruh
    overlap menimbulkan gambar ganda.
    """
    doc = make_landscape_table()
    cases = [
        # (overlap, geser isi potongan bawah, kecerahan bawah)
        (420, 298, 1.0),    # geser +12% lebar
        (260, -360, 1.0),   # geser -14,5% lebar, overlap kecil
        (640, 200, 1.0),    # overlap besar
        (180, -150, 0.92),  # overlap sangat kecil + scan bawah lebih gelap
    ]
    for overlap, shift, brightness in cases:
        top, bottom = split_for_demo(doc, overlap=overlap)
        moved = Image.new("RGB", bottom.size, "white")
        moved.paste(bottom, (shift, 0))
        if brightness != 1.0:
            moved = moved.point(lambda v: int(v * brightness))
        start = time.time()
        result = stitch_images(top, moved)
        elapsed = time.time() - start
        print(f"[landscape] overlap {overlap} geser {shift} -> terdeteksi "
              f"overlap {result.overlap_px}, shift {result.x_shift_px} "
              f"(seharusnya {-shift}), {elapsed:.2f} detik")
        assert abs(result.overlap_px - overlap) <= 4
        assert abs(result.x_shift_px - (-shift)) <= 4
        assert abs(result.image.height - doc.height) <= 4
        # Tidak boleh hang: pencarian lama per kandidat bisa puluhan detik
        # di Chromebook; korelasi FFT harus jauh di bawah batas ini.
        assert elapsed < 15
        if brightness == 1.0:
            # Daerah tengah hasil gabung harus sama dengan dokumen asli,
            # bukan berbayang ganda di daerah tumpang tindih.
            top_x = max(0, -result.x_shift_px)
            got = np.asarray(result.image, dtype=np.int16)
            want = np.asarray(doc, dtype=np.int16)
            h = min(got.shape[0], want.shape[0])
            # Toleransi geser vertikal 2 piksel: overlap terdeteksi boleh
            # meleset 1 piksel tanpa menimbulkan bayangan yang terlihat.
            diff = min(
                np.abs(got[max(0, d):h + min(0, d),
                           top_x + 400:top_x + 1900]
                       - want[max(0, -d):h - max(0, d), 400:1900]).mean()
                for d in range(-2, 3))
            print(f"[landscape] selisih piksel rata-rata {diff:.3f}")
            assert diff < 2.0


def make_periodic_table(width: int = 2480, height: int = 1754,
                        background: int = 255) -> Image.Image:
    """Tabel landscape berkolom sama lebar (pola berulang) seperti formulir
    asli pengguna: kandidat geser satu kolom terlihat mirip secara kasar."""
    img = Image.new("RGB", (width, height), (background,) * 3)
    draw = ImageDraw.Draw(img)
    rng = np.random.default_rng(3)
    draw.text((70, 50), "DATA KELUARGA YANG MENJADI TANGGUNGAN PEGAWAI",
              fill=(0, 0, 0))
    cols = list(range(70, width - 60, 240))
    y = 130
    while y < height - 100:
        row_h = 72
        for x in cols:
            draw.line([x, y, x, y + row_h], fill=(60, 60, 60), width=3)
        draw.line([cols[0], y, cols[-1], y], fill=(60, 60, 60), width=3)
        for c in range(len(cols) - 1):
            x = cols[c] + 16
            while x < cols[c + 1] - 60:
                word_w = int(rng.integers(30, 90))
                draw.rectangle(
                    [x, y + 28, min(x + word_w, cols[c + 1] - 14), y + 44],
                    fill=(35, 35, 35))
                x += word_w + 18
        y += row_h
    return img


def test_periodic_table_rotation() -> None:
    """Kolom berulang + geser besar + miring 0,5-1,5 derajat antar potongan.

    Ini kasus hasil asli versi 1.0.16: sambungan tengah dobel dan header
    kepotong. Tanpa koreksi rotasi sambungan hanya pas di tengah; tanpa
    penilaian banyak kandidat, alias geser satu kolom bisa menang.
    """
    doc = make_periodic_table()
    cases = [
        # (overlap, geser isi bawah, miring bawah derajat, kecerahan)
        (420, 240, 1.0, 1.0),
        (300, -240, -1.2, 0.94),
        (560, 480, 0.6, 1.0),
        (260, -360, 1.5, 1.0),
    ]
    for overlap, shift, angle, brightness in cases:
        top, bottom = split_for_demo(doc, overlap=overlap)
        moved = Image.new("RGB", bottom.size, "white")
        moved.paste(bottom, (shift, 0))
        moved = moved.rotate(angle, resample=Image.BILINEAR,
                             fillcolor="white")
        if brightness != 1.0:
            moved = moved.point(lambda v: int(v * brightness))
        start = time.time()
        result = stitch_images(top, moved)
        elapsed = time.time() - start
        print(f"[tabel miring] overlap {overlap} geser {shift} "
              f"miring {angle} -> overlap {result.overlap_px}, "
              f"shift {result.x_shift_px}, koreksi "
              f"{result.rotation_deg:.3f} derajat, {elapsed:.2f} detik")
        assert elapsed < 15
        assert abs(result.overlap_px - overlap) <= 4
        assert abs(result.x_shift_px - (-shift)) <= 6
        assert abs(result.rotation_deg - (-angle)) <= 0.2
        assert abs(result.image.height - doc.height) <= 4
        top_x = max(0, -result.x_shift_px)
        got = np.asarray(result.image, dtype=np.int16)
        want = np.asarray(doc, dtype=np.int16)
        # Header potongan atas harus utuh, tidak kepotong kanvas.
        header_diff = np.abs(
            got[30:110, top_x + 60:top_x + 900]
            - want[30:110, 60:900]).mean()
        assert header_diff < 1.0, f"header berubah: {header_diff}"
        if brightness == 1.0:
            h = min(got.shape[0], want.shape[0])
            diff = np.abs(got[150:h - 80, top_x + 300:top_x + 2100]
                          - want[150:h - 80, 300:2100]).mean()
            print(f"[tabel miring] selisih piksel rata-rata {diff:.2f}")
            assert diff < 5.0


def test_document_background_clean() -> None:
    """Latar abu-abu scan harus jadi putih bersih di mode Dokumen."""
    gray_doc = make_periodic_table(background=218)
    enhanced = enhance_image(gray_doc, "Dokumen")
    p90 = float(np.percentile(np.asarray(enhanced), 90))
    print(f"[latar dokumen] persentil 90 sesudah perjelas: {p90:.0f}")
    assert p90 >= 252


def test_huge_overlap_f4() -> None:
    """Overlap ~92%: kasus scan F4 asli pengguna.

    F4 hanya 33 mm lebih panjang dari kaca A4, jadi dua potongan yang
    benar tumpang tindih sekitar 90% tinggi potongan. Batas overlap
    lama 65% memaksa sambungan salah dan hasil dobel di tengah.
    """
    doc = make_periodic_table(width=2480, height=4212)
    top = doc.crop((0, 0, doc.width, 3898))
    bottom = doc.crop((0, 314, doc.width, doc.height))
    start = time.time()
    result = stitch_images(top, bottom)
    elapsed = time.time() - start
    print(f"[overlap 92%] terdeteksi overlap {result.overlap_px} "
          f"(seharusnya 3584), shift {result.x_shift_px}, "
          f"{elapsed:.2f} detik")
    assert abs(result.overlap_px - 3584) <= 4
    assert abs(result.x_shift_px) <= 4
    assert abs(result.image.height - doc.height) <= 4
    got = np.asarray(result.image, dtype=np.int16)
    want = np.asarray(doc, dtype=np.int16)
    h = min(got.shape[0], want.shape[0])
    diff = np.abs(got[100:h - 100, 300:2100]
                  - want[100:h - 100, 300:2100]).mean()
    print(f"[overlap 92%] selisih piksel rata-rata {diff:.3f}")
    assert diff < 2.0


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
        # Pilihan format harus menang atas nama file: tanpa ekstensi
        # maupun ekstensi lain, hasil tersimpan sesuai format pilihan.
        for fmt, ext, magic in (("JPG", ".jpg", b"\xff\xd8"),
                                ("PNG", ".png", b"\x89PNG"),
                                ("PDF", ".pdf", b"%PDF")):
            for name in ("tanpa-ekstensi", "salah.pdf"):
                path = save_image(doc, Path(tmp) / name, dpi=150, fmt=fmt)
                assert path.suffix == ext, (fmt, name, path)
                assert path.read_bytes()[:len(magic)] == magic
            print(f"[simpan] format {fmt} tersimpan sebagai {ext}")
        assert resolve_save_path("a/b", "JPG").suffix == ".jpg"
        assert resolve_save_path("a/b.png", "PDF").suffix == ".pdf"

        # Orientasi kanvas mengikuti gambar: landscape -> F4 330x215 mm,
        # portrait -> F4 215x330 mm, untuk JPG/PNG/PDF, tanpa stretch.
        landscape = make_demo_document(width=1400, height=900)
        portrait = make_demo_document(width=900, height=1400)
        fitted_land = fit_to_f4(landscape, dpi=150)
        assert (fitted_land.width, fitted_land.height) == (
            round(330 / 25.4 * 150), round(215 / 25.4 * 150)), fitted_land.size
        for img, label, want in (
                (landscape, "landscape",
                 (round(330 / 25.4 * 150), round(215 / 25.4 * 150))),
                (portrait, "portrait",
                 (round(215 / 25.4 * 150), round(330 / 25.4 * 150)))):
            for fmt in ("JPG", "PNG"):
                path = save_image(img, Path(tmp) / f"{label}.bin",
                                  dpi=150, fmt=fmt)
                with Image.open(path) as saved:
                    assert saved.size == want, (label, fmt, saved.size)
            path = save_image(img, Path(tmp) / f"{label}.bin",
                              dpi=150, fmt="PDF")
            box = re.search(rb"/MediaBox \[ *0 0 ([\d.]+) ([\d.]+) *\]",
                            path.read_bytes())
            assert box, (label, "MediaBox tidak ditemukan")
            page_w, page_h = float(box.group(1)), float(box.group(2))
            assert abs(page_w - want[0] / 150 * 72) < 1.0, (label, page_w)
            assert abs(page_h - want[1] / 150 * 72) < 1.0, (label, page_h)
            print(f"[orientasi] {label} JPG/PNG {want[0]}x{want[1]} px, "
                  f"PDF {page_w:.1f}x{page_h:.1f} pt")

        # PDF banyak halaman: orientasi tiap halaman mengikuti gambarnya.
        multi = save_multipage_pdf([landscape, portrait],
                                   Path(tmp) / "campuran.pdf", dpi=150)
        boxes = re.findall(rb"/MediaBox \[ *0 0 ([\d.]+) ([\d.]+) *\]",
                           multi.read_bytes())
        assert len(boxes) == 2, boxes
        assert float(boxes[0][0]) > float(boxes[0][1]), boxes[0]
        assert float(boxes[1][0]) < float(boxes[1][1]), boxes[1]
        print("[orientasi] PDF banyak halaman campuran landscape+portrait benar")


if __name__ == "__main__":
    test_exact_overlap()
    test_shifted_bottom()
    test_landscape_large_shift()
    test_periodic_table_rotation()
    test_document_background_clean()
    test_huge_overlap_f4()
    test_manual_overlap()
    test_save_f4()
    print("SEMUA UJI GABUNG LULUS")
