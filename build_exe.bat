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
powershell -ExecutionPolicy Bypass -Command ^
  "Start-Sleep -Seconds 3; ^
   foreach ($d in @('local_run.build','local_run.dist','local_run.onefile-build')) { ^
     if (Test-Path $d) { ^
       Write-Host ('Removing ' + $d + '...'); ^
       Remove-Item -LiteralPath $d -Recurse -Force -ErrorAction SilentlyContinue; ^
       if (Test-Path $d) { ^
         Write-Host ('Retrying ' + $d + '...'); ^
         Start-Sleep -Seconds 2; ^
         Remove-Item -LiteralPath $d -Recurse -Force -ErrorAction SilentlyContinue; ^
       }; ^
       if (Test-Path $d) { Write-Host ('ERROR: Failed to remove ' + $d) } ^
       else { Write-Host ('Removed ' + $d + ' successfully.') } ^
     } ^
   }"
echo Cleanup complete.

pause
