# Scanly — Aplikasi Scan untuk Chromebook + Scanner Epson L3210

Scanly adalah aplikasi scan ringan yang berjalan di **Linux (Crostini)** di
dalam Chromebook. Fungsinya mirip aplikasi scan sederhana:

- Deteksi scanner otomatis (lewat SANE / `scanimage`).
- **Preview** dan **scan A4** biasa (mode Color / Gray / Lineart, DPI
  150 / 200 / 300 / 600).
- **Smart Scan F4**: dokumen F4 (215 × 330 mm) lebih panjang dari kaca
  scanner A4, jadi dokumen discan **dua kali** — bagian atas lalu bagian
  bawah — kemudian digabung **otomatis** menjadi satu dokumen F4 utuh.
  Tidak perlu gabung manual lagi.
- Buka gambar hasil scan lama (JPG/PNG) untuk digabung jadi F4.
- Putar gambar, crop otomatis/manual.
- Simpan sebagai **PDF / JPG / PNG ukuran F4**.
- **OCR** (mengubah gambar tulisan jadi teks) bila Tesseract terpasang.
- **Mode Demo** untuk mencoba penggabungan F4 tanpa scanner.

> Catatan jujur: aplikasi ini sudah diuji dengan gambar contoh (sintetis)
> dan diuji terbuka tanpa scanner. Scanner Epson L3210 asli **belum** diuji
> langsung oleh pembuatnya, jadi langkah pertama di Chromebook kamu adalah
> memastikan scanner terdeteksi (lihat bagian Troubleshooting).

---

## 1. Aktifkan Linux di Chromebook (sekali saja)

1. Buka **Pengaturan** (Settings) Chromebook.
2. Masuk ke **Lanjutan** (Advanced) → **Developer**.
3. Klik **Lingkungan pengembangan Linux** (Linux development environment),
   lalu **Aktifkan** (Turn on).
4. Ikuti petunjuknya sampai selesai. Proses ini mengunduh Linux, jadi
   butuh internet dan beberapa menit. Ruang disk yang diminta biarkan saja
   sesuai bawaan (atau minimal sekitar 10 GB bila ditanya).
5. Setelah selesai, akan muncul aplikasi **Terminal** di Launcher
   (folder **Linux**). Buka Terminal itu untuk langkah berikutnya.

Kalau menu Linux tidak ada, Chromebook mungkin dikelola sekolah/kantor dan
Linux dimatikan oleh admin. Dalam keadaan itu aplikasi ini tidak bisa
dipasang; gunakan aplikasi Scan bawaan Chromebook untuk memindai, lalu
olah hasilnya di Pdfly.

## 2. Sambungkan dan izinkan scanner Epson ke Linux

1. Nyalakan printer/scanner Epson L3210, sambungkan kabel USB ke Chromebook.
2. Di Chromebook buka **Pengaturan → Lanjutan → Developer → Lingkungan
   pengembangan Linux → USB**.
3. Cari perangkat **EPSON** (misalnya "L3210 Series"), lalu **nyalakan
   izinnya** agar Linux boleh memakainya.
4. Penting: selama perangkat USB diberikan ke Linux, Chromebook utama
   (ChromeOS) mungkin tidak bisa memakai printer itu untuk mencetak.
   Kalau mau mencetak lagi dari ChromeOS, matikan izin USB tersebut.
   Jadi wajar kalau kamu menyalakan izin hanya saat akan scan.

## 3. Pasang Scanly

1. Salin folder `scanly` ini ke Chromebook, misalnya ke folder
   **Linux files** di aplikasi Files, supaya terbaca dari Terminal Linux.
2. Buka **Terminal** (folder Linux di Launcher).
3. Masuk ke foldernya, lalu jalankan installer:

   ```bash
   cd ~/scanly
   bash install.sh
   ```

   Sesuaikan `~/scanly` dengan lokasi folder kamu. Installer akan:

   - memasang paket `sane-utils` (untuk scanner), `python3-tk` (tampilan),
     `python3-pil` dan `python3-numpy` (pengolahan gambar);
   - memasang `tesseract-ocr` dan bahasa Indonesia `tesseract-ocr-ind`
     untuk OCR, bila tersedia;
   - memasang aplikasi ke `~/.local/share/scanly`, perintah
     `scanly` ke `~/.local/bin`, ikon dan menu aplikasi
     (file `.desktop`) supaya muncul di Launcher folder Linux.

   Installer memakai `sudo apt-get`, jadi butuh internet dan mungkin
   meminta kata sandi Linux (bila kamu pernah membuatnya).

## 4. Jalankan aplikasi

Pilih salah satu:

- Buka **Launcher → folder Linux → Scanly**, atau
- Dari Terminal:

  ```bash
  scanly
  ```

  Bila muncul "command not found", jalankan dengan alamat lengkap:

  ```bash
  ~/.local/bin/scanly
  ```

Saat aplikasi terbuka, ia langsung mencoba mendeteksi scanner. Hasilnya
tertulis di kotak pilihan scanner dan di baris status bawah.

## 5. Scan A4 biasa

1. Letakkan dokumen di kaca scanner, rapat ke sudut penanda, tutup penutup.
2. Pilih **Mode**: `Color` (berwarna), `Gray` (abu-abu, cocok untuk
   dokumen teks), atau `Lineart` (hitam-putih tegas).
3. Pilih **DPI**: 150 untuk cepat, 200–300 untuk dokumen biasa, 600 untuk
   detail tinggi (file besar dan scan lebih lama).
4. Klik **Preview (150 DPI)** untuk melihat posisi dokumen dengan cepat,
   atau langsung **Scan A4**.
5. Hasilnya tampil di panel kanan. Bila perlu, **Putar Kiri/Kanan** atau
   **Crop Otomatis** untuk memotong margin putih.
6. Klik **Simpan JPG/PNG/PDF F4...**, pilih nama dan formatnya.
   PDF yang dihasilkan berukuran halaman F4 (215 × 330 mm).

## 6. Smart Scan F4 (dokumen panjang, scan 2x)

Ini fitur utamanya. Kaca scanner hanya muat A4, sedangkan F4 lebih panjang,
jadi dokumen dipindai dua tahap dengan **area tumpang tindih** (bagian yang
ter-scan dua kali). Aplikasi mencari sendiri area tumpang tindih itu dan
menyambungnya.

1. **Tahap 1 — bagian atas.** Letakkan dokumen F4 di kaca scanner seperti
   biasa: ujung atas dokumen rapat ke penanda, sisa dokumen menjuntai
   keluar. Klik **1. Scan Bagian Atas F4**. Tunggu sampai hasil tampil.
2. **Tahap 2 — bagian bawah.** Geser dokumen sehingga bagian bawahnya kini
   berada di kaca scanner. **Sisakan tumpang tindih sekitar 3–5 cm**
   (bagian tengah dokumen yang tadi sudah ter-scan, ter-scan lagi).
   Usahakan dokumen tetap lurus dan rapat ke sisi yang sama. Klik
   **2. Scan Bagian Bawah F4**.
3. **Gabung.** Klik **3. Gabung Otomatis jadi F4**. Aplikasi mendeteksi
   tumpang tindih dan geseran kiri-kanan, lalu menyambungnya dengan
   pembauran halus di garis sambungan.
4. **Periksa sambungan.** Perbesar perhatian di tengah dokumen. Bila ada
   baris yang dobel atau terpotong, geser slider **Geser sambungan
   manual** sedikit (positif/negatif), lalu klik **Terapkan Geser
   Sambungan**. Ulangi sampai pas.
5. **Simpan.** Klik **Simpan JPG/PNG/PDF F4...**. Untuk dokumen resmi,
   PDF F4 adalah pilihan paling aman.

Tips agar sambungan mulus:

- Tumpang tindih 3–5 cm itu penting; terlalu sedikit membuat aplikasi
  sulit mencocokkan, terlalu banyak membuang waktu.
- Jaga dokumen tetap lurus dan rapat ke tepi yang sama di kedua tahap.
- Pakai DPI yang sama untuk kedua tahap (aplikasi memang memakai pilihan
  DPI yang sama).
- Dokumen yang isinya sangat kosong di area sambungan (misalnya hanya
  putih) sulit dicocokkan otomatis; geser posisi dokumen agar sambungan
  jatuh di area yang ada tulisannya, atau atur slider manual.

### Menggabung hasil scan lama (tanpa scanner)

Kalau kamu sudah punya dua file gambar hasil scan (atas dan bawah):

1. Klik **Buka Potongan Atas F4...**, pilih file bagian atas.
2. Klik **Buka Potongan Bawah F4...**, pilih file bagian bawah.
3. Klik **3. Gabung Otomatis jadi F4**, periksa sambungan, lalu simpan.

### Mode Demo

Klik **Mode Demo F4 (contoh)** untuk melihat cara kerja penggabungan
dengan dokumen contoh buatan aplikasi. Berguna untuk memastikan aplikasi
berjalan sebelum scanner tersambung.

## 7. OCR (gambar jadi teks)

1. Scan atau buka dokumen, lalu klik **OCR jadi Teks**.
2. Hasil teks muncul di jendela baru; salin seperlunya atau klik
   **Simpan sebagai .txt**.

OCR memakai Tesseract dengan bahasa Indonesia + Inggris. Hasil terbaik
didapat dari scan Gray/Color 300 DPI yang lurus dan jelas. Bila tombol OCR
memberi pesan Tesseract belum terpasang, jalankan lagi `bash install.sh`
saat terhubung internet.

## 8. Update otomatis

Seperti Wordly dan kawan-kawan, Scanly memperbarui dirinya sendiri:

1. Setiap Scanly dibuka dan Chromebook terhubung internet, Scanly
   mengecek versi terbaru di GitHub
   (`github.com/misteradotz/scanly`, file `VERSION`) di latar belakang.
2. Bila ada versi baru, muncul tawaran memasangnya. Klik **Ya**, Scanly
   mengunduh versi baru dan mengganti file aplikasinya di
   `~/.local/share/scanly`.
3. Setelah selesai, Scanly menawarkan restart. Klik **Ya** untuk langsung
   memakai versi baru, atau **Tidak** untuk memakainya saat Scanly dibuka
   berikutnya. Bila ada gambar yang belum disimpan, Scanly memperingatkan
   dulu sebelum restart.
4. Hasil scan dan file kamu **tidak dihapus** oleh update; yang diganti
   hanya file aplikasi Scanly.
5. Bila offline atau pengecekan gagal, tidak ada pesan mengganggu dan
   Scanly tetap jalan normal seperti biasa.

Mau mengecek sendiri? Klik tombol **Cek Update** di panel kiri, di samping
nomor versi. Nomor versi yang sedang dipakai juga tampil di sana dan di
judul jendela.

Catatan: update otomatis ini baru bekerja mulai versi yang sudah
memilikinya. Bila Scanly kamu masih versi lama tanpa tombol Cek Update,
unduh ZIP terbaru dari GitHub sekali ini saja lalu jalankan lagi
`bash install.sh`; update berikutnya akan otomatis.

## 9. Troubleshooting

### Scanner tidak terdeteksi

Buka Terminal Linux dan jalankan:

```bash
scanimage -L
```

- **Hasilnya menyebut perangkat EPSON**, contoh:
  `device 'epsonds:libusb:001:002' is a EPSON L3210 Series ...`
  Artinya scanner siap. Buka Scanly dan klik **Deteksi Scanner**.
- **Hasilnya "No scanners were identified"**, periksa berurutan:
  1. Scanner menyala dan kabel USB terpasang rapat (coba cabut-pasang).
  2. Izin USB ke Linux sudah dinyalakan (Pengaturan → Lanjutan →
     Developer → Lingkungan pengembangan Linux → USB → EPSON). Ini
     penyebab paling sering.
  3. Tutup aplikasi lain yang mungkin sedang memakai scanner.
  4. Jalankan `lsusb` di Terminal; perangkat EPSON harus muncul.
     Kalau tidak muncul, masalahnya di kabel/port/izin USB, bukan aplikasi.
  5. Pastikan paket scanner terpasang: `sudo apt-get install sane-utils`.
- **Perintah `scanimage` tidak ditemukan**: paket `sane-utils` belum
  terpasang. Jalankan lagi `bash install.sh`.

### Scan gagal di tengah jalan

- Pastikan penutup scanner tidak dibuka dan dokumen tidak digeser saat
  memindai.
- Turunkan DPI ke 200/300 bila 600 DPI terasa sangat lama.
- Cabut-pasang kabel USB, nyalakan ulang scanner, lalu Deteksi Scanner lagi.

### Hasil gabungan F4 tidak pas

- Pastikan tumpang tindih 3–5 cm dan dokumen lurus di kedua tahap.
- Gunakan slider geser sambungan manual, lalu Terapkan.
- Bila dokumen miring jauh, ulangi tahap yang miring; aplikasi hanya
  mengoreksi geseran kiri-kanan kecil, bukan putaran besar.

### Aplikasi tidak muncul di Launcher

- Jalankan dari Terminal: `~/.local/bin/scanly`.
- Pastikan installer selesai tanpa error, lalu tutup-buka Launcher.
  Ikon aplikasi Linux kadang baru muncul setelah beberapa saat.

### Mau mencetak dari ChromeOS lagi

Matikan izin USB Epson ke Linux (Pengaturan → Lanjutan → Developer →
Lingkungan pengembangan Linux → USB), supaya printer kembali dipakai
ChromeOS.

## 10. Isi folder ini

| File | Fungsi |
| --- | --- |
| `scanly.py` | Program utama (GUI + Smart Scan F4) |
| `install.sh` | Installer untuk Debian/Crostini |
| `scanly.desktop` | Menu aplikasi (Launcher folder Linux) |
| `scanly.png` | Ikon aplikasi 512×512 |
| `scanly-192.png` | Ikon aplikasi 192×192 |
| `VERSION` | Nomor versi aplikasi (dibaca update otomatis) |
| `test_stitch.py` | Uji algoritma gabung dengan gambar sintetis |
| `test_update.py` | Uji logika update otomatis (mock lokal) |
| `README.md` | Panduan ini |

Uji mandiri (tanpa scanner):

```bash
python3 test_stitch.py          # uji penggabungan F4
python3 test_update.py          # uji update otomatis (tanpa internet)
python3 scanly.py --self-test  # uji gabung demo + GUI terbuka
```

---

Dibuat untuk Chromebook + Epson L3210. Ukuran F4 yang dipakai: 215 × 330 mm.
