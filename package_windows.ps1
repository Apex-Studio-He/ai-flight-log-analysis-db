$env:PYTHONUSERBASE = "$PSScriptRoot\.tools\python-user"
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$env:PYTHONPATH = "$PSScriptRoot\.tools\packaging;$PSScriptRoot\.tools\runtime"
$env:PYINSTALLER_CONFIG_DIR = "$PSScriptRoot\.tools\pyinstaller-cache"
$inav = "$PSScriptRoot\.tools\inav-cf74006cba156b0589fb948643759be88bf2f6e7"
if (!(Test-Path "$PSScriptRoot\.tools\inav_blackbox_decode.exe")) { python build_inav.py }
python -m PyInstaller --onefile --windowed --noupx --log-level WARN --distpath . --workpath .tools/work --specpath .tools --name FlightReview --paths "$PSScriptRoot" --hidden-import pymavlink.dialects.v10.all --hidden-import pymavlink.dialects.v20.all --add-data "$PSScriptRoot\knowledge\crafts;knowledge/crafts" --add-data "$PSScriptRoot\craft.sql;." --add-data "$PSScriptRoot\knowledge\builtins.json;knowledge" --add-data "$PSScriptRoot\knowledge\airframe_models.json;knowledge" --add-data "$PSScriptRoot\knowledge\bf_tuning_kb.json;knowledge" --add-data "$PSScriptRoot\knowledge\ap_core.json;knowledge" --add-data "$PSScriptRoot\knowledge\ap_tuning_kb.json;knowledge" --add-data "$PSScriptRoot\knowledge\symptom_trees.json;knowledge" --add-data "$PSScriptRoot\history.sql;." --add-data "$PSScriptRoot\.tools\bf-49e18cac31e657f9bdb1ecccc32bd401803f66f6\LICENSE;.tools" --add-data "$PSScriptRoot\knowledge\inav_tuning_kb.json;knowledge" --add-binary "$PSScriptRoot\.tools\inav_blackbox_decode.exe;.tools" --add-data "$inav\LICENSE;.tools/inav" --add-binary "$PSScriptRoot\.tools\blackbox_decode.exe;.tools" "$PSScriptRoot\FlightReview.pyw"
if ($LASTEXITCODE -ne 0) { throw 'Windows build failed' }
