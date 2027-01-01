# Installs Organize, opens it, updates it and removes it again. For the build machine, not for your own computer.
param([Parameter(Mandatory)][string]$Setup)
$ErrorActionPreference = "Stop"
$app = "$env:LOCALAPPDATA\Programs\Organize"
$shortcut = "$env:APPDATA\Microsoft\Windows\Start Menu\Programs\Organize.lnk"
$silent = "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"
if (Test-Path $app) { throw "Organize is already installed here." }

function Assert($what, $ok) { if (-not $ok) { throw "Failed: $what" }; "ok: $what" }
function Install { (Start-Process $Setup $silent -Wait -PassThru).ExitCode }

Assert "installs without administrator rights" ((Install) -eq 0)
Assert "program is there" (Test-Path "$app\Organize.exe")
Assert "Start menu shortcut is there" (Test-Path $shortcut)

$work = New-Item -ItemType Directory (Join-Path ([IO.Path]::GetTempPath()) ([guid]::NewGuid()))
$running = Start-Process "$app\Organize.exe" "--folder", "`"$work`"", "--data", "`"$work\data\state.json`"" -PassThru
foreach ($i in 1..60) { Start-Sleep -Milliseconds 500; $running.Refresh(); if ($running.MainWindowTitle) { break } }
Assert "window opens" ($running.MainWindowTitle -ceq "Organize")
Assert "no errors logged" (-not (Test-Path "$work\data\organize.log"))
Assert "does not update while it is open" ((Install) -ne 0)
Stop-Process -Id $running.Id
$running.WaitForExit()
Assert "updates once it is closed" ((Install) -eq 0)

$removed = Start-Process "$app\unins000.exe" $silent -Wait -PassThru
Assert "uninstalls" ($removed.ExitCode -eq 0)
foreach ($i in 1..20) { if (-not (Test-Path $app)) { break }; Start-Sleep -Milliseconds 500 }
Assert "nothing is left behind" (-not (Test-Path $app) -and -not (Test-Path $shortcut))
