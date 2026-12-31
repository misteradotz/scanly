#!/usr/bin/env python3
"""Uji logika auto-update Scanly tanpa internet (mock download lokal).

Jalankan: python3 test_update.py
"""
from __future__ import annotations

import tempfile
import zipfile
from pathlib import Path

from scanly import (APP_VERSION, apply_update_zip, download_and_apply_update,
                    fetch_latest_version, is_newer, parse_version)


def make_zip(path: Path, version: str, code: str,
             extra: dict[str, str] | None = None) -> None:
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("scanly-main/scanly.py", code)
        zf.writestr("scanly-main/VERSION", version + "\n")
        for name, data in (extra or {}).items():
            zf.writestr(name, data)


def main() -> int:
    # --- perbandingan versi ---
    assert parse_version("v1.2.3") == (1, 2, 3)
    assert is_newer("1.0.1", "1.0.0")
    assert is_newer("1.1", "1.0.9")
    assert is_newer("2.0.0", "1.9.9")
    assert not is_newer("1.0.0", "1.0.0")
    assert not is_newer("0.9.9", "1.0.0")
    assert APP_VERSION == Path("VERSION").read_text().strip(), APP_VERSION
    print("[versi] parse & banding versi benar, APP_VERSION =", APP_VERSION)

    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        installed = base / "installed"
        installed.mkdir()
        (installed / "scanly.py").write_text("# versi lama\n")
        (installed / "VERSION").write_text("1.0.0\n")
        # Data pengguna yang tidak boleh disentuh update.
        (installed / "hasil-scan-saya.pdf").write_bytes(b"%PDF-data-saya")
        (installed / "catatan.txt").write_text("jangan dihapus")

        # --- mock download lokal lewat file:// (tanpa internet) ---
        zip_path = base / "scanly-main.zip"
        make_zip(zip_path, "1.1.0", "# versi baru\nprint('baru')\n",
                 extra={"scanly-main/jahat.txt": "tidak boleh masuk",
                        "../keluar.py": "zip-slip tidak boleh keluar"})
        version_file = base / "VERSION"
        version_file.write_text("1.1.0\n")
        latest = fetch_latest_version(version_file.as_uri())
        assert latest == "1.1.0" and is_newer(latest)
        new = download_and_apply_update(
            zip_url=zip_path.as_uri(), target_dir=installed,
            expected_version=latest)
        assert new == "1.1.0"
        assert (installed / "scanly.py").read_text().startswith("# versi baru")
        assert (installed / "VERSION").read_text().strip() == "1.1.0"
        assert (installed / "hasil-scan-saya.pdf").read_bytes() == b"%PDF-data-saya"
        assert (installed / "catatan.txt").read_text() == "jangan dihapus"
        assert not (installed / "jahat.txt").exists()
        assert not (base / "keluar.py").exists()
        print("[mock download] update 1.1.0 terpasang, data pengguna utuh, "
              "file asing & zip-slip ditolak")

        # --- ZIP rusak sintaks: update batal, versi lama tetap utuh ---
        bad_zip = base / "bad.zip"
        make_zip(bad_zip, "1.2.0", "def rusak(:\n")
        try:
            apply_update_zip(bad_zip, installed, expected_version="1.2.0")
            raise AssertionError("ZIP rusak seharusnya ditolak")
        except SyntaxError:
            pass
        assert (installed / "VERSION").read_text().strip() == "1.1.0"
        assert (installed / "hasil-scan-saya.pdf").exists()
        print("[keamanan] scanly.py rusak sintaks ditolak, aplikasi lama utuh")

        # --- versi ZIP tidak cocok dengan pengumuman: ditolak ---
        mismatch = base / "mismatch.zip"
        make_zip(mismatch, "9.9.9", "# lain\n")
        try:
            apply_update_zip(mismatch, installed, expected_version="1.3.0")
            raise AssertionError("Versi tidak cocok seharusnya ditolak")
        except ValueError:
            pass
        assert (installed / "VERSION").read_text().strip() == "1.1.0"
        print("[keamanan] versi ZIP tidak cocok ditolak")

    print("SEMUA UJI UPDATE LULUS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
