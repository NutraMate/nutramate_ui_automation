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

REM === Cleanup temporary build folders ===
echo Cleaning up temporary build folders...
if exist "local_run.build" rmdir /s /q "local_run.build"
if exist "local_run.dist" rmdir /s /q "local_run.dist"
if exist "local_run.onefile-build" rmdir /s /q "local_run.onefile-build"
echo Cleanup complete.

pause
