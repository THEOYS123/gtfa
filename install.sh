#!/data/data/com.termux/files/usr/bin/bash
set -euo pipefail

printf '\n=== GTFA | GitHub Tools Full Akses ===\n'
pkg update -y
pkg install python unzip -y
python -m pip install -r requirements.txt
printf '\nInstalasi selesai. Jalankan GTFA dengan: python gtfa.py\n'
printf 'Contact owner: https://t.me/flood1233\n'
