@echo off
rem Fusion Bulk Export installer for Windows: copies the FusionBulkExport folder that sits
rem next to this file into Fusion's add-ins folder. Nothing else is changed.
setlocal
set "RESULT=1"
set "SOURCE=%~dp0FusionBulkExport"
set "ADDINS=%APPDATA%\Autodesk\Autodesk Fusion 360\API\AddIns"

if not exist "%SOURCE%\FusionBulkExport.manifest" goto nosource
if "%APPDATA%"=="" goto failed

rem PowerShell ships with Windows; stage the copy before moving the working add-in.
powershell -NoProfile -ExecutionPolicy Bypass -Command "$ErrorActionPreference='Stop'; $a=$env:ADDINS; $i=Join-Path $a 'FusionBulkExport'; $s=Join-Path $a '.FusionBulkExport-installing'; $b=Join-Path $a '.FusionBulkExport-backup'; function Remove-Copy($p) { if (Test-Path -LiteralPath $p) { $item=Get-Item -LiteralPath $p -Force; if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { [IO.Directory]::Delete($p) } else { Remove-Item -LiteralPath $p -Recurse -Force } } }; try { New-Item -ItemType Directory -Force -Path $a | Out-Null; if ((Test-Path -LiteralPath $b) -and !(Test-Path -LiteralPath $i)) { Move-Item -LiteralPath $b -Destination $i }; $beat=Join-Path $i 'autorun.alive'; if ((Test-Path -LiteralPath $beat) -and ((Get-Date)-(Get-Item -LiteralPath $beat).LastWriteTime).TotalSeconds -lt 30) { try { $busy=(Get-Content -LiteralPath $beat -Raw | ConvertFrom-Json).busy } catch { $busy=$false }; if ($busy) { exit 2 } }; Remove-Copy $s; Remove-Copy $b; New-Item -ItemType Directory -Path $s | Out-Null; & robocopy $env:SOURCE $s /MIR /IS /IT /R:2 /W:1 /NFL /NDL /NJH /NJS /NP | Out-Null; if ($LASTEXITCODE -ge 8) { throw 'Copy failed' }; if (Test-Path -LiteralPath $i) { Move-Item -LiteralPath $i -Destination $b }; Move-Item -LiteralPath $s -Destination $i; try { Remove-Copy $b } catch { }; exit 0 } catch { if ((Test-Path -LiteralPath $b) -and !(Test-Path -LiteralPath $i)) { Move-Item -LiteralPath $b -Destination $i }; Remove-Copy $s; exit 1 }"
if errorlevel 2 goto busy
if errorlevel 1 goto failed

echo Installed. In Fusion press Shift+S and find FusionBulkExport in the list: type its name in Search, or check Add-ins under Type on the left. Check its Run on Startup box first, then switch Run on. The window closes when you switch it on; that is normal.
set "RESULT=0"
goto end

:nosource
echo Cannot find the FusionBulkExport folder next to this installer.
echo Unzip the whole download first, then run this installer again from the unzipped folder.
goto end

:busy
echo An export is running in Fusion. Wait until it has finished, then run this installer again.
goto end

:failed
echo Cannot install the add-in. Close Fusion, check that the add-ins folder is writable, and run this installer again.

:end
echo.
pause
exit /b %RESULT%
