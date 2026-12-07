# Creates a "Folio" shortcut on your Desktop, with Folio's icon.
# Run from the project folder:   powershell -ExecutionPolicy Bypass -File tools\create_shortcut.ps1

$project = Split-Path -Parent $PSScriptRoot
$pythonw = Join-Path $project ".venv\Scripts\pythonw.exe"
if (-not (Test-Path $pythonw)) { Write-Error "Set up Folio first (see README.md)."; exit 1 }

$shell = New-Object -ComObject WScript.Shell
$link = $shell.CreateShortcut((Join-Path ([Environment]::GetFolderPath("Desktop")) "Folio.lnk"))
$link.TargetPath = $pythonw
$link.Arguments = '"' + (Join-Path $project "app.py") + '"'
$link.WorkingDirectory = $project
$link.IconLocation = (Join-Path $project "static\folio.ico")
$link.Description = "Folio - tidy a folder, undo anytime"
$link.Save()
Write-Output "Shortcut created on your Desktop."
