$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$pyCmd = if (Test-Path ".\.venv\Scripts\python.exe") { ".\.venv\Scripts\python.exe" } else { "py" }
& $pyCmd -m streamlit run app.py --server.port 8501 --server.address 0.0.0.0
