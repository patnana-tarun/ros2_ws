#!/bin/bash
# Make an .xlsx next to each CSV, split into columns A, B, C ... (comma-separated, UTF-8), using LibreOffice.
# The .csv files are correct (comma-separated); if Calc shows everything in column A, its import box had
# "Comma" un-ticked. The .xlsx opens split without any import box. Usage: csv_to_xlsx.sh FILE.csv [...]
# Own LibreOffice profile, so it also works while Calc is open.
PROF=file:///tmp/lo_csv_to_xlsx_$USER
for f in "$@"; do
  [ -f "$f" ] || { echo "no such file: $f"; continue; }
  soffice -env:UserInstallation=$PROF --headless --convert-to xlsx --infilter=CSV:44,34,76,1 \
      --outdir "$(dirname "$f")" "$f" > /dev/null 2>&1
  x="${f%.csv}.xlsx"
  [ -f "$x" ] && echo "xlsx: $x" || echo "xlsx FAILED for $f (CSV is still fine)"
done
