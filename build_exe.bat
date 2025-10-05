@echo off
REM === Build Prescription Uploader with Nuitka ===

nuitka ^
  --standalone ^
  --onefile ^
  --output-filename=prescription_uploader ^
  --clang ^
  --enable-plugin=tk-inter ^
  --windows-product-name="Prescription Uploader" ^
  --windows-company-name="NutraMateAI" ^
  --windows-file-version="1.0.0" ^
  --windows-product-version="1.0.0" ^
  --assume-yes-for-downloads ^
  --show-progress ^
  --show-memory ^
  --include-data-dir=automation_engine=automation_engine ^
  --include-module=tabulate ^
  --follow-imports ^
  --windows-console-mode=force ^
  local_run.py

pause
