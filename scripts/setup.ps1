# Install everything and create the demo company in a SQLite file. Needs uv, Node.js 22 and pnpm.
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot)
function Invoke-Step([scriptblock]$Step) { & $Step; if ($LASTEXITCODE) { throw "Failed: $Step" } }
Invoke-Step { uv sync --frozen }
Push-Location frontend
Invoke-Step { pnpm install --frozen-lockfile }
Invoke-Step { pnpm build }
Pop-Location
Invoke-Step { uv run python manage.py migrate --no-input }
Invoke-Step { uv run python manage.py seed_demo --if-empty }
Write-Output "Ready. Start the application with scripts\dev.ps1"
