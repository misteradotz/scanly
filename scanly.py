#!/usr/bin/env python3
"""
Scanly - aplikasi scan ringan untuk Chromebook (Linux/Crostini)
dengan scanner flatbed A4 (mis. Epson L3210) dan Smart Scan F4 dua tahap.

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
from dataclasses import dataclass
from pathlib import Path

try:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
except Exception:  # pragma: no cover - Tkinter belum terpasang
    tk = None  # type: ignore

import numpy as np
from PIL import Image, ImageDraw, ImageOps

APP_NAME = "Scanly"
# Ukuran kertas F4/Folio yang umum dipakai di Indonesia: 215 x 330 mm.
F4_MM = (215.0, 330.0)
A4_MM = (210.0, 297.0)
MODES = ("Color", "Gray", "Lineart")
DPIS = (150, 200, 300, 600)


# ---------------------------------------------------------------------------
# Bagian inti: penggabungan dua potongan scan (stitching)
# ---------------------------------------------------------------------------

@dataclass
class StitchResult:
    image: Image.Image
    overlap_px: int        # tinggi area tumpang tindih yang dipakai
    x_shift_px: int        # geser horizontal potongan bawah terhadap atas
    score: float           # skor kecocokan (semakin kecil semakin cocok)


def _to_gray_array(img: Image.Image, target_width: int = 220) -> tuple[np.ndarray, float]:
    """Ubah gambar jadi array grayscale kecil untuk pencocokan cepat.

    Mengembalikan (array float32 0..255, skala) dengan skala = lebar_kecil/lebar_asli.
    """
    gray = img.convert("L")
    if gray.width > target_width:
        scale = target_width / gray.width
        gray = gray.resize((target_width, max(1, round(gray.height * scale))),
                           Image.LANCZOS)
    else:
        scale = 1.0
    return np.asarray(gray, dtype=np.float32), scale


def detect_overlap(top: Image.Image, bottom: Image.Image,
                   min_overlap_ratio: float = 0.04,
                   max_overlap_ratio: float = 0.65) -> tuple[int, int, float]:
    """Cari overlap vertikal + geser horizontal terbaik antara dua potongan.

    Potongan bawah diasumsikan diletakkan di bawah potongan atas, sehingga
    bagian atas dari potongan bawah menimpa bagian bawah potongan atas.
    Mengembalikan (overlap_px, x_shift_px, skor) dalam piksel gambar asli.
    """
    a, scale = _to_gray_array(top)
    b, _ = _to_gray_array(bottom)
    # Samakan lebar kedua array kecil.
    width = min(a.shape[1], b.shape[1])
    a = a[:, :width]
    b = b[:, :width]

    ha, hb = a.shape[0], b.shape[0]
    min_ov = max(4, int(min(ha, hb) * min_overlap_ratio))
    max_ov = max(min_ov + 1, int(min(ha, hb) * max_overlap_ratio))
    max_shift = max(2, int(width * 0.05))

    # Pakai turunan vertikal (tepi tulisan) supaya area putih kosong tidak
    # membuat semua posisi terlihat sama cocoknya.
    a_edge = np.abs(np.diff(a, axis=0, prepend=a[:1]))
    b_edge = np.abs(np.diff(b, axis=0, prepend=b[:1]))

    best = (float("inf"), min_ov, 0)
    for overlap in range(min_ov, max_ov + 1):
        top_strip = a_edge[ha - overlap:]
        top_gray = a[ha - overlap:]
        bottom_strip = b_edge[:overlap]
        bottom_gray = b[:overlap]
        for shift in range(-max_shift, max_shift + 1):
            if shift >= 0:
                t_e, b_e = top_strip[:, shift:], bottom_strip[:, :width - shift]
                t_g, b_g = top_gray[:, shift:], bottom_gray[:, :width - shift]
            else:
                t_e, b_e = top_strip[:, :width + shift], bottom_strip[:, -shift:]
                t_g, b_g = top_gray[:, :width + shift], bottom_gray[:, -shift:]
            if t_e.shape[1] < width * 0.6:
                continue
            # Skor dihitung hanya pada piksel bertinta (bukan putih kosong),
            # supaya pola baris yang berulang tidak menipu pencocokan dan
            # posisi yang benar-benar sama menang telak.
            ink = (t_g < 210) | (b_g < 210)
            if ink.sum() < 50:
                continue
            score = float(np.mean(np.abs(t_g - b_g)[ink])) \
                + 0.25 * float(np.mean(np.abs(t_e - b_e)[ink]))
            # Sedikit hukuman untuk overlap sangat kecil agar tidak memilih
            # sambungan palsu di area kosong.
            score += 2.0 * (1.0 - overlap / max_ov)
            if score < best[0]:
                best = (score, overlap, shift)

    score, overlap_small, shift_small = best
    overlap_px = int(round(overlap_small / scale))
    x_shift_px = int(round(shift_small / scale))

    # Tahap penyempurnaan: cari lagi di sekitar hasil kasar dengan tinggi
    # piksel asli (lebar saja yang dikecilkan) agar overlap tepat sampai
    # hitungan piksel, bukan meleset beberapa piksel karena pengecilan.
    def gray_width_only(img: Image.Image, target: int = 800) -> np.ndarray:
        gray = img.convert("L")
        if gray.width > target:
            gray = gray.resize((target, gray.height), Image.LANCZOS)
        return np.asarray(gray, dtype=np.float32)

    fa, fb = gray_width_only(top), gray_width_only(bottom)
    fwidth = min(fa.shape[1], fb.shape[1])
    fa, fb = fa[:, :fwidth], fb[:, :fwidth]
    width_scale = fwidth / top.width
    fa_edge = np.abs(np.diff(fa, axis=0, prepend=fa[:1]))
    fb_edge = np.abs(np.diff(fb, axis=0, prepend=fb[:1]))
    search_ov = max(4, int(3 / scale))
    search_sh = max(3, int(2 / scale))
    best_fine = (float("inf"), overlap_px, x_shift_px)
    for cand_overlap in range(max(4, overlap_px - search_ov),
                              overlap_px + search_ov + 1):
        if cand_overlap >= min(top.height, bottom.height):
            continue
        t_g = fa[top.height - cand_overlap:]
        t_e = fa_edge[top.height - cand_overlap:]
        b_g = fb[:cand_overlap]
        b_e = fb_edge[:cand_overlap]
        for cand_shift in range(x_shift_px - search_sh,
                                x_shift_px + search_sh + 1):
            shift = int(round(cand_shift * width_scale))
            if shift >= 0:
                tg, bg = t_g[:, shift:], b_g[:, :fwidth - shift]
                te, be = t_e[:, shift:], b_e[:, :fwidth - shift]
            else:
                tg, bg = t_g[:, :fwidth + shift], b_g[:, -shift:]
                te, be = t_e[:, :fwidth + shift], b_e[:, -shift:]
            if tg.shape[1] < fwidth * 0.6:
                continue
            ink = (tg < 210) | (bg < 210)
            if ink.sum() < 100:
                continue
            cand_score = float(np.mean(np.abs(tg - bg)[ink])) \
                + 0.25 * float(np.mean(np.abs(te - be)[ink]))
            if cand_score < best_fine[0]:
                best_fine = (cand_score, cand_overlap, cand_shift)
    if best_fine[0] != float("inf"):
        score, overlap_px, x_shift_px = best_fine

    # Jaga agar overlap masuk akal terhadap ukuran asli.
    overlap_px = max(1, min(overlap_px, min(top.height, bottom.height) - 1))
    return overlap_px, x_shift_px, score


def stitch_images(top: Image.Image, bottom: Image.Image,
                  overlap_px: int | None = None,
                  x_shift_px: int | None = None) -> StitchResult:
    """Gabung potongan atas + bawah menjadi satu gambar.

    Bila overlap_px/x_shift_px tidak diberikan, keduanya dicari otomatis.
    Area tumpang tindih dibaurkan (blend) dari atas ke bawah agar sambungan
    tidak terlihat garis keras.
    """
    top = top.convert("RGB")
    bottom = bottom.convert("RGB")
    score = 0.0
    if overlap_px is None or x_shift_px is None:
        auto_overlap, auto_shift, score = detect_overlap(top, bottom)
        if overlap_px is None:
            overlap_px = auto_overlap
        if x_shift_px is None:
            x_shift_px = auto_shift

    overlap_px = max(0, min(int(overlap_px), min(top.height, bottom.height)))
    x_shift_px = int(x_shift_px)

    width = max(top.width, bottom.width + x_shift_px, bottom.width - x_shift_px)
    # Titik asal potongan atas: geser kanan bila potongan bawah bergeser kiri.
    top_x = max(0, -x_shift_px)
    bottom_x = top_x + x_shift_px
    height = top.height + bottom.height - overlap_px

    canvas = Image.new("RGB", (width, height), "white")
    canvas.paste(top, (top_x, 0))

    if overlap_px > 0:
        # Baur area overlap: makin ke bawah, makin dominan potongan bawah.
        top_overlap = np.asarray(
            canvas.crop((bottom_x, top.height - overlap_px,
                         bottom_x + bottom.width, top.height)),
            dtype=np.float32)
        bottom_overlap = np.asarray(
            bottom.crop((0, 0, bottom.width, overlap_px)), dtype=np.float32)
        weights = np.linspace(0.0, 1.0, overlap_px, dtype=np.float32)[:, None, None]
        blended = (top_overlap * (1.0 - weights) + bottom_overlap * weights)
        canvas.paste(Image.fromarray(blended.astype(np.uint8)),
                     (bottom_x, top.height - overlap_px))
        canvas.paste(bottom.crop((0, overlap_px, bottom.width, bottom.height)),
                     (bottom_x, top.height))
    else:
        canvas.paste(bottom, (bottom_x, top.height))

    return StitchResult(image=canvas, overlap_px=overlap_px,
                        x_shift_px=x_shift_px, score=score)


def fit_to_f4(img: Image.Image, dpi: int = 300) -> Image.Image:
    """Letakkan gambar di kanvas putih tepat seukuran F4 pada DPI tertentu.

    Gambar diskalakan proporsional (tidak ditarik/stretch) lalu diletakkan
    di tengah; sisa ruang menjadi margin putih.
    """
    target_w = round(F4_MM[0] / 25.4 * dpi)
    target_h = round(F4_MM[1] / 25.4 * dpi)
    fitted = ImageOps.contain(img.convert("RGB"), (target_w, target_h),
                              Image.LANCZOS)
    canvas = Image.new("RGB", (target_w, target_h), "white")
    canvas.paste(fitted, ((target_w - fitted.width) // 2,
                          (target_h - fitted.height) // 2))
    return canvas


def save_image(img: Image.Image, path: str | Path, dpi: int = 300,
               as_f4: bool = True) -> Path:
    """Simpan gambar sebagai JPG/PNG/PDF. PDF memakai ukuran halaman F4."""
    path = Path(path)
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
              timeout: int = 300) -> Image.Image:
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
    try:
        proc = subprocess.run(flat_cmd, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("Scan terlalu lama dan dihentikan. "
                           "Periksa kabel USB dan coba lagi.") from exc
    except OSError as exc:
        raise RuntimeError(f"Tidak bisa menjalankan scanimage: {exc}") from exc
    if proc.returncode != 0 or not proc.stdout:
        detail = (proc.stderr or b"").decode("utf-8", "replace").strip()
        raise RuntimeError(
            "Scanner gagal memindai. Pastikan scanner menyala, kabel USB "
            "terpasang, dan perangkat USB sudah diizinkan ke Linux di "
            "pengaturan Chromebook." + (f"\n\nDetail: {detail}" if detail else ""))
    return Image.open(io.BytesIO(proc.stdout)).convert("RGB")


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
        self.root.title(APP_NAME + " - Scan F4 di Chromebook")
        self.root.geometry("1180x760")
        self.root.minsize(900, 600)

        self.scanners: list[Scanner] = []
        self.top_img: Image.Image | None = None      # potongan atas F4
        self.bottom_img: Image.Image | None = None   # potongan bawah F4
        self.current: Image.Image | None = None      # gambar yang ditampilkan
        self.auto_overlap: int | None = None
        self.auto_shift: int = 0
        self._photo = None  # referensi PhotoImage agar tidak di-GC
        self._busy = False

        self._build_ui()
        self.set_status("Siap. Klik 'Deteksi Scanner', atau buka gambar / "
                        "coba Mode Demo tanpa scanner.")
        # Deteksi awal di latar belakang; tidak masalah bila scanner tidak ada.
        self.root.after(300, self.detect_scanners)

    # -- tampilan -----------------------------------------------------------
    def _build_ui(self) -> None:
        left = ttk.Frame(self.root, padding=10)
        left.pack(side="left", fill="y")
        right = ttk.Frame(self.root, padding=10)
        right.pack(side="right", fill="both", expand=True)

        ttk.Label(left, text=APP_NAME, font=("TkDefaultFont", 16, "bold")).pack(anchor="w")
        ttk.Label(left, text="Scan A4 & Smart Scan F4\nuntuk Epson L3210",
                  foreground="#555555").pack(anchor="w", pady=(0, 10))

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
        ttk.Label(left, text="Tanpa scanner", font=("TkDefaultFont", 11, "bold")).pack(anchor="w")
        ttk.Button(left, text="Buka Gambar (1 halaman)",
                   command=lambda: self.open_image("single")).pack(fill="x", pady=(4, 2))
        ttk.Button(left, text="Buka Potongan Atas F4...",
                   command=lambda: self.open_image("top")).pack(fill="x", pady=2)
        ttk.Button(left, text="Buka Potongan Bawah F4...",
                   command=lambda: self.open_image("bottom")).pack(fill="x", pady=2)
        ttk.Button(left, text="Mode Demo F4 (contoh)",
                   command=self.demo_f4).pack(fill="x", pady=2)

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

    def _seam_label(self) -> None:
        value = int(self.seam_var.get())
        self.seam_label.config(text="0 (otomatis)" if value == 0 else str(value))

    def set_status(self, text: str) -> None:
        self.status_var.set(text)

    # -- pratinjau ----------------------------------------------------------
    def show_current(self) -> None:
        self.canvas.delete("all")
        if self.current is None:
            w = max(self.canvas.winfo_width(), 400)
            h = max(self.canvas.winfo_height(), 300)
            self.canvas.create_text(
                w // 2, h // 2, justify="center", fill="#666666",
                font=("TkDefaultFont", 13),
                text="Belum ada hasil scan.\n\nScan A4, Smart Scan F4, buka gambar,\natau coba Mode Demo F4.")
            return
        from PIL import ImageTk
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
                "perangkat Epson sudah diizinkan ke Linux. Sementara itu, "
                "Buka Gambar dan Mode Demo tetap bisa dipakai.")

    def do_scan(self, kind: str) -> None:
        if self._busy:
            return
        device = self.selected_device()
        mode = self.mode_var.get()
        dpi = 150 if kind == "preview" else int(self.dpi_var.get())
        self._busy = True
        self.set_status("Sedang memindai... jangan gerakkan dokumen.")

        def work() -> None:
            try:
                img = scan_page(device, mode=mode, dpi=dpi)
                self.root.after(0, lambda: self._scan_done(kind, img, dpi))
            except Exception as exc:  # tampilkan pesan ramah ke pengguna
                self.root.after(0, lambda: self._scan_failed(str(exc)))

        threading.Thread(target=work, daemon=True).start()

    def _scan_done(self, kind: str, img: Image.Image, dpi: int) -> None:
        self._busy = False
        if kind == "top":
            self.top_img = img
            self.top_btn.config(text="1. Scan Bagian Atas F4  ✓")
            self.set_current(img, "Bagian atas F4 terscan. Sekarang geser "
                                  "dokumen dan scan bagian bawahnya.")
        elif kind == "bottom":
            self.bottom_img = img
            self.bottom_btn.config(text="2. Scan Bagian Bawah F4  ✓")
            self.set_current(img, "Bagian bawah F4 terscan. Klik "
                                  "'3. Gabung Otomatis jadi F4'.")
        elif kind == "preview":
            self.set_current(img, f"Preview {dpi} DPI selesai. Atur posisi "
                                  "dokumen bila perlu, lalu Scan A4 / F4.")
        else:
            self.set_current(img, f"Scan A4 {dpi} DPI selesai. "
                                  "Simpan sebagai JPG/PNG/PDF bila sudah pas.")

    def _scan_failed(self, message: str) -> None:
        self._busy = False
        self.set_status("Scan gagal.")
        messagebox.showerror(APP_NAME, message)

    # -- Smart Scan F4 ------------------------------------------------------
    def merge_f4(self) -> None:
        if self.top_img is None or self.bottom_img is None:
            messagebox.showinfo(
                APP_NAME,
                "Butuh dua potongan dulu: scan/buka bagian atas dan bagian "
                "bawah dokumen F4, baru klik Gabung Otomatis.")
            return
        try:
            auto_overlap, auto_shift, score = detect_overlap(
                self.top_img, self.bottom_img)
            self.auto_overlap, self.auto_shift = auto_overlap, auto_shift
            overlap = auto_overlap + int(self.seam_var.get())
            overlap = max(0, min(overlap,
                                 min(self.top_img.height,
                                     self.bottom_img.height)))
            result = stitch_images(self.top_img, self.bottom_img,
                                   overlap_px=overlap,
                                   x_shift_px=auto_shift)
        except Exception as exc:
            messagebox.showerror(APP_NAME, f"Penggabungan gagal: {exc}")
            return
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

    def save_current(self) -> None:
        if not self._need_current():
            return
        path = filedialog.asksaveasfilename(
            title="Simpan hasil scan (ukuran F4)",
            defaultextension=".pdf",
            filetypes=[("PDF F4", "*.pdf"), ("JPG F4", "*.jpg"),
                       ("PNG F4", "*.png")])
        if not path:
            return
        try:
            saved = save_image(self.current, path,
                               dpi=int(self.dpi_var.get()), as_f4=True)
        except Exception as exc:
            messagebox.showerror(APP_NAME, f"Gagal menyimpan: {exc}")
            return
        self.set_status(f"Tersimpan sebagai dokumen F4: {saved}")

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
    args = parser.parse_args(argv)
    if args.self_test:
        return run_self_test()
    if tk is None:
        print("Tkinter belum terpasang. Jalankan ./install.sh dulu, "
              "atau pasang paket python3-tk.", file=sys.stderr)
        return 1
    root = tk.Tk()
    ScanlyApp(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
