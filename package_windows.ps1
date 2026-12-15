$env:PYTHONUSERBASE = "$PSScriptRoot\.tools\python-user"
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$env:PYTHONPATH = "$PSScriptRoot\.tools\packaging;$PSScriptRoot\.tools\runtime"
$env:PYINSTALLER_CONFIG_DIR = "$PSScriptRoot\.tools\pyinstaller-cache"
python -m PyInstaller --onefile --windowed --noupx --log-level WARN --distpath . --workpath .tools/work --specpath .tools --name FlightReview --paths "$PSScriptRoot" --hidden-import pymavlink.dialects.v10.all --hidden-import pymavlink.dialects.v20.all --add-data "$PSScriptRoot\knowledge\builtins.json;knowledge" --add-data "$PSScriptRoot\history.sql;." --add-data "$PSScriptRoot\.tools\bf-49e18cac31e657f9bdb1ecccc32bd401803f66f6\LICENSE;.tools" --add-binary "$PSScriptRoot\.tools\blackbox_decode.exe;.tools" "$PSScriptRoot\FlightReview.pyw"
if ($LASTEXITCODE -ne 0) { throw 'Windows build failed' }
