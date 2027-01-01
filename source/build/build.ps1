# Builds the Windows app: App\organize.exe in the project folder. Run: powershell -ExecutionPolicy Bypass -File build.ps1
# Everything it installs goes into source\.venv. The other options are for trial builds.
param(
    [string]$Icon = "$PSScriptRoot\..\code\organize.ico",
    [string]$Dist = (Split-Path (Split-Path $PSScriptRoot)),
    [string]$Work = "$env:TEMP\organize-build",
    [switch]$OneFile
)
$ErrorActionPreference = "Stop"
$python = "$PSScriptRoot\..\.venv\Scripts\python.exe"

function Invoke-Python {
    # PyInstaller writes its progress to stderr, which Windows PowerShell would take for an error.
    $ErrorActionPreference = "Continue"
    & $python @args 2>&1 | ForEach-Object { "$_" }
    if ($LASTEXITCODE -ne 0) { throw "Failed: python $args" }
}

if (-not (Test-Path $Icon)) { throw "The icon is missing: $Icon" }
if (-not (Test-Path $python)) {
    & py -3.12 -m venv "$PSScriptRoot\..\.venv"
    if ($LASTEXITCODE -ne 0) { throw "Python 3.12 is needed. Get it from python.org." }
}
Invoke-Python -m pip install --quiet --disable-pip-version-check -r "$PSScriptRoot\requirements.txt"

$options = @("--icon", (Resolve-Path $Icon).Path)
if ($OneFile) { $options += "--onefile" }
Invoke-Python -m PyInstaller --noconfirm --log-level WARN --distpath $Dist --workpath $Work "$PSScriptRoot\organize.spec" "--" @options

$exe = if ($OneFile) { "$Dist\organize.exe" } else { "$Dist\App\organize.exe" }
if (-not (Test-Path $exe)) { throw "The build made no $exe" }
"Built $exe"
