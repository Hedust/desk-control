# Builds dist\DeskControl.exe (single file, no console). Run from the project root:
#   powershell -ExecutionPolicy Bypass -File tools\build_exe.ps1
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
Set-Location $root

# Absolute paths: PyInstaller resolves relative ones against --specpath.
.venv\Scripts\python -m PyInstaller `
    --noconfirm --clean --onefile --windowed `
    --name DeskControl `
    --icon "$root\desk\ui\icon.ico" `
    --add-data "$root\desk\ui;desk\ui" `
    --collect-submodules bleak `
    --collect-all winrt `
    --distpath dist --workpath build --specpath build `
    run_desk.pyw
