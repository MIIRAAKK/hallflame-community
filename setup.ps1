# Install the community source preview using prerequisites already installed.
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$py = Get-Command py -ErrorAction Stop
$node = Get-Command node.exe -ErrorAction Stop
$npm = Get-Command npm.cmd -ErrorAction Stop
& $py.Source -3.14 -m venv '.beta\venv'
if ($LASTEXITCODE -ne 0) { throw 'Python 3.14 x64 is required.' }
$python = Join-Path $PSScriptRoot '.beta\venv\Scripts\python.exe'
& $python -m pip install -e '.\hallflame-src' websockets anyascii rapidfuzz winrt-runtime winrt-Windows.Foundation winrt-Windows.Foundation.Collections winrt-Windows.Globalization winrt-Windows.Graphics winrt-Windows.Graphics.Imaging winrt-Windows.Media winrt-Windows.Media.Control winrt-Windows.Media.Ocr winrt-Windows.Storage.Streams
if ($LASTEXITCODE -ne 0) { throw 'Python dependencies could not be installed.' }
Push-Location bridge
try {
    & $npm.Source ci
    if ($LASTEXITCODE -ne 0) { throw 'npm ci failed.' }
    & $node.Source '.\node_modules\typescript\bin\tsc' '-p' 'tsconfig.json'
    if ($LASTEXITCODE -ne 0) { throw 'Bridge compilation failed.' }
} finally { Pop-Location }
Write-Host 'Setup complete. Run .\.beta\venv\Scripts\pythonw.exe .\bridge\control-center.py'
