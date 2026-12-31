#!/usr/bin/env python3
"""
Scanly - aplikasi scan ringan untuk Chromebook (Linux/Crostini)
dengan scanner flatbed A4 dan Smart Scan F4 dua tahap.

Dokumen F4 (215 x 330 mm) lebih panjang dari kaca scanner A4, jadi dokumen
discan dua kali (bagian atas lalu bagian bawah, dengan area tumpang tindih),
kemudian kedua potongan digabung otomatis menjadi satu dokumen F4 utuh.
"""

from __future__ import annotations

import argparse
import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path

try:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
except Exception:  # pragma: no cover - Tkinter belum terpasang
    tk = None  # type: ignore

import numpy as np
from PIL import Image, ImageDraw, ImageOps, ImageEnhance, ImageFilter

APP_NAME = "Scanly"
# Ukuran kertas F4/Folio yang umum dipakai di Indonesia: 215 x 330 mm.
F4_MM = (215.0, 330.0)
A4_MM = (210.0, 297.0)
MODES = ("Color", "Gray", "Lineart")
DPIS = (150, 200, 300, 600)

# ---------------------------------------------------------------------------
# Pembaruan otomatis (seperti aplikasi PWA: cek saat dibuka, bila online)
# ---------------------------------------------------------------------------
# Versi dibaca dari file VERSION di samping scanly.py; angka cadangan ini
# dipakai bila file VERSION tidak ada (mis. salinan lama).
_FALLBACK_VERSION = "1.0.0"
UPDATE_VERSION_URL = ("https://raw.githubusercontent.com/"
                      "misteradotz/scanly/main/VERSION")
UPDATE_ZIP_URL = ("https://github.com/misteradotz/scanly/"
                  "archive/refs/heads/main.zip")
# Hanya file aplikasi ini yang boleh diganti saat update. File lain di
# folder terpasang (termasuk hasil scan pengguna) tidak disentuh sama sekali.
UPDATE_FILES = ("scanly.py", "VERSION", "scanly.png", "scanly-192.png",
                "scanly.desktop", "README.md", "install.sh")


def app_dir() -> Path:
    """Folder tempat scanly.py yang sedang berjalan berada."""
    return Path(__file__).resolve().parent


def installed_dir() -> Path:
    """Folder aplikasi terpasang yang menjadi target update.

    Normalnya ~/.local/share/scanly (hasil install.sh). Bila Scanly
    dijalankan portabel dari folder lain dan belum terpasang, folder
    berjalan itulah yang diperbarui.
    """
    target = Path.home() / ".local" / "share" / "scanly"
    if app_dir() == target or (target / "scanly.py").exists():
        return target
    return app_dir()


def read_version(folder: Path | None = None) -> str:
    try:
        text = ((folder or app_dir()) / "VERSION").read_text(
            encoding="utf-8").strip()
        return text.splitlines()[0].strip() if text else _FALLBACK_VERSION
    except Exception:
        return _FALLBACK_VERSION


APP_VERSION = read_version()


def parse_version(text: str) -> tuple[int, ...]:
    """Ubah 'v1.2.3' menjadi (1, 2, 3); bagian non-angka diabaikan."""
    cleaned = text.strip().lstrip("vV").split("-")[0].split("+")[0]
    parts = []
    for chunk in cleaned.split("."):
        digits = "".join(ch for ch in chunk if ch.isdigit())
        parts.append(int(digits) if digits else 0)
    return tuple(parts) or (0,)


def is_newer(latest: str, current: str = APP_VERSION) -> bool:
    a, b = parse_version(latest), parse_version(current)
    width = max(len(a), len(b))
    return a + (0,) * (width - len(a)) > b + (0,) * (width - len(b))


def fetch_latest_version(url: str = UPDATE_VERSION_URL,
                         timeout: float = 6.0) -> str:
    """Ambil nomor versi terbaru dari GitHub. Melempar Exception bila gagal
    (offline, timeout, dsb.) agar pemanggil bisa diam saja."""
    import time as _time
    if url.startswith("http"):
        sep = "&" if "?" in url else "?"
        url = f"{url}{sep}t={int(_time.time())}"
    request = urllib.request.Request(
        url,
        headers={"User-Agent": f"Scanly/{APP_VERSION}", "Cache-Control": "no-cache"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        text = response.read(256).decode("utf-8", "replace").strip()
    if not text or not any(ch.isdigit() for ch in text):
        raise ValueError(f"Isi VERSION tidak dikenal: {text!r}")
    return text.splitlines()[0].strip()


def _find_zip_root(zf: zipfile.ZipFile) -> str:
    """Cari folder akar di dalam ZIP GitHub (mis. 'scanly-main/')."""
    for name in zf.namelist():
        if name.endswith("/scanly.py") and name.count("/") == 1:
            return name[: -len("scanly.py")]
    if "scanly.py" in zf.namelist():
        return ""
    raise ValueError("ZIP update tidak berisi scanly.py")


def apply_update_zip(zip_path: Path, target_dir: Path,
                     expected_version: str | None = None) -> str:
    """Pasang isi ZIP update ke target_dir dengan aman.

    - Hanya file di UPDATE_FILES yang diganti; file lain (hasil scan
      pengguna, pengaturan, dsb.) tidak dihapus/diubah.
    - scanly.py baru diperiksa sintaksnya dulu; bila rusak, update batal
      dan aplikasi lama tetap utuh.
    - Setiap file ditulis ke file sementara lalu diganti atomik.
    Mengembalikan nomor versi baru.
    """
    target_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path) as zf:
        root = _find_zip_root(zf)
        names = set(zf.namelist())
        payloads: dict[str, bytes] = {}
        for fname in UPDATE_FILES:
            entry = root + fname
            if entry in names:  # nama persis dari daftar putih, anti zip-slip
                payloads[fname] = zf.read(entry)
    if "scanly.py" not in payloads:
        raise ValueError("ZIP update tidak berisi scanly.py")
    # Periksa sintaks sebelum menyentuh aplikasi yang terpasang.
    compile(payloads["scanly.py"].decode("utf-8"), "scanly.py", "exec")
    new_version = expected_version or ""
    if "VERSION" in payloads:
        new_version = payloads["VERSION"].decode(
            "utf-8", "replace").strip().splitlines()[0].strip()
    if expected_version and new_version and \
            parse_version(new_version) != parse_version(expected_version):
        raise ValueError(
            f"Versi di ZIP ({new_version}) tidak cocok dengan yang "
            f"diumumkan ({expected_version})")
    for fname, data in payloads.items():
        dest = target_dir / fname
        fd, tmp_name = tempfile.mkstemp(dir=target_dir, prefix=".scanly-")
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
            os.replace(tmp_name, dest)  # ganti atomik, file lain utuh
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
    return new_version or APP_VERSION


def download_and_apply_update(zip_url: str = UPDATE_ZIP_URL,
                              target_dir: Path | None = None,
                              expected_version: str | None = None,
                              timeout: float = 60.0) -> str:
    """Unduh ZIP main dari GitHub lalu pasang. Mengembalikan versi baru."""
    target = target_dir or installed_dir()
    request = urllib.request.Request(
        zip_url, headers={"User-Agent": f"Scanly/{APP_VERSION}"})
    with tempfile.TemporaryDirectory(prefix="scanly-update-") as tmp:
        zip_path = Path(tmp) / "scanly-main.zip"
        with urllib.request.urlopen(request, timeout=timeout) as response, \
                open(zip_path, "wb") as fh:
            shutil.copyfileobj(response, fh)
        return apply_update_zip(zip_path, target, expected_version)


# ---------------------------------------------------------------------------
# Bagian inti: penggabungan dua potongan scan (stitching)
# ---------------------------------------------------------------------------

@dataclass
class StitchResult:
    image: Image.Image
    overlap_px: int        # tinggi area tumpang tindih yang dipakai
    x_shift_px: int        # geser horizontal potongan bawah terhadap atas
    score: float           # skor kecocokan (semakin kecil semakin cocok)
    rotation_deg: float = 0.0  # koreksi rotasi potongan bawah (derajat)


@dataclass
class Alignment:
    overlap_px: int
    x_shift_px: int
    rotation_deg: float    # sudut koreksi untuk potongan bawah
    score: float           # 0 = cocok sempurna, makin besar makin buruk


def _ink_weights(gray: np.ndarray) -> np.ndarray:
    """Ubah grayscale jadi bobot tinta 0..1 (gelap = mendekati 1).

    Latar putih/abu muda mendekati 0, tulisan hitam mendekati 1. Bobot
    dikuadratkan supaya bintik latar yang samar tidak ikut menentukan
    pencocokan, sedangkan tulisan/tabel yang tegas menang.
    """
    w = np.clip((228.0 - gray.astype(np.float32)) / 170.0, 0.0, 1.0)
    return w * w


def _scaled_ink(img: Image.Image, target_width: int,
                box: tuple[int, int, int, int] | None = None
                ) -> tuple[np.ndarray, float, float]:
    """Ambil bobot tinta gambar (atau potongannya) pada lebar target.

    Mengembalikan (array, skala_x, skala_y) dengan skala = ukuran hasil
    dibagi ukuran potongan asli, untuk memetakan koordinat kembali.
    """
    part = img.crop(box) if box is not None else img
    gray = part.convert("L")
    if gray.width > target_width:
        new_h = max(1, round(gray.height * target_width / gray.width))
        gray = gray.resize((target_width, new_h), Image.LANCZOS)
    arr = _ink_weights(np.asarray(gray))
    return arr, gray.width / part.width, gray.height / part.height


def _integral(arr: np.ndarray) -> np.ndarray:
    """Integral image dengan baris/kolom nol di awal untuk jumlah kotak."""
    out = np.zeros((arr.shape[0] + 1, arr.shape[1] + 1), dtype=np.float64)
    out[1:, 1:] = np.cumsum(np.cumsum(arr, axis=0), axis=1)
    return out


def _rect_sums(integ: np.ndarray, r0: np.ndarray, r1: np.ndarray,
               c0: np.ndarray, c1: np.ndarray) -> np.ndarray:
    """Jumlah kotak untuk semua kombinasi baris (r0,r1) x kolom (c0,c1)."""
    return (integ[np.ix_(r1, c1)] - integ[np.ix_(r0, c1)]
            - integ[np.ix_(r1, c0)] + integ[np.ix_(r0, c0)])


def _translation_scores(a: np.ndarray, b: np.ndarray,
                        dys: np.ndarray, dxs: np.ndarray) -> np.ndarray:
    """Skor kemiripan kosinus bobot tinta untuk semua kandidat (dy, dx).

    Semua kandidat dinilai sekaligus: korelasi silang bobot tinta lewat FFT
    (cepat, tidak mengulang per kandidat seperti cara lama yang bisa hang),
    dinormalkan memakai integral image. Skor 0..1, besar = cocok.
    Kandidat bertinta terlalu sedikit dihukum supaya potongan nyaris
    kosong tidak menang palsu.
    """
    ha, wa = a.shape
    hb, wb = b.shape
    pad_h, pad_w = ha + hb, wa + wb
    corr = np.fft.irfft2(
        np.fft.rfft2(a, s=(pad_h, pad_w))
        * np.conj(np.fft.rfft2(b, s=(pad_h, pad_w))),
        s=(pad_h, pad_w))
    matched = corr[np.ix_(dys % pad_h, dxs % pad_w)]

    int_a, int_b = _integral(a), _integral(b)
    int_a2, int_b2 = _integral(a * a), _integral(b * b)
    a_r0 = np.clip(dys, 0, ha); a_r1 = np.clip(dys + hb, 0, ha)
    a_c0 = np.clip(dxs, 0, wa); a_c1 = np.clip(dxs + wb, 0, wa)
    b_r0 = np.clip(-dys, 0, hb); b_r1 = np.clip(ha - dys, 0, hb)
    b_c0 = np.clip(-dxs, 0, wb); b_c1 = np.clip(wa - dxs, 0, wb)
    sum_a = _rect_sums(int_a, a_r0, a_r1, a_c0, a_c1)
    sum_b = _rect_sums(int_b, b_r0, b_r1, b_c0, b_c1)
    sum_a2 = _rect_sums(int_a2, a_r0, a_r1, a_c0, a_c1)
    sum_b2 = _rect_sums(int_b2, b_r0, b_r1, b_c0, b_c1)

    denom = np.sqrt(np.maximum(sum_a2 * sum_b2, 0.0))
    cosine = np.where(denom > 1e-9, matched / np.maximum(denom, 1e-9), 0.0)
    ink_factor = 1.0 - np.exp(-np.minimum(sum_a, sum_b)
                              / max(12.0, wa * 0.08))
    width_frac = np.maximum(a_c1 - a_c0, 0) / max(wa, 1)
    score = cosine * ink_factor * (width_frac ** 0.12)[None, :]
    return np.where((a_r1 - a_r0)[:, None] > 2, score, -1.0)


def _best_translation(a: np.ndarray, b: np.ndarray,
                      dys: np.ndarray, dxs: np.ndarray
                      ) -> tuple[int, int, float]:
    """Posisi asal b terhadap a (dy, dx) dengan skor tertinggi."""
    score = _translation_scores(a, b, dys, dxs)
    idx = int(np.argmax(score))
    iy, ix = np.unravel_index(idx, score.shape)
    return int(dys[iy]), int(dxs[ix]), float(score[iy, ix])


def _peaks(score: np.ndarray, dys: np.ndarray, dxs: np.ndarray,
           count: int = 4, radius: int = 7) -> list[tuple[float, int, int]]:
    """Ambil beberapa puncak skor terpisah (bukan hanya yang tertinggi).

    Dokumen tabel berkolom berulang punya banyak kandidat mirip (alias
    geser satu kolom/baris). Kandidat-kandidat itu harus ikut dinilai
    ulang pada resolusi lebih tinggi, bukan langsung dibuang.
    """
    work = score.copy()
    out = []
    for _ in range(count):
        idx = int(np.argmax(work))
        iy, ix = np.unravel_index(idx, work.shape)
        if work[iy, ix] <= 0:
            break
        out.append((float(work[iy, ix]), int(dys[iy]), int(dxs[ix])))
        y0, y1 = max(0, iy - radius), min(work.shape[0], iy + radius + 1)
        x0, x1 = max(0, ix - radius), min(work.shape[1], ix + radius + 1)
        work[y0:y1, x0:x1] = -1.0
    return out


def _robust_score(a: np.ndarray, b: np.ndarray, dy: int, dx: int) -> float:
    """Nilai kecocokan satu kandidat pada daerah tumpang tindihnya.

    Memakai F1 bobot tinta (tinta yang sama persis di kedua potongan)
    ditambah kemiripan kosinus. Alias pola tabel berulang terlihat mirip
    secara kasar, tetapi isi selnya berbeda, sehingga F1-nya kalah dari
    posisi yang benar. Skor 0..1, besar = cocok.
    """
    ha, wa = a.shape
    hb, wb = b.shape
    a_r0, a_r1 = max(0, dy), min(ha, dy + hb)
    a_c0, a_c1 = max(0, dx), min(wa, dx + wb)
    if a_r1 - a_r0 < 3 or a_c1 - a_c0 < 3:
        return -1.0
    pa = a[a_r0:a_r1, a_c0:a_c1]
    pb = b[a_r0 - dy:a_r1 - dy, a_c0 - dx:a_c1 - dx]
    sum_a, sum_b = float(pa.sum()), float(pb.sum())
    if min(sum_a, sum_b) < 5.0:
        return -1.0
    f1 = 2.0 * float(np.minimum(pa, pb).sum()) / (sum_a + sum_b)
    denom = float(np.sqrt((pa * pa).sum() * (pb * pb).sum()))
    cosine = float((pa * pb).sum() / denom) if denom > 1e-9 else 0.0
    ink_factor = 1.0 - np.exp(-min(sum_a, sum_b) / max(20.0, wa * 0.15))
    width_frac = (a_c1 - a_c0) / max(wa, 1)
    return (0.65 * f1 + 0.35 * cosine) * ink_factor * (width_frac ** 0.05)


def _scaled_gray(img: Image.Image, scale: float) -> Image.Image:
    if scale >= 0.999:
        return img.convert("L")
    return img.convert("L").resize(
        (max(1, round(img.width * scale)),
         max(1, round(img.height * scale))), Image.LANCZOS)


_MEDIUM_CACHE: dict = {}


def _medium_gray(img: Image.Image, target_width: int,
                 angle: float) -> Image.Image:
    key = (id(img), img.size, target_width, round(angle, 3))
    cached = _MEDIUM_CACHE.get(key)
    if cached is None:
        if len(_MEDIUM_CACHE) > 48:
            _MEDIUM_CACHE.clear()
        scale = min(1.0, target_width / max(img.width, 1))
        cached = _scaled_gray(img, scale)
        if abs(angle) > 0.01:
            cached = cached.rotate(angle, resample=Image.BILINEAR,
                                   fillcolor=255)
        _MEDIUM_CACHE[key] = cached
    return cached


def _refine_candidate(top: Image.Image, bottom: Image.Image,
                      dy_est: float, dx_est: float, angle: float,
                      target_width: int, window: int
                      ) -> tuple[float, float, float]:
    """Haluskan satu kandidat (dy, dx, sudut) pada lebar kerja tertentu.

    Mengembalikan (skor robust, dy, dx) dalam piksel asli. Potongan bawah
    diputar utuh dulu (bukan stripnya) supaya pusat rotasinya sama dengan
    rotasi resolusi penuh nanti, lalu strip sambungan dicari di jendela
    kecil di sekitar perkiraan.
    """
    scale = min(1.0, target_width / max(top.width, 1))
    top_m = _medium_gray(top, target_width, 0.0)
    bottom_m = _medium_gray(bottom, target_width, angle)
    ha_m, hb_m = top_m.height, bottom_m.height
    overlap_m = ha_m - dy_est * scale
    strip_h = int(min(max(overlap_m + 2 * window * scale + 40, 160),
                      ha_m, hb_m, 600))
    a_y0 = int(np.clip(round(dy_est * scale + overlap_m / 2 - strip_h / 2),
                       0, max(0, ha_m - strip_h)))
    b_y0 = int(np.clip(round(overlap_m / 2 - strip_h / 2),
                       0, max(0, hb_m - strip_h)))
    a = _ink_weights(np.asarray(
        top_m.crop((0, a_y0, top_m.width, a_y0 + strip_h))))
    b = _ink_weights(np.asarray(
        bottom_m.crop((0, b_y0, bottom_m.width, b_y0 + strip_h))))
    win = int(np.ceil(window * scale)) + 2
    dy_c = dy_est * scale + b_y0 - a_y0
    dys = np.arange(int(round(dy_c)) - win, int(round(dy_c)) + win + 1)
    dxs = np.arange(int(round(dx_est * scale)) - win,
                    int(round(dx_est * scale)) + win + 1)
    dy_s, dx_s, _ = _best_translation(a, b, dys, dxs)
    robust, best_dy, best_dx = -1.0, dy_s, dx_s
    for cand_dy in range(dy_s - 2, dy_s + 3):
        for cand_dx in range(dx_s - 2, dx_s + 3):
            cand = _robust_score(a, b, cand_dy, cand_dx)
            if cand > robust:
                robust, best_dy, best_dx = cand, cand_dy, cand_dx
    return robust, (a_y0 - b_y0 + best_dy) / scale, best_dx / scale


def _pixel_refine(top: Image.Image, bottom: Image.Image,
                  dy_est: float, dx_est: float,
                  angle: float) -> tuple[float, float, float]:
    """Tepatkan dy/dx sampai piksel asli di strip tengah sambungan.

    Tahap berskala bisa meleset 1 piksel asli karena pembulatan, dan
    1 piksel saja cukup membuat garis tabel terlihat dobel tipis.
    """
    bottom_r = bottom
    if abs(angle) > 0.03:
        bottom_r = bottom.convert("RGB").rotate(
            angle, resample=Image.BICUBIC, fillcolor="white")
    ha, hb = top.height, bottom_r.height
    overlap = ha - dy_est
    strip_h = int(min(460, ha, hb))
    a_y0 = int(np.clip(round(dy_est + overlap / 2 - strip_h / 2),
                       0, max(0, ha - strip_h)))
    b_y0 = int(np.clip(round(overlap / 2 - strip_h / 2),
                       0, max(0, hb - strip_h)))
    crop_w = min(top.width, bottom_r.width, 1700)
    x0 = max(0, (top.width - crop_w) // 2)
    a = _ink_weights(np.asarray(top.convert("L").crop(
        (x0, a_y0, x0 + crop_w, a_y0 + strip_h))))
    b = _ink_weights(np.asarray(bottom_r.convert("L").crop(
        (x0, b_y0, x0 + crop_w, b_y0 + strip_h))))
    best = (-1.0, dy_est, dx_est)
    for ddy in range(-4, 5):
        for ddx in range(-4, 5):
            dy_c = int(round(dy_est)) + ddy
            dx_c = int(round(dx_est)) + ddx
            robust = _robust_score(a, b, dy_c + b_y0 - a_y0, dx_c)
            if robust > best[0]:
                best = (robust, float(dy_c), float(dx_c))
    return best


def detect_alignment(top: Image.Image, bottom: Image.Image,
                     min_overlap_ratio: float = 0.04,
                     max_overlap_ratio: float = 0.96) -> Alignment:
    """Cari overlap, geser mendatar, dan koreksi rotasi potongan bawah.

    Dokumen yang diletakkan ulang di kaca scanner hampir selalu miring
    sedikit (0,5-1,5 derajat). Tanpa koreksi rotasi, sambungan hanya pas
    di tengah dan dobel/berbayang di tepi. Selain itu dokumen tabel
    berkolom berulang menipu pencarian satu kandidat terbaik (alias
    geser satu kolom). Karena itu tahap kasar mengumpulkan banyak
    kandidat dari berbagai sudut, lalu kandidat dinilai ulang dengan
    skor robust pada resolusi lebih tinggi sebelum pemenang dipilih.
    Semua tahap memakai gambar kecil + FFT, tetap ringan (<15 detik).

    Overlap boleh sampai 96% tinggi potongan: dokumen F4 hanya 33 mm
    lebih panjang dari kaca A4, jadi dua scan yang benar justru
    tumpang tindih sekitar 90%. Batas lama 65% memaksa sambungan ke
    posisi yang salah dan hasilnya dobel di tengah.
    """
    width = top.width
    ha, hb = top.height, bottom.height
    min_ov = max(16, int(min(ha, hb) * min_overlap_ratio))
    max_ov = max(min_ov + 1, int(min(ha, hb) * max_overlap_ratio))
    max_shift = int(width * 0.25)

    # Tahap kasar: banyak sudut x beberapa puncak per sudut.
    coarse_w = min(420, width)
    scale = coarse_w / width
    top_c = _scaled_gray(top, scale)
    bottom_c = _scaled_gray(bottom, scale)
    a = _ink_weights(np.asarray(top_c))
    dy_lo = int(np.floor((ha - max_ov) * scale))
    dy_hi = int(np.ceil((ha - min_ov) * scale))
    dx_lim = int(np.ceil(max_shift * scale))
    dys = np.arange(dy_lo, dy_hi + 1)
    dxs = np.arange(-dx_lim, dx_lim + 1)
    hypotheses: list[tuple[float, float, float, float]] = []
    for angle in np.arange(-2.0, 2.001, 0.5):
        b_img = bottom_c
        if abs(angle) > 0.01:
            b_img = bottom_c.rotate(float(angle),
                                    resample=Image.BILINEAR, fillcolor=255)
        b = _ink_weights(np.asarray(b_img))
        scores = _translation_scores(a, b, dys, dxs)
        for score, dy_s, dx_s in _peaks(scores, dys, dxs, count=4):
            hypotheses.append((score, float(angle),
                               dy_s / scale, dx_s / scale))
    hypotheses.sort(reverse=True)
    # Buang kandidat yang praktis sama, sisakan paling banyak 14.
    kept: list[tuple[float, float, float, float]] = []
    for hyp in hypotheses:
        if any(abs(hyp[1] - k[1]) <= 0.51 and abs(hyp[2] - k[2]) <= 36
               and abs(hyp[3] - k[3]) <= 36 for k in kept):
            continue
        kept.append(hyp)
        if len(kept) >= 6:
            break

    # Nilai ulang kandidat pada resolusi menengah dengan skor robust.
    refined = []
    for _score, angle, dy_est, dx_est in kept:
        robust, dy_r, dx_r = _refine_candidate(
            top, bottom, dy_est, dx_est, angle,
            target_width=min(820, width), window=56)
        refined.append((robust, angle, dy_r, dx_r))
    refined.sort(reverse=True)

    # Haluskan sudut kandidat teratas (langkah 0,125 derajat).
    finalists = []
    for _robust, angle, dy_est, dx_est in refined[:2]:
        for delta in (-0.375, -0.25, -0.125, 0.0, 0.125, 0.25, 0.375):
            cand_angle = float(np.clip(angle + delta, -2.5, 2.5))
            robust, dy_r, dx_r = _refine_candidate(
                top, bottom, dy_est, dx_est, cand_angle,
                target_width=min(820, width), window=36)
            finalists.append((robust, cand_angle, dy_r, dx_r))
    # Rotasi hanya dipilih bila benar-benar memperbaiki kecocokan;
    # sudut kecil semu membuat hasil buram karena interpolasi.
    finalists.sort(key=lambda f: f[0] - 0.03 * abs(f[1]), reverse=True)
    robust, angle, dy_est, dx_est = finalists[0]

    # Sudut pemenang dihaluskan sekali lagi (langkah 0,0625 derajat),
    # lalu dy/dx ditepatkan sampai piksel asli.
    for delta in (-0.0625, 0.0625):
        cand_angle = float(np.clip(angle + delta, -2.5, 2.5))
        cand_robust, cand_dy, cand_dx = _refine_candidate(
            top, bottom, dy_est, dx_est, cand_angle,
            target_width=min(820, width), window=24)
        if cand_robust > robust + 0.002:
            robust, angle, dy_est, dx_est = (cand_robust, cand_angle,
                                             cand_dy, cand_dx)
    if abs(angle) < 0.09:
        angle = 0.0
    robust, dy_est, dx_est = _pixel_refine(top, bottom, dy_est, dx_est,
                                           angle)

    overlap_px = int(round(ha - dy_est))
    overlap_px = max(1, min(overlap_px, min(ha, hb) - 1))
    x_shift_px = int(round(dx_est))
    x_shift_px = max(-max_shift, min(max_shift, x_shift_px))
    return Alignment(overlap_px=overlap_px, x_shift_px=x_shift_px,
                     rotation_deg=float(angle),
                     score=max(0.0, 1.0 - robust))


def detect_overlap(top: Image.Image, bottom: Image.Image,
                   min_overlap_ratio: float = 0.04,
                   max_overlap_ratio: float = 0.96) -> tuple[int, int, float]:
    """Cari overlap + geser mendatar terbaik (tanpa info rotasi).

    Dipertahankan untuk pemanggil lama; penggabungan sebenarnya memakai
    detect_alignment supaya koreksi rotasi ikut diterapkan.
    """
    result = detect_alignment(top, bottom, min_overlap_ratio,
                              max_overlap_ratio)
    return result.overlap_px, result.x_shift_px, result.score


def stitch_images(top: Image.Image, bottom: Image.Image,
                  overlap_px: int | None = None,
                  x_shift_px: int | None = None,
                  rotation_deg: float | None = None) -> StitchResult:
    """Gabung potongan atas + bawah menjadi satu gambar.

    Bila overlap_px/x_shift_px tidak diberikan, keduanya dicari otomatis.
    Sambungan diletakkan pada baris paling kosong di tengah daerah
    tumpang tindih dan hanya dibaurkan pada pita sempit di sekitarnya.
    Membaurkan seluruh overlap (cara lama) membuat tulisan berbayang/ganda
    bila keselarasan meleset beberapa piksel atau kecerahan dua scan beda;
    dengan pita sempit, hampir seluruh hasil berasal dari satu potongan
    yang tajam dan bayangan hanya mungkin muncul di pita itu.
    """
    top = top.convert("RGB")
    bottom = bottom.convert("RGB")
    score = 0.0
    if overlap_px is None or x_shift_px is None:
        align = detect_alignment(top, bottom)
        score = align.score
        if overlap_px is None:
            overlap_px = align.overlap_px
        if x_shift_px is None:
            x_shift_px = align.x_shift_px
        if rotation_deg is None:
            rotation_deg = align.rotation_deg

    overlap_px = max(0, min(int(overlap_px), min(top.height, bottom.height)))
    x_shift_px = int(x_shift_px)
    rotation_deg = float(rotation_deg or 0.0)
    if abs(rotation_deg) > 0.03:
        # Luruskan potongan bawah terhadap potongan atas sebelum digabung;
        # tanpa ini sambungan dobel di tepi walau pas di tengah.
        bottom = bottom.rotate(rotation_deg, resample=Image.BICUBIC,
                               fillcolor="white")

    # Kanvas harus memuat kedua potongan utuh: header potongan atas dan
    # tepi potongan bawah tidak boleh kepotong oleh ukuran kanvas.
    top_x = max(0, -x_shift_px)
    bottom_x = top_x + x_shift_px
    width = max(top_x + top.width, bottom_x + bottom.width)
    height = max(top.height,
                 top.height - overlap_px + bottom.height)

    canvas = Image.new("RGB", (width, height), "white")
    canvas.paste(top, (top_x, 0))

    if overlap_px > 0:
        top_overlap = np.asarray(
            canvas.crop((bottom_x, top.height - overlap_px,
                         bottom_x + bottom.width, top.height)),
            dtype=np.float32)
        bottom_overlap = np.asarray(
            bottom.crop((0, 0, bottom.width, overlap_px)), dtype=np.float32)

        # Samakan kecerahan latar potongan bawah dengan potongan atas
        # (persentil terang daerah overlap), dibatasi +-6% supaya isi
        # dokumen tidak berubah warna secara mencolok.
        bg_top = np.percentile(top_overlap, 90)
        bg_bottom = np.percentile(bottom_overlap, 90)
        gain = 1.0
        if bg_bottom > 32:
            gain = float(np.clip(bg_top / bg_bottom, 0.94, 1.06))
        if abs(gain - 1.0) > 0.005:
            bottom = Image.fromarray(np.clip(
                np.asarray(bottom, dtype=np.float32) * gain,
                0, 255).astype(np.uint8))
            bottom_overlap = np.clip(bottom_overlap * gain, 0, 255)

        # Pilih baris sambungan paling kosong di separuh tengah overlap,
        # supaya garis sambungan jatuh di celah antarbaris/antar tabel.
        band = int(min(64, overlap_px, max(10, overlap_px * 0.08)))
        darkness = ((255.0 - top_overlap[::1, ::4].mean(axis=2))
                    + (255.0 - bottom_overlap[::1, ::4].mean(axis=2)))
        row_ink = darkness.mean(axis=1)
        # Rata-rata bergerak selebar pita baur: sambungan terbaik adalah
        # pita dengan tinta paling sedikit, bukan satu baris kosong sesaat.
        csum = np.concatenate(([0.0], np.cumsum(row_ink)))
        lo = min(overlap_px // 4, overlap_px - band)
        hi = max(lo + 1, overlap_px - overlap_px // 4 - band + 1)
        hi = min(hi, overlap_px - band + 1)
        starts = np.arange(lo, hi)
        band_ink = csum[starts + band] - csum[starts]
        seam = int(starts[int(np.argmin(band_ink))]) + band // 2

        rows = np.arange(overlap_px, dtype=np.float32)
        weights = np.clip((rows - (seam - band / 2)) / band,
                          0.0, 1.0)[:, None, None]
        blended = (top_overlap * (1.0 - weights) + bottom_overlap * weights)
        canvas.paste(Image.fromarray(
            np.clip(blended, 0, 255).astype(np.uint8)),
            (bottom_x, top.height - overlap_px))
        canvas.paste(bottom.crop((0, overlap_px, bottom.width, bottom.height)),
                     (bottom_x, top.height))
    else:
        canvas.paste(bottom, (bottom_x, top.height))

    return StitchResult(image=canvas, overlap_px=overlap_px,
                        x_shift_px=x_shift_px, score=score,
                        rotation_deg=rotation_deg)


def f4_size_mm(width: int, height: int) -> tuple[float, float]:
    """Ukuran F4 (mm) mengikuti orientasi gambar.

    Gambar lebih lebar daripada tinggi memakai F4 landscape
    (330 x 215 mm); gambar portrait/persegi memakai F4 portrait
    (215 x 330 mm). Tanpa ini dokumen landscape hasil Smart Scan F4
    tersimpan kecil di tengah kanvas portrait.
    """
    if width > height:
        return (F4_MM[1], F4_MM[0])
    return F4_MM


def fit_to_f4(img: Image.Image, dpi: int = 300) -> Image.Image:
    """Letakkan gambar di kanvas putih tepat seukuran F4 pada DPI tertentu.

    Orientasi kanvas mengikuti gambar (landscape/portrait). Gambar
    diskalakan proporsional (tidak ditarik/stretch) lalu diletakkan
    di tengah; sisa ruang menjadi margin putih.
    """
    size_mm = f4_size_mm(img.width, img.height)
    target_w = round(size_mm[0] / 25.4 * dpi)
    target_h = round(size_mm[1] / 25.4 * dpi)
    fitted = ImageOps.contain(img.convert("RGB"), (target_w, target_h),
                              Image.LANCZOS)
    canvas = Image.new("RGB", (target_w, target_h), "white")
    canvas.paste(fitted, ((target_w - fitted.width) // 2,
                          (target_h - fitted.height) // 2))
    return canvas


SAVE_FORMATS = {"PDF": ".pdf", "JPG": ".jpg", "PNG": ".png"}


def resolve_save_path(path: str | Path, fmt: str | None = None) -> Path:
    """Tentukan nama file akhir dari pilihan format pengguna.

    Format pilihan selalu menang: nama tanpa ekstensi diberi ekstensi
    format itu, dan ekstensi lain diganti. Tanpa format eksplisit,
    ekstensi nama file yang dipakai (bawaan PDF bila tidak ada).
    Dialog simpan bawaan Tkinter tidak mengembalikan jenis file yang
    dipilih dan selalu menempelkan defaultextension, sehingga memilih
    JPG/PNG di dialog lama tetap menghasilkan file .pdf.
    """
    path = Path(path)
    if fmt:
        ext = SAVE_FORMATS[fmt.upper().lstrip(".")]
        return path.with_suffix(ext)
    if path.suffix.lower() in (".jpg", ".jpeg", ".png", ".pdf"):
        return path
    return path.with_suffix(".pdf")


def save_image(img: Image.Image, path: str | Path, dpi: int = 300,
               as_f4: bool = True, fmt: str | None = None) -> Path:
    """Simpan gambar sebagai JPG/PNG/PDF. PDF memakai ukuran halaman F4."""
    path = resolve_save_path(path, fmt)
    suffix = path.suffix.lower()
    out = fit_to_f4(img, dpi) if as_f4 else img.convert("RGB")
    if suffix in (".jpg", ".jpeg"):
        out.save(path, "JPEG", quality=92, dpi=(dpi, dpi))
    elif suffix == ".png":
        out.save(path, "PNG", dpi=(dpi, dpi))
    elif suffix == ".pdf":
        out.save(path, "PDF", resolution=float(dpi))
    else:
        raise ValueError(f"Format tidak didukung: {suffix or '(tanpa ekstensi)'}")
    return path


@dataclass
class QueuedPage:
    """Satu halaman antrean: file JPEG temp + metadata/thumbnail kecil."""
    path: Path
    width: int
    height: int
    thumb: Image.Image


def _jpeg_bytes(item) -> tuple[bytes, int, int]:
    """Ambil bytes JPEG + ukuran satu halaman (dari temp atau gambar)."""
    if isinstance(item, QueuedPage):
        return item.path.read_bytes(), item.width, item.height
    if isinstance(item, (str, Path)):
        data = Path(item).read_bytes()
        with Image.open(io.BytesIO(data)) as im:
            return data, im.width, im.height
    buf = io.BytesIO()
    item.convert("RGB").save(buf, "JPEG", quality=92)
    return buf.getvalue(), item.width, item.height


def save_multipage_pdf(images, path, dpi: int = 300):
    """Simpan banyak halaman jadi satu PDF F4, dibaca satu per satu.

    JPEG halaman temp ditanam langsung ke PDF (tanpa decode semua halaman
    ke memori), dipasang proporsional di tengah halaman F4 tanpa stretch.
    Orientasi tiap halaman mengikuti gambarnya (landscape/portrait).
    """
    path = Path(path)
    items = list(images)
    if not items:
        raise ValueError("Belum ada halaman di antrean.")
    offsets: list[int] = []
    with open(path, "wb") as fh:
        def write_obj(num: int, body: bytes) -> None:
            while len(offsets) < num:
                offsets.append(0)
            offsets[num - 1] = fh.tell()
            fh.write(f"{num} 0 obj\n".encode()); fh.write(body); fh.write(b"\nendobj\n")
        fh.write(b"%PDF-1.4\n")
        # Objek: 1 katalog, 2 pages, lalu per halaman: page, content, image.
        kids = " ".join(f"{3 + i * 3} 0 R" for i in range(len(items)))
        write_obj(1, b"<< /Type /Catalog /Pages 2 0 R >>")
        write_obj(2, f"<< /Type /Pages /Kids [{kids}] /Count {len(items)} >>".encode())
        for i, item in enumerate(items):
            data, iw, ih = _jpeg_bytes(item)  # satu halaman saja di memori
            size_mm = f4_size_mm(iw, ih)
            page_w = size_mm[0] / 25.4 * 72
            page_h = size_mm[1] / 25.4 * 72
            scale = min(page_w / iw, page_h / ih)
            w, h = iw * scale, ih * scale
            x, y = (page_w - w) / 2, (page_h - h) / 2
            page_obj, content_obj, image_obj = 3 + i * 3, 4 + i * 3, 5 + i * 3
            write_obj(page_obj, (
                f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {page_w:.2f} {page_h:.2f}] "
                f"/Resources << /XObject << /Im{i} {image_obj} 0 R >> >> "
                f"/Contents {content_obj} 0 R >>").encode())
            content = f"q {w:.2f} 0 0 {h:.2f} {x:.2f} {y:.2f} cm /Im{i} Do Q".encode()
            write_obj(content_obj, b"<< /Length " + str(len(content)).encode() + b" >>\nstream\n" + content + b"\nendstream")
            write_obj(image_obj, (
                f"<< /Type /XObject /Subtype /Image /Width {iw} /Height {ih} "
                f"/ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode "
                f"/Length {len(data)} >>\nstream\n").encode() + data + b"\nendstream")
            del data
        xref = fh.tell()
        total = 2 + len(items) * 3
        fh.write(f"xref\n0 {total + 1}\n".encode())
        fh.write(b"0000000000 65535 f \n")
        for off in offsets:
            fh.write(f"{off:010d} 00000 n \n".encode())
        fh.write(f"trailer\n<< /Size {total + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return path


def auto_crop_white(img: Image.Image, threshold: int = 245,
                    margin: int = 12) -> Image.Image:
    """Potong margin putih kosong di sekeliling isi dokumen."""
    gray = np.asarray(img.convert("L"))
    mask = gray < threshold
    if not mask.any():
        return img
    rows = np.where(mask.any(axis=1))[0]
    cols = np.where(mask.any(axis=0))[0]
    top = max(0, int(rows[0]) - margin)
    bottom = min(img.height, int(rows[-1]) + margin + 1)
    left = max(0, int(cols[0]) - margin)
    right = min(img.width, int(cols[-1]) + margin + 1)
    return img.crop((left, top, right, bottom))


# ---------------------------------------------------------------------------
# Scanner (SANE / scanimage) dan OCR (tesseract)
# ---------------------------------------------------------------------------

@dataclass
class Scanner:
    device: str
    description: str


def find_scanners(timeout: int = 30) -> list[Scanner]:
    """Deteksi scanner lewat `scanimage -L`. Kosong bila tidak ada/gagal."""
    exe = shutil.which("scanimage")
    if not exe:
        return []
    try:
        proc = subprocess.run([exe, "-L"], capture_output=True, text=True,
                              timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return []
    scanners: list[Scanner] = []
    for line in (proc.stdout or "").splitlines():
        match = re.match(r"device `([^']+)' is a (.+)", line.strip())
        if match:
            scanners.append(Scanner(device=match.group(1),
                                    description=match.group(2).strip()))
    return scanners


def scan_page(device: str, mode: str = "Color", dpi: int = 300,
              timeout: int = 300, progress=None) -> Image.Image:
    """Scan satu halaman A4 dari scanner. Melempar RuntimeError bila gagal."""
    exe = shutil.which("scanimage")
    if not exe:
        raise RuntimeError(
            "Perintah scanimage tidak ditemukan. Pasang paket sane-utils "
            "dulu (lihat README), atau pakai tombol Buka Gambar.")
    cmd = [exe]
    if device:
        cmd += ["-d", device]
    cmd += [
        "--progress",
        "--format=png",
        f"--mode={mode}",
        f"--resolution={dpi}",
        f"-x {A4_MM[0]:.0f}",
        f"-y {A4_MM[1]:.0f}",
    ]
    # scanimage menerima "-x 210" sebagai dua argumen terpisah.
    flat_cmd: list[str] = []
    for part in cmd:
        flat_cmd.extend(part.split(" ") if part.startswith("-x ")
                        or part.startswith("-y ") else [part])
    import re, time
    try:
        proc = subprocess.Popen(flat_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        out_chunks=[]; err_chunks=[]
        def read_out():
            while True:
                chunk=proc.stdout.read(65536)
                if not chunk: break
                out_chunks.append(chunk)
        def read_err():
            buf=b""
            while True:
                chunk=proc.stderr.read(1024)
                if not chunk: break
                err_chunks.append(chunk); buf+=chunk
                for m in re.finditer(rb"Progress:\s*(\d+(?:\.\d+)?)%", buf):
                    if progress:
                        try: progress(min(100.0, float(m.group(1))))
                        except Exception: pass
                buf=buf[-200:]
        import threading as _th
        t1=_th.Thread(target=read_out,daemon=True); t2=_th.Thread(target=read_err,daemon=True)
        t1.start(); t2.start()
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.kill(); proc.wait()
            raise RuntimeError("Scan terlalu lama dan dihentikan. Periksa kabel USB dan coba lagi.")
        t1.join(5); t2.join(5)
        stdout=b"".join(out_chunks); stderr=b"".join(err_chunks)
    except OSError as exc:
        raise RuntimeError(f"Tidak bisa menjalankan scanimage: {exc}") from exc
    if proc.returncode != 0 or not stdout:
        detail = stderr.decode("utf-8", "replace").strip()
        raise RuntimeError(
            "Scanner gagal memindai. Pastikan scanner menyala, kabel USB "
            "terpasang, dan perangkat USB sudah diizinkan ke Linux di "
            "pengaturan Chromebook." + (f"\n\nDetail: {detail}" if detail else ""))
    return Image.open(io.BytesIO(stdout)).convert("RGB")


def _flatten_background(img: Image.Image) -> Image.Image:
    """Ratakan bayangan latar (lipatan kertas, tepi scanner) mode Dokumen.

    Latar diperkirakan dari gambar yang dikecilkan lalu dimedian besar,
    kemudian gambar diterangkan sebanding latarnya (dibatasi 15% supaya
    goresan huruf tipis tidak ikut pudar). Tinta hitam tetap hitam.
    """
    w, h = img.size
    if min(w, h) < 200:
        return img
    small = img.convert("L").resize((max(1, w // 16), max(1, h // 16)),
                                     Image.BOX)
    small = small.filter(ImageFilter.MedianFilter(15))
    bg = np.asarray(small.resize((w, h), Image.BICUBIC), dtype=np.float32)
    factor = np.clip(255.0 / np.maximum(bg, 1.0), 1.0, 1.15)
    arr = np.asarray(img, dtype=np.float32) * factor[:, :, None]
    return Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))


def _clean_document_artifacts(img: Image.Image) -> Image.Image:
    """Hapus bintik hitam terisolasi dan kotoran tepi hasil scan.

    Komponen tinta dicari dengan run-length labeling. Yang dihapus hanya
    komponen kecil yang jauh dari tinta lain (bintik debu), komponen
    agak besar di dekat tepi, dan garis tipis miring di tepi (bekas
    tepi kertas/scanner). Titik pada angka (3.770.600), titik huruf i,
    dan garis tabel selamat karena berdekatan/terhubung dengan tinta
    lain. Jalur tepi terluar diputihkan bila isinya nyaris kosong.
    """
    arr = np.asarray(img).copy()
    gray = np.asarray(img.convert("L"))
    h, w = gray.shape
    if min(w, h) < 100:
        return img
    scale = min(w, h) / 2500.0
    mask = gray < 190

    # --- run-length labeling (8-konektivitas antar baris) ---
    parent: list[int] = []

    def find(a: int) -> int:
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    runs: list[tuple[int, int, int]] = []
    prev: list[tuple[int, int, int]] = []
    for y in range(h):
        d = np.diff(np.concatenate(([0], mask[y].view(np.int8), [0])))
        cur: list[tuple[int, int, int]] = []
        j = 0
        for x0, x1 in zip(np.flatnonzero(d == 1), np.flatnonzero(d == -1)):
            rid = len(parent)
            parent.append(rid)
            runs.append((y, int(x0), int(x1)))
            while j < len(prev) and prev[j][2] < x0 - 1:
                j += 1
            k = j
            while k < len(prev) and prev[k][1] <= x1:
                ra, rb = find(rid), find(prev[k][0])
                if ra != rb:
                    parent[rb] = ra
                k += 1
            cur.append((rid, int(x0), int(x1)))
        prev = cur
    if not runs:
        return img
    roots = np.array([find(i) for i in range(len(runs))])
    _, inv = np.unique(roots, return_inverse=True)
    n = int(inv.max()) + 1
    area = np.zeros(n, dtype=np.int64)
    bx0 = np.full(n, w); bx1 = np.zeros(n, dtype=np.int64)
    by0 = np.full(n, h); by1 = np.zeros(n, dtype=np.int64)
    for (y, x0, x1), c in zip(runs, inv):
        area[c] += x1 - x0
        if x0 < bx0[c]: bx0[c] = x0
        if x1 > bx1[c]: bx1[c] = x1
        if y < by0[c]: by0[c] = y
        if y + 1 > by1[c]: by1[c] = y + 1

    # Tinta lain di sekitar komponen (kotak diperluas R piksel).
    integ = np.zeros((h + 1, w + 1), dtype=np.int64)
    integ[1:, 1:] = np.cumsum(np.cumsum(mask, 0), 1)
    radius = max(8, round(24 * scale))
    other_limit = max(8.0, 20 * scale * scale)
    remove = np.zeros(n, dtype=bool)
    thin_boxes: list[tuple[int, int, int, int]] = []
    for c in range(n):
        bw, bh = bx1[c] - bx0[c], by1[c] - by0[c]
        near_edge = (bx0[c] < 0.10 * w or bx1[c] > 0.90 * w
                     or by0[c] < 0.10 * h or by1[c] > 0.90 * h)
        small = area[c] <= 70 * scale * scale and bw <= 22 * scale and bh <= 22 * scale
        edge_blob = (near_edge and area[c] <= 220 * scale * scale
                     and bw <= 26 * scale and bh <= 26 * scale)
        thin_line = (near_edge and area[c] <= 3000 * scale * scale
                     and ((bw >= 80 * scale and bh >= 40 * scale
                           and area[c] <= 0.035 * bw * bh)
                          # Segmen garis miring tepi yang terpecah
                          # pemutihan latar: memanjang, isi jarang.
                          or (bw >= 30 * scale and bh >= 18 * scale
                              and area[c] <= 250 * scale * scale
                              and area[c] <= 0.13 * bw * bh)))
        if not (small or edge_blob or thin_line):
            continue
        ya, yb = max(0, by0[c] - radius), min(h, by1[c] + radius)
        xa, xb = max(0, bx0[c] - radius), min(w, bx1[c] + radius)
        around = (integ[yb, xb] - integ[ya, xb]
                  - integ[yb, xa] + integ[ya, xa]) - area[c]
        # Garis tipis tepi kotak pembatasnya besar, jadi wajar ada
        # beberapa bintik lain di dalamnya; batasnya dilonggarkan.
        limit = max(other_limit, 1.5 * area[c]) if thin_line else other_limit
        if around <= limit:
            remove[c] = True
            if thin_line:
                thin_boxes.append((int(bx0[c]), int(by0[c]),
                                   int(bx1[c]), int(by1[c])))

    if remove.any():
        kill = np.zeros((h, w), dtype=bool)
        for (y, x0, x1), c in zip(runs, inv):
            if remove[c]:
                kill[y, x0:x1] = True
        # Lebarkan 5 piksel untuk menghapus halo abu-abu bintik/garis
        # tepi, yang kalau tidak akan menghitam lagi saat dipertajam.
        dil = kill.copy()
        for dy in range(-5, 6):
            for dx in range(-5, 6):
                dil |= np.roll(np.roll(kill, dy, 0), dx, 1)
        arr[dil] = 255
        # Halo abu-abu garis tepi memanjang jauh dari inti gelapnya dan
        # menghitam lagi saat dipertajam; putihkan abu-abu di sekitar
        # garis tipis yang terdeteksi (tinta hitam asli <170 selamat).
        pad = round(150 * scale)
        for x0, y0, x1, y1 in thin_boxes:
            ya, yb = max(0, y0 - pad), min(h, y1 + pad)
            xa, xb = max(0, x0 - pad), min(w, x1 + pad)
            region = arr[ya:yb, xa:xb]
            region[gray[ya:yb, xa:xb] >= 170] = 255

    # Jalur tepi terluar: putihkan bila nyaris kosong (kotoran tepi
    # scanner), jangan sentuh bila isi dokumen memang sampai tepi.
    frame = max(2, round(min(w, h) * 0.008))
    strips = [(slice(0, frame), slice(None)), (slice(h - frame, h), slice(None)),
              (slice(None), slice(0, frame)), (slice(None), slice(w - frame, w))]
    for ys, xs in strips:
        if mask[ys, xs].mean() < 0.02:
            arr[ys, xs] = 255
    return Image.fromarray(arr)

def enhance_image(img: Image.Image, jenis: str = "Dokumen") -> Image.Image:
    """Perjelas hasil scan menurut jenis: Dokumen, Foto, atau Otomatis."""
    if jenis == "Otomatis":
        small = img.convert("RGB").resize((80, 80))
        px = list(small.getdata())
        colorfulness = sum(max(c)-min(c) for c in px) / max(len(px),1)
        jenis = "Foto" if colorfulness > 28 else "Dokumen"
    if jenis == "Foto":
        out = img.convert("RGB")
        out = ImageEnhance.Color(out).enhance(1.05)
        out = ImageEnhance.Contrast(out).enhance(1.04)
        out = ImageEnhance.Sharpness(out).enhance(1.35)
        return out.filter(ImageFilter.UnsharpMask(radius=2, percent=60, threshold=3))
    out = _flatten_background(
        img.convert("RGB").filter(ImageFilter.MedianFilter(size=3)))
    # Putihkan latar dengan titik putih adaptif: latar scan sering abu-abu
    # (200-235), jadi ambangnya mengikuti kecerahan latar gambar ini
    # sendiri, bukan angka tetap. Dibatasi supaya cap/tanda samar dan
    # gradasi kertas tidak ikut hilang.
    gray = np.asarray(out.convert("L"))
    background = float(np.percentile(gray, 90))
    white_point = int(np.clip(background - 14, 198, 242))
    lut = [255 if i >= white_point else int(i * 255 / white_point)
           for i in range(256)]
    out = out.point(lut * 3)
    out = _clean_document_artifacts(out)
    out = ImageEnhance.Contrast(out).enhance(1.08)
    out = ImageEnhance.Sharpness(out).enhance(1.5)
    out = out.filter(ImageFilter.UnsharpMask(radius=2, percent=80, threshold=3))
    return out


def ocr_image(img: Image.Image, lang: str = "ind+eng") -> str:
    """OCR dengan tesseract bila tersedia. Melempar RuntimeError bila tidak."""
    exe = shutil.which("tesseract")
    if not exe:
        raise RuntimeError(
            "Tesseract belum terpasang, jadi OCR belum bisa dipakai. "
            "Pasang paket tesseract-ocr (lihat README).")
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
        tmp_path = tmp.name
        img.convert("RGB").save(tmp_path)
    try:
        proc = subprocess.run([exe, tmp_path, "stdout", "-l", lang],
                              capture_output=True, text=True, timeout=300)
        if proc.returncode != 0 and lang != "eng":
            # Bahasa Indonesia mungkin belum terpasang; coba Inggris saja.
            proc = subprocess.run([exe, tmp_path, "stdout", "-l", "eng"],
                                  capture_output=True, text=True, timeout=300)
        if proc.returncode != 0:
            raise RuntimeError("OCR gagal: " + (proc.stderr or "").strip())
        return proc.stdout.strip()
    finally:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass


def make_demo_document(width: int = 900, height: int = 1400) -> Image.Image:
    """Buat dokumen contoh F4 untuk mode demo/uji tanpa scanner."""
    img = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(img)
    draw.rectangle([30, 30, width - 30, height - 30], outline=(30, 90, 200), width=4)
    draw.text((60, 60), "DOKUMEN CONTOH F4 - SCANLY", fill=(20, 40, 120))
    y = 140
    line_no = 1
    rng = np.random.default_rng(7)
    while y < height - 90:
        # Baris-baris menyerupai tulisan dengan panjang acak.
        x = 60
        while x < width - 140:
            word_w = int(rng.integers(40, 130))
            draw.rectangle([x, y, min(x + word_w, width - 60), y + 14],
                           fill=(40, 40, 40))
            x += word_w + 22
        draw.text((width - 110, y), str(line_no), fill=(180, 40, 40))
        y += 46
        line_no += 1
        if line_no % 8 == 0:
            y += 30  # jarak antarparagraf
    return img


def split_for_demo(doc: Image.Image, overlap: int = 260) -> tuple[Image.Image, Image.Image]:
    """Potong dokumen contoh menjadi potongan atas/bawah yang tumpang tindih."""
    cut = doc.height // 2
    top = doc.crop((0, 0, doc.width, cut + overlap // 2))
    bottom = doc.crop((0, cut - overlap // 2, doc.width, doc.height))
    return top, bottom


# ---------------------------------------------------------------------------
# Antarmuka grafis (Tkinter)
# ---------------------------------------------------------------------------

class ScanlyApp:
    def __init__(self, root: "tk.Tk") -> None:
        self.root = root
        self.root.title(f"{APP_NAME} {APP_VERSION} - Scan F4 di Chromebook")
        self.root.geometry("1180x760")
        self.root.minsize(900, 600)

        self.scanners: list[Scanner] = []
        self.top_img: Image.Image | None = None      # potongan atas F4
        self.bottom_img: Image.Image | None = None   # potongan bawah F4
        self.current: Image.Image | None = None      # gambar yang ditampilkan
        self.auto_overlap: int | None = None
        self.auto_shift: int = 0
        self._photo = None  # referensi PhotoImage agar tidak di-GC
        self.pages: list[QueuedPage] = []  # antrean: JPEG temp, bukan memori
        self._pages_tmp = Path(tempfile.mkdtemp(prefix="scanly-pages-"))
        self._page_counter = 0
        root.protocol("WM_DELETE_WINDOW", self._on_close)
        self._busy = False
        self._updating = False

        self._build_ui()
        self.set_status("Siap. Klik 'Deteksi Scanner', atau buka gambar / "
                        "buka gambar hasil scan lama.")
        # Deteksi awal di latar belakang; tidak masalah bila scanner tidak ada.
        self.root.after(300, self.detect_scanners)
        # Cek update otomatis seperti Wordly: diam-diam di latar belakang,
        # hanya mengganggu bila ada versi baru. Offline/gagal = abaikan.
        if os.environ.get("SCANLY_NO_AUTO_UPDATE") != "1":
            self.root.after(1500, lambda: self.check_for_update(auto=True))

    # -- tampilan -----------------------------------------------------------
    def _build_ui(self) -> None:
        left_outer = ttk.Frame(self.root)
        left_outer.pack(side="left", fill="y")
        left_canvas = tk.Canvas(left_outer, width=300, highlightthickness=0)
        left_scroll = ttk.Scrollbar(left_outer, orient="vertical", command=left_canvas.yview)
        left_canvas.configure(yscrollcommand=left_scroll.set)
        left_canvas.pack(side="left", fill="y", expand=True)
        left_scroll.pack(side="right", fill="y")
        left = ttk.Frame(left_canvas, padding=10)
        left_window = left_canvas.create_window((0, 0), window=left, anchor="nw")
        left.bind("<Configure>", lambda _e: left_canvas.configure(scrollregion=left_canvas.bbox("all")))
        left_canvas.bind("<Configure>", lambda e: left_canvas.itemconfigure(left_window, width=e.width))
        left_canvas.bind_all("<MouseWheel>", lambda e: left_canvas.yview_scroll(int(-e.delta/120) or (-1 if e.delta>0 else 1), "units"))
        right = ttk.Frame(self.root, padding=10)
        right.pack(side="right", fill="both", expand=True)

        ttk.Label(left, text=APP_NAME, font=("TkDefaultFont", 16, "bold")).pack(anchor="w")
        ttk.Label(left, text="Scan A4 & Smart Scan F4\nuntuk semua scanner flatbed",
                  foreground="#555555").pack(anchor="w")
        ver_row = ttk.Frame(left)
        ver_row.pack(fill="x", pady=(2, 10))
        ttk.Label(ver_row, text=f"Versi {APP_VERSION}",
                  foreground="#555555").pack(side="left")
        self.update_btn = ttk.Button(ver_row, text="Cek Update",
                                     command=lambda: self.check_for_update())
        self.update_btn.pack(side="right")

        ttk.Label(left, text="Scanner:").pack(anchor="w")
        self.scanner_var = tk.StringVar(value="(belum terdeteksi)")
        self.scanner_box = ttk.Combobox(left, textvariable=self.scanner_var,
                                        state="readonly", width=34)
        self.scanner_box.pack(fill="x", pady=(2, 4))
        ttk.Button(left, text="Deteksi Scanner",
                   command=self.detect_scanners).pack(fill="x")

        row = ttk.Frame(left)
        row.pack(fill="x", pady=(12, 0))
        ttk.Label(row, text="Mode:").pack(side="left")
        self.mode_var = tk.StringVar(value="Color")
        ttk.Combobox(row, textvariable=self.mode_var, values=MODES,
                     state="readonly", width=10).pack(side="left", padx=(4, 10))
        ttk.Label(row, text="DPI:").pack(side="left")
        self.dpi_var = tk.StringVar(value="300")
        ttk.Combobox(row, textvariable=self.dpi_var,
                     values=[str(d) for d in DPIS],
                     state="readonly", width=7).pack(side="left", padx=4)
        self.enhance_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(left, text="Perjelas hasil otomatis", variable=self.enhance_var).pack(anchor="w", pady=(8,0))
        jenis_row = ttk.Frame(left); jenis_row.pack(fill="x", pady=(6,0))
        ttk.Label(jenis_row, text="Jenis:").pack(side="left")
        self.jenis_var = tk.StringVar(value="Dokumen")
        ttk.Combobox(jenis_row, textvariable=self.jenis_var, values=["Dokumen","Foto","Otomatis"], state="readonly", width=12).pack(side="left", padx=4)

        ttk.Separator(left).pack(fill="x", pady=12)
        ttk.Label(left, text="Scan biasa (A4)", font=("TkDefaultFont", 11, "bold")).pack(anchor="w")
        ttk.Button(left, text="Preview (150 DPI)",
                   command=lambda: self.do_scan("preview")).pack(fill="x", pady=(4, 2))
        ttk.Button(left, text="Scan A4",
                   command=lambda: self.do_scan("a4")).pack(fill="x", pady=2)

        ttk.Separator(left).pack(fill="x", pady=12)
        ttk.Label(left, text="Smart Scan F4 (2x scan)",
                  font=("TkDefaultFont", 11, "bold")).pack(anchor="w")
        ttk.Label(left, text="1) Letakkan bagian ATAS dokumen F4\n"
                             "    di kaca scanner, lalu scan.\n"
                             "2) Geser dokumen, letakkan bagian\n"
                             "    BAWAH-nya (sisakan tumpang tindih\n"
                             "    sekitar 3-5 cm), lalu scan.\n"
                             "3) Klik Gabung Otomatis.",
                  foreground="#555555").pack(anchor="w", pady=(2, 6))
        self.top_btn = ttk.Button(left, text="1. Scan Bagian Atas F4",
                                  command=lambda: self.do_scan("top"))
        self.top_btn.pack(fill="x", pady=2)
        self.bottom_btn = ttk.Button(left, text="2. Scan Bagian Bawah F4",
                                     command=lambda: self.do_scan("bottom"))
        self.bottom_btn.pack(fill="x", pady=2)
        ttk.Button(left, text="3. Gabung Otomatis jadi F4",
                   command=self.merge_f4).pack(fill="x", pady=2)

        ttk.Label(left, text="Geser sambungan manual (piksel):").pack(anchor="w", pady=(8, 0))
        self.seam_var = tk.IntVar(value=0)
        seam = ttk.Scale(left, from_=-300, to=300, variable=self.seam_var,
                         command=lambda _v: self._seam_label())
        seam.pack(fill="x")
        self.seam_label = ttk.Label(left, text="0 (otomatis)")
        self.seam_label.pack(anchor="w")
        ttk.Button(left, text="Terapkan Geser Sambungan",
                   command=self.merge_f4).pack(fill="x", pady=2)

        ttk.Separator(left).pack(fill="x", pady=12)
        ttk.Label(left, text="Banyak Halaman",
                  font=("TkDefaultFont", 11, "bold")).pack(anchor="w")
        ttk.Label(left, text="Scan A4 / hasil gabung F4, lalu Tambah Halaman.\nUlangi untuk lembar berikutnya.",
                  foreground="#555555").pack(anchor="w", pady=(2, 6))
        ttk.Button(left, text="Tambah Halaman",
                   command=self.add_page).pack(fill="x", pady=2)
        self.pages_box = tk.Listbox(left, height=6, exportselection=False)
        self.pages_box.pack(fill="x", pady=(4, 2))
        self.pages_box.bind("<<ListboxSelect>>", self._page_selected)
        pg_row = ttk.Frame(left); pg_row.pack(fill="x")
        ttk.Button(pg_row, text="Naik", command=lambda: self.move_page(-1)).pack(side="left", expand=True, fill="x", padx=(0,2))
        ttk.Button(pg_row, text="Turun", command=lambda: self.move_page(1)).pack(side="left", expand=True, fill="x", padx=2)
        ttk.Button(pg_row, text="Hapus", command=self.delete_page).pack(side="left", expand=True, fill="x", padx=(2,0))
        ttk.Button(left, text="Simpan PDF Banyak Halaman...",
                   command=self.save_pages_pdf).pack(fill="x", pady=(6, 2))
        ttk.Button(left, text="Kosongkan Antrean",
                   command=self.clear_pages).pack(fill="x", pady=2)

        # Panel kanan: pratinjau + alat edit + simpan.
        tools = ttk.Frame(right)
        tools.pack(fill="x")
        ttk.Button(tools, text="Putar Kiri",
                   command=lambda: self.rotate(90)).pack(side="left", padx=2)
        ttk.Button(tools, text="Putar Kanan",
                   command=lambda: self.rotate(-90)).pack(side="left", padx=2)
        ttk.Button(tools, text="Crop Otomatis",
                   command=self.crop_auto).pack(side="left", padx=2)
        ttk.Button(tools, text="Crop Manual...",
                   command=self.crop_manual).pack(side="left", padx=2)
        ttk.Button(tools, text="Perjelas", command=self.enhance_current).pack(side="left", padx=2)
        ttk.Button(tools, text="OCR jadi Teks",
                   command=self.do_ocr).pack(side="left", padx=2)
        ttk.Button(tools, text="Simpan JPG/PNG/PDF F4...",
                   command=self.save_current).pack(side="right", padx=2)

        self.canvas = tk.Canvas(right, background="#e8e8e8",
                                highlightthickness=1, highlightbackground="#bbbbbb")
        self.canvas.pack(fill="both", expand=True, pady=(8, 6))
        self.canvas.bind("<Configure>", lambda _e: self.show_current())

        self.status_var = tk.StringVar(value="")
        ttk.Label(right, textvariable=self.status_var, wraplength=760,
                  foreground="#333333").pack(anchor="w")
        prog_row = ttk.Frame(right); prog_row.pack(fill="x", pady=(4,0))
        self.progress = ttk.Progressbar(prog_row, orient="horizontal", mode="determinate", maximum=100)
        self.progress.pack(side="left", fill="x", expand=True)
        self.progress_label = ttk.Label(prog_row, text="0%", width=6)
        self.progress_label.pack(side="left", padx=(6,0))

    def _seam_label(self) -> None:
        value = int(self.seam_var.get())
        self.seam_label.config(text="0 (otomatis)" if value == 0 else str(value))

    def set_status(self, text: str) -> None:
        self.status_var.set(text)

    def notify_done(self, title: str, message: str) -> None:
        try: self.root.bell()
        except Exception: pass
        exe = shutil.which("notify-send")
        if exe:
            try: subprocess.Popen([exe, "-a", APP_NAME, title, message])
            except Exception: pass
        self.set_status(message)

    def set_progress(self, pct: float) -> None:
        pct=max(0.0,min(100.0,pct)); self.progress["value"]=pct
        self.progress_label.config(text=f"{pct:.0f}%")

    # -- pembaruan otomatis -------------------------------------------------
    def check_for_update(self, auto: bool = False) -> None:
        """Cek versi terbaru di GitHub (latar belakang, tidak memblokir GUI).

        auto=True (saat aplikasi dibuka): diam bila offline/sudah terbaru.
        Manual (tombol Cek Update): selalu beri kabar hasilnya.
        """
        if self._updating:
            return
        if not auto:
            self.set_status("Mengecek update...")
            self.update_btn.config(state="disabled")

        def worker() -> None:
            try:
                latest = fetch_latest_version()
            except Exception as exc:  # offline/timeout: jangan ganggu
                self.root.after(0, lambda: self._update_check_failed(
                    auto, exc))
                return
            self.root.after(0, lambda: self._update_check_done(auto, latest))

        threading.Thread(target=worker, daemon=True).start()

    def _update_check_failed(self, auto: bool, exc: Exception) -> None:
        self.update_btn.config(state="normal")
        if auto:
            return  # offline saat dibuka: aplikasi jalan normal saja
        self.set_status("Tidak bisa mengecek update (offline?). "
                        "Scanly tetap bisa dipakai.")
        messagebox.showwarning(
            APP_NAME, "Tidak bisa mengecek update. Periksa koneksi "
            f"internet, lalu coba lagi.\n\n({exc})")

    def _update_check_done(self, auto: bool, latest: str) -> None:
        self.update_btn.config(state="normal")
        if not is_newer(latest):
            if not auto:
                self.set_status(f"Sudah versi terbaru ({APP_VERSION}).")
                messagebox.showinfo(
                    APP_NAME, f"Scanly sudah versi terbaru ({APP_VERSION}).")
            return
        if messagebox.askyesno(
                APP_NAME,
                f"Versi baru Scanly {latest} tersedia "
                f"(sekarang {APP_VERSION}).\n\n"
                "Unduh dan pasang sekarang? Hasil scan kamu tidak "
                "akan dihapus."):
            self._install_update(latest)
        else:
            self.set_status(f"Update {latest} tersedia; klik Cek Update "
                            "kapan pun untuk memasangnya.")

    def _install_update(self, latest: str) -> None:
        self._updating = True
        self.update_btn.config(state="disabled")
        self.set_status(f"Mengunduh update Scanly {latest}...")

        def worker() -> None:
            try:
                new_version = download_and_apply_update(
                    expected_version=latest)
            except Exception as exc:
                self.root.after(0, lambda: self._update_install_failed(exc))
                return
            self.root.after(0, lambda: self._update_installed(new_version))

        threading.Thread(target=worker, daemon=True).start()

    def _update_install_failed(self, exc: Exception) -> None:
        self._updating = False
        self.update_btn.config(state="normal")
        self.set_status("Update gagal; Scanly versi sekarang tetap jalan.")
        messagebox.showerror(
            APP_NAME, "Update gagal dipasang, aplikasi lama tetap utuh "
            f"dan bisa dipakai.\n\n({exc})")

    def _update_installed(self, new_version: str) -> None:
        self._updating = False
        self.update_btn.config(state="normal")
        self.set_status(f"Update ke versi {new_version} selesai.")
        unsaved = self.current is not None or self.top_img is not None \
            or self.bottom_img is not None
        warning = ("\n\nPerhatian: gambar yang sedang dibuka dan belum "
                   "disimpan akan hilang bila restart sekarang."
                   if unsaved else "")
        if messagebox.askyesno(
                APP_NAME,
                f"Scanly {new_version} sudah terpasang.{warning}\n\n"
                "Restart Scanly sekarang untuk memakai versi baru?"):
            self._restart()
        else:
            messagebox.showinfo(
                APP_NAME, "Versi baru akan dipakai saat Scanly "
                "dibuka berikutnya.")

    def _restart(self) -> None:
        script = installed_dir() / "scanly.py"
        if not script.exists():
            script = app_dir() / "scanly.py"
        self.root.destroy()
        os.execv(sys.executable, [sys.executable, str(script)])

    # -- pratinjau ----------------------------------------------------------
    def show_current(self) -> None:
        self.canvas.delete("all")
        if self.current is None:
            w = max(self.canvas.winfo_width(), 400)
            h = max(self.canvas.winfo_height(), 300)
            self.canvas.create_text(
                w // 2, h // 2, justify="center", fill="#666666",
                font=("TkDefaultFont", 13),
                text="Belum ada hasil scan.\n\nScan A4, Smart Scan F4, atau buka gambar.")
            return
        try:
            from PIL import ImageTk
        except Exception:
            self.canvas.create_text(self.canvas.winfo_width()//2, self.canvas.winfo_height()//2, justify="center", fill="#b00020", text="Komponen penampil gambar belum terpasang.\nJalankan lagi: bash install.sh")
            return
        w = max(self.canvas.winfo_width() - 16, 100)
        h = max(self.canvas.winfo_height() - 16, 100)
        preview = ImageOps.contain(self.current, (w, h), Image.LANCZOS)
        self._photo = ImageTk.PhotoImage(preview)
        self.canvas.create_image(w // 2 + 8, h // 2 + 8,
                                 image=self._photo, anchor="center")

    def set_current(self, img: Image.Image, status: str) -> None:
        self.current = img
        self.set_status(status)
        self.show_current()

    # -- scanner ------------------------------------------------------------
    def selected_device(self) -> str:
        idx = self.scanner_box.current()
        if 0 <= idx < len(self.scanners):
            return self.scanners[idx].device
        return ""

    def detect_scanners(self) -> None:
        def work() -> None:
            scanners = find_scanners()
            self.root.after(0, lambda: self._scanners_found(scanners))
        threading.Thread(target=work, daemon=True).start()

    def _scanners_found(self, scanners: list[Scanner]) -> None:
        self.scanners = scanners
        if scanners:
            labels = [f"{s.description} [{s.device}]" for s in scanners]
            self.scanner_box["values"] = labels
            self.scanner_box.current(0)
            self.set_status(f"Scanner terdeteksi: {scanners[0].description}. "
                            "Siap scan.")
        else:
            self.scanner_box["values"] = ["(tidak ada scanner terdeteksi)"]
            self.scanner_box.current(0)
            self.set_status(
                "Scanner belum terdeteksi. Periksa: scanner menyala, kabel USB "
                "terpasang, dan di Pengaturan Chromebook > Linux > USB, "
                "perangkat scanner sudah diizinkan ke Linux. Sementara itu, "
                "Buka Gambar tetap bisa dipakai.")

    def do_scan(self, kind: str) -> None:
        if self._busy:
            return
        device = self.selected_device()
        mode = self.mode_var.get()
        dpi = 150 if kind == "preview" else int(self.dpi_var.get())
        self._busy = True
        self.set_progress(0)
        self.set_status("Sedang memindai... jangan gerakkan dokumen.")

        def work() -> None:
            try:
                img = scan_page(device, mode=mode, dpi=dpi, progress=lambda pct: self.root.after(0, lambda p=pct: self.set_progress(p)))
                self.root.after(0, lambda: self._scan_done(kind, img, dpi))
            except Exception as exc:  # tampilkan pesan ramah ke pengguna
                self.root.after(0, lambda: self._scan_failed(str(exc)))

        threading.Thread(target=work, daemon=True).start()

    def enhance_current(self) -> None:
        if self.current is None:
            messagebox.showinfo(APP_NAME, "Belum ada hasil scan untuk diperjelas.")
            return
        self.set_current(enhance_image(self.current, self.jenis_var.get()), "Hasil diperjelas: latar diputihkan, kontras dan ketajaman dinaikkan.")

    def _scan_done(self, kind: str, img: Image.Image, dpi: int) -> None:
        if getattr(self, "enhance_var", None) is not None and self.enhance_var.get() :
            img = enhance_image(img, self.jenis_var.get())
        self._busy = False
        self.set_progress(100)
        if kind == "top":
            self.top_img = img
            self.top_btn.config(text="1. Scan Bagian Atas F4  ✓")
            self.set_current(img, "Bagian atas F4 terscan. Sekarang geser "
                                  "dokumen dan scan bagian bawahnya.")
        elif kind == "bottom":
            self.bottom_img = img
            self.bottom_btn.config(text="2. Scan Bagian Bawah F4  ✓")
            self.set_current(img, "Bagian bawah F4 terscan. Menggabungkan otomatis...")
            self.root.after(300, self.merge_f4)
        elif kind == "preview":
            self.set_current(img, f"Preview {dpi} DPI selesai. Atur posisi "
                                  "dokumen bila perlu, lalu Scan A4 / F4.")
        else:
            self.set_current(img, f"Scan A4 {dpi} DPI selesai. "
                                  "Simpan sebagai JPG/PNG/PDF bila sudah pas.")
        self.notify_done("Scanly selesai", self.status_var.get())

    def _scan_failed(self, message: str) -> None:
        self._busy = False
        self.set_progress(0)
        self.set_status("Scan gagal.")
        messagebox.showerror(APP_NAME, message)

    # -- Smart Scan F4 ------------------------------------------------------
    def merge_f4(self) -> None:
        if getattr(self, "_merging", False):
            return
        if self.top_img is None or self.bottom_img is None:
            messagebox.showinfo(
                APP_NAME,
                "Butuh dua potongan dulu: scan/buka bagian atas dan bagian "
                "bawah dokumen F4, baru klik Gabung Otomatis.")
            return
        self._merging = True
        self.set_status("Menggabungkan F4... 10%")
        self.set_progress(10)
        self.root.update_idletasks()
        try:
            align = detect_alignment(self.top_img, self.bottom_img)
            self.auto_overlap = align.overlap_px
            self.auto_shift = align.x_shift_px
            overlap = align.overlap_px + int(self.seam_var.get())
            overlap = max(0, min(overlap,
                                 min(self.top_img.height,
                                     self.bottom_img.height)))
            self.set_progress(80); self.set_status("Menggabungkan F4... 80%"); self.root.update_idletasks()
            result = stitch_images(self.top_img, self.bottom_img,
                                   overlap_px=overlap,
                                   x_shift_px=align.x_shift_px,
                                   rotation_deg=align.rotation_deg)
            # Samakan latar hasil gabungan seperti mode Dokumen, supaya
            # tidak ada sisa abu-abu/bekas sambungan di tengah halaman.
            if (getattr(self, "enhance_var", None) is not None
                    and self.enhance_var.get()
                    and self.jenis_var.get() != "Foto"):
                result.image = enhance_image(result.image, "Dokumen")
        except Exception as exc:
            self._merging = False
            self.set_progress(0)
            messagebox.showerror(APP_NAME, f"Penggabungan gagal: {exc}")
            return
        self._merging = False
        self.set_progress(100)
        self.set_current(
            result.image,
            f"F4 tergabung: {result.image.width} x {result.image.height} "
            f"piksel, tumpang tindih {result.overlap_px} piksel. Bila "
            "sambungan kurang pas, geser slider sambungan lalu klik "
            "'Terapkan Geser Sambungan'. Terakhir simpan sebagai PDF F4.")

    def demo_f4(self) -> None:
        doc = make_demo_document()
        self.top_img, self.bottom_img = split_for_demo(doc)
        self.top_btn.config(text="1. Scan Bagian Atas F4  ✓ (demo)")
        self.bottom_btn.config(text="2. Scan Bagian Bawah F4  ✓ (demo)")
        self.seam_var.set(0)
        self._seam_label()
        self.merge_f4()

    # -- buka / edit / simpan ----------------------------------------------
    def open_image(self, kind: str) -> None:
        path = filedialog.askopenfilename(
            title="Pilih gambar hasil scan",
            filetypes=[("Gambar", "*.jpg *.jpeg *.png *.bmp *.tif *.tiff"),
                       ("Semua file", "*.*")])
        if not path:
            return
        try:
            img = Image.open(path).convert("RGB")
        except Exception as exc:
            messagebox.showerror(APP_NAME, f"Tidak bisa membuka gambar: {exc}")
            return
        if kind == "top":
            self.top_img = img
            self.top_btn.config(text="1. Scan Bagian Atas F4  ✓ (file)")
            self.set_current(img, "Potongan atas F4 dibuka dari file. "
                                  "Buka/scan potongan bawahnya.")
        elif kind == "bottom":
            self.bottom_img = img
            self.bottom_btn.config(text="2. Scan Bagian Bawah F4  ✓ (file)")
            self.set_current(img, "Potongan bawah F4 dibuka dari file. "
                                  "Klik '3. Gabung Otomatis jadi F4'.")
        else:
            self.set_current(img, f"Gambar dibuka: {Path(path).name} "
                                  f"({img.width} x {img.height} piksel).")

    def _need_current(self) -> bool:
        if self.current is None:
            messagebox.showinfo(APP_NAME, "Belum ada gambar. Scan atau "
                                          "buka gambar dulu.")
            return False
        return True

    def rotate(self, angle: int) -> None:
        if self._need_current():
            self.set_current(self.current.rotate(angle, expand=True),
                             "Gambar diputar.")

    def crop_auto(self) -> None:
        if self._need_current():
            self.set_current(auto_crop_white(self.current),
                             "Margin putih kosong dipotong otomatis.")

    def crop_manual(self) -> None:
        if not self._need_current():
            return
        dialog = tk.Toplevel(self.root)
        dialog.title("Crop Manual (persen dari tiap sisi)")
        dialog.transient(self.root)
        dialog.grab_set()
        values: dict[str, tk.IntVar] = {}
        for i, (key, label) in enumerate(
                [("left", "Kiri"), ("right", "Kanan"),
                 ("top", "Atas"), ("bottom", "Bawah")]):
            ttk.Label(dialog, text=label).grid(row=i, column=0, padx=8, pady=4,
                                               sticky="w")
            var = tk.IntVar(value=0)
            values[key] = var
            ttk.Scale(dialog, from_=0, to=45, variable=var,
                      orient="horizontal", length=220).grid(row=i, column=1)
            ttk.Label(dialog, textvariable=var, width=4).grid(row=i, column=2)

        def apply() -> None:
            img = self.current
            left = int(img.width * values["left"].get() / 100)
            right = img.width - int(img.width * values["right"].get() / 100)
            top = int(img.height * values["top"].get() / 100)
            bottom = img.height - int(img.height * values["bottom"].get() / 100)
            if right - left < 20 or bottom - top < 20:
                messagebox.showwarning(APP_NAME, "Area crop terlalu kecil.",
                                       parent=dialog)
                return
            self.set_current(img.crop((left, top, right, bottom)),
                             "Crop manual diterapkan.")
            dialog.destroy()

        ttk.Button(dialog, text="Terapkan Crop", command=apply).grid(
            row=4, column=0, columnspan=3, pady=10)

    # -- Banyak Halaman -----------------------------------------------------
    def _refresh_pages(self, select: int | None = None) -> None:
        self.pages_box.delete(0, "end")
        for i, page in enumerate(self.pages, 1):
            self.pages_box.insert("end", f"Halaman {i} ({page.width}x{page.height})")
        if select is not None and self.pages:
            idx = max(0, min(select, len(self.pages) - 1))
            self.pages_box.selection_set(idx)
            self.pages_box.see(idx)

    def _selected_page(self) -> int | None:
        sel = self.pages_box.curselection()
        return sel[0] if sel else None

    def _page_selected(self, _event=None) -> None:
        idx = self._selected_page()
        if idx is not None:
            with Image.open(self.pages[idx].path) as im:
                img = im.convert("RGB")
            self.set_current(img, f"Halaman {idx + 1} dari {len(self.pages)}.")

    def add_page(self) -> None:
        if not self._need_current():
            return
        self._page_counter += 1
        tmp = self._pages_tmp / f"halaman-{self._page_counter:04d}.jpg"
        self.current.convert("RGB").save(tmp, "JPEG", quality=92)
        thumb = self.current.convert("RGB")
        thumb.thumbnail((120, 160))
        self.pages.append(QueuedPage(tmp, self.current.width,
                                     self.current.height, thumb))
        self._refresh_pages(select=len(self.pages) - 1)
        self.set_status(f"Halaman {len(self.pages)} masuk antrean. "
                        "Scan lembar berikutnya, atau Simpan PDF Banyak Halaman.")
        self.notify_done("Scanly", self.status_var.get())

    def delete_page(self) -> None:
        idx = self._selected_page()
        if idx is None:
            messagebox.showinfo(APP_NAME, "Pilih halaman yang mau dihapus dulu.")
            return
        self.pages[idx].path.unlink(missing_ok=True)
        del self.pages[idx]
        self._refresh_pages(select=idx)
        self.set_status(f"Halaman dihapus. Antrean sekarang {len(self.pages)} halaman.")

    def move_page(self, delta: int) -> None:
        idx = self._selected_page()
        if idx is None:
            messagebox.showinfo(APP_NAME, "Pilih halaman yang mau dipindah dulu.")
            return
        new = idx + delta
        if not 0 <= new < len(self.pages):
            return
        self.pages[idx], self.pages[new] = self.pages[new], self.pages[idx]
        self._refresh_pages(select=new)
        self.set_status(f"Halaman sekarang di urutan {new + 1} dari {len(self.pages)}.")

    def clear_pages(self) -> None:
        if not self.pages:
            return
        if not messagebox.askyesno(APP_NAME, f"Kosongkan antrean {len(self.pages)} halaman?"):
            return
        for page in self.pages:
            page.path.unlink(missing_ok=True)
        self.pages.clear()
        self._refresh_pages()
        self.set_status("Antrean halaman dikosongkan.")

    def save_pages_pdf(self) -> None:
        if not self.pages:
            messagebox.showinfo(APP_NAME, "Antrean masih kosong. Scan lalu klik Tambah Halaman dulu.")
            return
        path = filedialog.asksaveasfilename(
            title="Simpan PDF Banyak Halaman (ukuran F4)",
            defaultextension=".pdf",
            filetypes=[("PDF F4", "*.pdf")])
        if not path:
            return
        self.set_progress(50)
        self.set_status(f"Menyimpan {len(self.pages)} halaman ke PDF...")
        self.root.update_idletasks()
        try:
            saved = save_multipage_pdf(self.pages, path, dpi=int(self.dpi_var.get()))
        except Exception as exc:
            self.set_progress(0)
            messagebox.showerror(APP_NAME, f"Gagal menyimpan: {exc}")
            return
        self.set_progress(100)
        self.notify_done("Scanly selesai",
                         f"{len(self.pages)} halaman tersimpan sebagai PDF F4: {saved}")

    def _on_close(self) -> None:
        for page in self.pages:
            page.path.unlink(missing_ok=True)
        shutil.rmtree(self._pages_tmp, ignore_errors=True)
        self.root.destroy()

    def save_current(self) -> None:
        if not self._need_current():
            return
        # Dialog sendiri dengan pilihan format yang jelas. Dialog simpan
        # bawaan tidak memberi tahu jenis file yang dipilih pengguna dan
        # selalu menempelkan ekstensi bawaan (.pdf), jadi pilihan JPG/PNG
        # di sana tidak pernah benar-benar tersimpan sebagai JPG/PNG.
        dialog = tk.Toplevel(self.root)
        dialog.title("Simpan hasil scan (ukuran F4)")
        dialog.transient(self.root)
        dialog.grab_set()
        fmt_var = tk.StringVar(value="PDF")
        name_var = tk.StringVar(value="hasil-scan")
        folder_var = tk.StringVar(value=str(Path.home()))
        ttk.Label(dialog, text="Format:").grid(row=0, column=0, sticky="w", padx=10, pady=(10, 2))
        fmt_row = ttk.Frame(dialog)
        fmt_row.grid(row=0, column=1, sticky="w", pady=(10, 2))
        for fmt in ("PDF", "JPG", "PNG"):
            ttk.Radiobutton(fmt_row, text=fmt, value=fmt,
                            variable=fmt_var).pack(side="left", padx=4)
        ttk.Label(dialog, text="Nama file:").grid(row=1, column=0, sticky="w", padx=10, pady=2)
        ttk.Entry(dialog, textvariable=name_var, width=36).grid(
            row=1, column=1, sticky="w", pady=2)
        ttk.Label(dialog, text="Folder:").grid(row=2, column=0, sticky="w", padx=10, pady=2)
        folder_row = ttk.Frame(dialog)
        folder_row.grid(row=2, column=1, sticky="w", pady=2)
        ttk.Entry(folder_row, textvariable=folder_var, width=28).pack(side="left")
        def pilih_folder() -> None:
            chosen = filedialog.askdirectory(parent=dialog,
                                             initialdir=folder_var.get())
            if chosen:
                folder_var.set(chosen)
        ttk.Button(folder_row, text="Pilih...", command=pilih_folder).pack(
            side="left", padx=4)
        def simpan() -> None:
            name = name_var.get().strip() or "hasil-scan"
            target = resolve_save_path(Path(folder_var.get()) / name,
                                       fmt_var.get())
            if target.exists() and not messagebox.askyesno(
                    APP_NAME, f"File {target.name} sudah ada. Timpa?",
                    parent=dialog):
                return
            try:
                saved = save_image(self.current, target,
                                   dpi=int(self.dpi_var.get()), as_f4=True,
                                   fmt=fmt_var.get())
            except Exception as exc:
                messagebox.showerror(APP_NAME, f"Gagal menyimpan: {exc}",
                                     parent=dialog)
                return
            dialog.destroy()
            self.set_status(f"Tersimpan sebagai dokumen F4: {saved}")
            self.notify_done("Scanly selesai", f"Tersimpan: {saved}")
        btn_row = ttk.Frame(dialog)
        btn_row.grid(row=3, column=0, columnspan=2, pady=10)
        ttk.Button(btn_row, text="Simpan", command=simpan).pack(side="left", padx=4)
        ttk.Button(btn_row, text="Batal", command=dialog.destroy).pack(side="left", padx=4)

    def do_ocr(self) -> None:
        if not self._need_current():
            return
        self.set_status("OCR berjalan...")
        img = self.current

        def work() -> None:
            try:
                text = ocr_image(img)
                self.root.after(0, lambda: self._ocr_done(text))
            except Exception as exc:
                self.root.after(0, lambda: messagebox.showinfo(
                    APP_NAME, str(exc)))

        threading.Thread(target=work, daemon=True).start()

    def _ocr_done(self, text: str) -> None:
        self.set_status("OCR selesai.")
        window = tk.Toplevel(self.root)
        window.title("Hasil OCR - salin teksnya dari sini")
        window.geometry("640x480")
        box = tk.Text(window, wrap="word")
        box.pack(fill="both", expand=True)
        box.insert("1.0", text or "(tidak ada teks yang terbaca)")

        def save_txt() -> None:
            path = filedialog.asksaveasfilename(
                parent=window, defaultextension=".txt",
                filetypes=[("Teks", "*.txt")])
            if path:
                Path(path).write_text(box.get("1.0", "end"), encoding="utf-8")

        ttk.Button(window, text="Simpan sebagai .txt",
                   command=save_txt).pack(pady=6)


def run_self_test() -> int:
    """Uji cepat tanpa scanner: gabung demo + buka GUI sebentar lalu tutup."""
    doc = make_demo_document()
    top, bottom = split_for_demo(doc)
    result = stitch_images(top, bottom)
    print(f"demo stitch: {result.image.width}x{result.image.height} "
          f"overlap={result.overlap_px} shift={result.x_shift_px}")
    assert result.image.height == doc.height, "tinggi hasil gabung tidak sama"
    scanners = find_scanners()
    print(f"scanner terdeteksi: {len(scanners)} "
          "(0 itu wajar bila scanner tidak terhubung)")
    if tk is not None and os.environ.get("DISPLAY"):
        root = tk.Tk()
        root.withdraw()
        app = ScanlyApp(root)
        app.demo_f4()
        root.update_idletasks()
        root.update()
        assert app.current is not None
        root.destroy()
        print("GUI: terbuka, demo F4 tergabung, tidak crash tanpa scanner")
    else:
        print("GUI: dilewati (tidak ada DISPLAY/Tkinter)")
    print("SELF-TEST OK")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=APP_NAME)
    parser.add_argument("--self-test", action="store_true",
                        help="uji gabung demo + GUI tanpa scanner, lalu keluar")
    parser.add_argument("--version", action="store_true",
                        help="tampilkan versi Scanly, lalu keluar")
    parser.add_argument("--no-update-check", action="store_true",
                        help="jangan cek update otomatis saat dibuka")
    args = parser.parse_args(argv)
    if args.version:
        print(f"{APP_NAME} {APP_VERSION}")
        return 0
    if args.no_update_check:
        os.environ["SCANLY_NO_AUTO_UPDATE"] = "1"
    if args.self_test:
        return run_self_test()
    if tk is None:
        print("Tkinter belum terpasang. Jalankan ./install.sh dulu, "
              "atau pasang paket python3-tk.", file=sys.stderr)
        return 1
    # Sinkronkan ikon shortcut dengan ikon aplikasi terbaru.
    try:
        import shutil as _sh
        src = Path(__file__).resolve().parent / "scanly.png"
        dst_dir = Path.home() / ".local/share/icons/hicolor/512x512/apps"
        dst_dir.mkdir(parents=True, exist_ok=True)
        icon_name = f"scanly-{APP_VERSION}.png"
        if src.exists():
            _sh.copyfile(src, dst_dir / "scanly.png")
            _sh.copyfile(src, dst_dir / icon_name)
            desk = Path.home() / ".local/share/applications/scanly.desktop"
            if desk.exists():
                lines=[]
                for line in desk.read_text().splitlines():
                    lines.append(f"Icon={dst_dir / icon_name}" if line.startswith("Icon=") else line)
                desk.write_text("\n".join(lines)+"\n")
    except Exception:
        pass
    root = tk.Tk()
    ScanlyApp(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
