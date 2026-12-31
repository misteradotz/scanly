#!/usr/bin/env bash
# Installer Scanly untuk Chromebook (Linux/Crostini, Debian).
# Jalankan dari folder ini:  bash install.sh
set -euo pipefail

cd "$(dirname "$0")"

echo "=== Scanly: memasang paket yang dibutuhkan ==="
echo "Kamu mungkin diminta kata sandi Linux (bila ada). Ini wajar."
sudo apt-get update
# Paket inti: scanner (SANE), GUI (Tkinter), gambar (Pillow), hitung (NumPy).
sudo apt-get install -y sane-utils python3 python3-tk python3-pil python3-pil.imagetk python3-numpy libnotify-bin
# OCR opsional: tesseract + bahasa Indonesia bila tersedia di repo.
sudo apt-get install -y tesseract-ocr || echo "Tesseract tidak terpasang; OCR akan nonaktif, scan tetap jalan."
sudo apt-get install -y tesseract-ocr-ind || echo "Bahasa Indonesia untuk OCR tidak tersedia; OCR memakai bahasa Inggris."

APP_DIR="$HOME/.local/share/scanly"
BIN_DIR="$HOME/.local/bin"
ICON_DIR="$HOME/.local/share/icons/hicolor/512x512/apps"
DESKTOP_DIR="$HOME/.local/share/applications"

echo "=== Memasang aplikasi ke $APP_DIR ==="
mkdir -p "$APP_DIR" "$BIN_DIR" "$ICON_DIR" "$DESKTOP_DIR"
cp scanly.py "$APP_DIR/"
cp VERSION "$APP_DIR/"
cp scanly.png "$APP_DIR/"
cp scanly-192.png "$APP_DIR/" 2>/dev/null || true
cp README.md "$APP_DIR/" 2>/dev/null || true
cp scanly.png "$ICON_DIR/scanly.png"

cat > "$BIN_DIR/scanly" <<'EOF'
#!/usr/bin/env bash
exec python3 "$HOME/.local/share/scanly/scanly.py" "$@"
EOF
chmod +x "$BIN_DIR/scanly"

# File .desktop agar Scanly muncul di menu aplikasi Chromebook (folder Linux).
sed "s|^Exec=.*|Exec=$BIN_DIR/scanly|; s|^Icon=.*|Icon=$ICON_DIR/scanly.png|" \
    scanly.desktop > "$DESKTOP_DIR/scanly.desktop"
chmod +x "$DESKTOP_DIR/scanly.desktop"
command -v update-desktop-database >/dev/null 2>&1 && \
    update-desktop-database "$DESKTOP_DIR" || true

echo
echo "=== Selesai ==="
echo "Jalankan dari menu aplikasi: buka Launcher > folder Linux > Scanly"
echo "Atau dari Terminal Linux:   scanly"
echo "   (bila perintah tidak ditemukan, pakai: ~/.local/bin/scanly)"
echo
echo "Scanly $(cat VERSION 2>/dev/null || echo '') terpasang. Update berikutnya"
echo "otomatis: saat Scanly dibuka dan online, versi baru dari GitHub"
echo "ditawarkan untuk dipasang; hasil scan kamu tidak dihapus."
echo
# Izin scanner: grup scanner/lp + aturan udev scanner umum.
sudo groupadd -f scanner || true
sudo usermod -aG scanner,lp "$USER" || true
echo 'SUBSYSTEM=="usb", ATTR{idVendor}=="04b8", ATTR{idProduct}=="1188", MODE="0666", GROUP="scanner"' | sudo tee /etc/udev/rules.d/60-scanly-epson.rules >/dev/null || true
sudo udevadm control --reload-rules 2>/dev/null || true
sudo udevadm trigger 2>/dev/null || true

echo "Jangan lupa: izinkan perangkat USB scanner ke Linux di"
echo "Pengaturan Chromebook > Lanjutan > Developer > Lingkungan pengembangan Linux > USB."
echo "Lalu cek scanner dengan perintah:  scanimage -L"
