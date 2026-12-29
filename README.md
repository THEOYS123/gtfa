# GTFA — GitHub Tools Full Akses

**Versi:** 2.0.0  
**Platform:** Termux / Linux  
**Contact owner:** [t.me/flood1233](https://t.me/flood1233)

GTFA adalah pengelola repository GitHub berbasis CLI. Tujuannya membuat operasi repository, upload, download, backup, dan GitHub Pages lebih praktis langsung dari terminal.

# Pemberitahuan

New version: this tool has evolved from 2025 to 2027, but this is the first time I’ve updated GTFA. 

---

Versi baru: alat ini telah berkembang dari 2025 hingga 2027, tetapi ini pertama kalinya saya memperbarui GTFA. 

## Fitur

- Upload file, folder, dan ZIP.
- Upload ZIP sebagai satu file atau ekstrak isi ZIP lalu upload.
- Pilihan menyertakan nama folder/arsip sebagai folder induk atau mengirim isi langsung.
- Upload folder/hasil ekstrak ZIP menggunakan Git blobs + Git tree dalam satu commit.
- Konfirmasi sebelum menimpa file yang sudah ada.
- Lihat isi repository, download file/folder, atau download folder sebagai ZIP.
- Hapus dan rename/move file atau folder.
- Pilih repository, ganti branch aktif, dan buat branch baru.
- GitHub Pages: setup otomatis, konfigurasi source/custom domain, status, preview, rebuild, nonaktifkan, dan backup.
- Developer tools: backup branch dan auto-sync folder lokal.
- Token dimasukkan secara tersembunyi dan konfigurasi lokal disimpan dengan permission `600` bila didukung OS.

## Instalasi di Termux

```bash
git clone https://github.com/THEOYS123/gtfa
cd gtfa
chmod +x install.sh
./install.sh
```

Jalankan GTFA:

```bash
python gtfa.py
```

Jalankan pemeriksaan lokal tanpa menghubungi GitHub:

```bash
python selftest.py
```

Agar GTFA dapat mengakses file di penyimpanan Android:

```bash
termux-setup-storage
```

Setelah memberi izin, gunakan path seperti `/sdcard/projek` atau `/storage/emulated/0/projek`.

## Token GitHub

Buat Personal Access Token dengan akses minimum yang diperlukan. Untuk operasi repository, aktifkan **Contents: Read and write**. Fitur GitHub Pages memerlukan izin **Pages: Read and write** dan **Administration: Read and write** pada fine-grained token. Akses operasi Pages juga bergantung pada role/izin akun di repository.

Konfigurasi GTFA disimpan di `~/.gtfa.json` dengan permission `600` bila sistem mendukungnya. Token dari environment variable `GITHUB_TOKEN` akan diprioritaskan dan tidak ditulis ke file konfigurasi.

## Batas aman upload

- Maksimum aman per file: 90 MiB.
- Folder/ZIP maksimum 5.000 file dan total data 500 MiB per proses upload.
- ZIP terenkripsi, symbolic link, path traversal, dan rasio kompresi yang mencurigakan ditolak.
- Folder kosong tidak di-upload karena Git tidak menyimpan direktori kosong.
- Setiap file yang di-upload menjadi satu Git blob API request; proses upload massal disatukan dalam satu commit.
- Folder/ZIP mengabaikan `.git`, cache, virtual environment, `node_modules`, `.env`, private key `.pem`/`.key`, `id_rsa`, dan `id_ed25519` secara default.

## Catatan

- Operasi hapus/rename memerlukan konfirmasi dan membuat commit baru.
- Auto-sync memakai polling standar Python; hentikan dengan `Ctrl+C`.
- Gunakan branch uji coba untuk repository penting dan simpan backup sebelum operasi massal.

---

**GTFA — GitHub Tools Full Akses**  
Owner: [t.me/flood1233](https://t.me/flood1233)
