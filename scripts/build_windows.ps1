# Builds the portable Windows folder and two zips: lite (downloads the model on first run) and offline (model included).
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot)

uv sync --group dev
# work files go to TEMP: build\backbencher\Backbencher.exe is a half-built copy that cannot run
uv run pyinstaller backbencher.spec --noconfirm --workpath "$env:TEMP\backbencher-build"
if (Test-Path build) { Remove-Item build -Recurse -Force }

# windowed exe: Start-Process -Wait, and read its output from the log file
Start-Process dist\Backbencher\Backbencher.exe -ArgumentList "--selftest", "--log-out", "st.txt" -Wait
if (-not (Select-String -Path st.txt -Pattern "selftest ok" -Quiet)) { throw "Frozen selftest failed: $(Get-Content st.txt -Raw)" }
Remove-Item st.txt

# Windows' bsdtar writes standard zips; PowerShell 5.1 Compress-Archive uses backslash paths
& "$env:SystemRoot\System32\tar.exe" -a -c -f Backbencher-Windows.zip -C dist Backbencher

$models = uv run python -c "from backbencher import engine as E; print(E.find_models(E.DATA, E.DATA) or '')"
if ($models) {
    Copy-Item $models dist\Backbencher\models -Recurse -Force
    Copy-Item MODEL-LICENSES.txt dist\Backbencher\models\
    & "$env:SystemRoot\System32\tar.exe" -a -c -f Backbencher-Windows-offline.zip -C dist Backbencher
    Remove-Item dist\Backbencher\models -Recurse -Force
} else {
    Write-Warning "No downloaded model found, so only the lite zip was made. Run the app once to download it."
}
Get-ChildItem Backbencher-Windows*.zip | Format-Table Name, @{n = "MB"; e = { [int]($_.Length / 1MB) } }
