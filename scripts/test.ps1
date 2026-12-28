# Every check that runs without Docker.
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot)
function Invoke-Step([scriptblock]$Step) { & $Step; if ($LASTEXITCODE) { throw "Failed: $Step" } }
Invoke-Step { uv run ruff format --check }
Invoke-Step { uv run ruff check }
Invoke-Step { uv run mypy }
foreach ($check in "no_emoji", "copy", "colours", "contrast", "tracked") {
  Invoke-Step { uv run python "scripts/check_$check.py" }
}
Push-Location frontend
Invoke-Step { pnpm check }
Pop-Location
Invoke-Step { uv run pytest -n 4 --cov --cov-report=term:skip-covered }
