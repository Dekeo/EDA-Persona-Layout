# Requires the desktop extra and PyInstaller in the project virtual environment.
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
Push-Location -LiteralPath $projectRoot
try {
    & .\.venv\Scripts\python.exe -m PyInstaller --noconfirm --windowed --onedir `
        --name "EDA Persona Studio" --paths src --collect-data eda_persona_layout.web `
        --add-data "src/eda_persona_layout/firmware/templates;eda_persona_layout/firmware/templates" `
        --collect-all webview --add-data "cases;cases" src/eda_persona_layout/desktop.py
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed (exit $LASTEXITCODE)" }
} finally {
    Pop-Location
}
