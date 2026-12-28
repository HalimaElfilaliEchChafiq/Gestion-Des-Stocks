# Development server on http://127.0.0.1:8280 with the background worker.
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot)
$worker = Start-Process uv -ArgumentList "run", "python", "manage.py", "run_huey" -PassThru -NoNewWindow
try { uv run python manage.py runserver 127.0.0.1:8280 }
finally { taskkill /PID $worker.Id /T /F | Out-Null }
