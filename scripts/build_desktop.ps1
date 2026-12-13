# Requires the desktop extra and PyInstaller in the project virtual environment.
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
Push-Location -LiteralPath $projectRoot
try {
    & .\.venv\Scripts\python.exe -m PyInstaller --noconfirm --windowed --onedir `
        --name "EDA Persona Studio" --paths src --collect-data eda_persona_layout.web `
        --add-data "src/eda_persona_layout/eda/native;eda_persona_layout/eda/native" `
        --add-data "src/eda_persona_layout/firmware/templates;eda_persona_layout/firmware/templates" `
        --add-data "src/eda_persona_layout/extensions/builtin_skills;eda_persona_layout/extensions/builtin_skills" `
        --add-data "skills/eda-persona-layout;skills/eda-persona-layout" `
        --collect-all webview --add-data "cases;cases" src/eda_persona_layout/desktop.py
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed (exit $LASTEXITCODE)" }
} finally {
    Pop-Location
}
