# Deploy Reaper2WLED scripts to Reaper script directories.
# Fill in the destination paths below, then run from any terminal:
#   .\deploy_to_reaper.ps1

$source = $PSScriptRoot


# Read destination from secrets JSON file
$secretsPath = Join-Path $PSScriptRoot "deploy_secrets.json"
if (-not (Test-Path $secretsPath)) {
    Write-Host "ERROR: deploy_secrets.json not found. Please create it with a 'reaper_scripts_dest' property."
    exit 1
}
$secrets = Get-Content $secretsPath | ConvertFrom-Json
$dest = $secrets.reaper_scripts_dest


$files = @(
    @{ file = "wled_realtime_udp.py";      dest = $dest },
    @{ file = "wled_scene_trigger.lua";    dest = $dest    }
)

foreach ($entry in $files) {
    $src  = Join-Path $source $entry.file
    $dst  = Join-Path $entry.dest $entry.file

    if (-not (Test-Path $entry.dest)) {
        Write-Host "ERROR: destination folder not found: $($entry.dest)"
        continue
    }

    # Read file content
    $content = Get-Content $src -Raw

    # Inject WLED_IP if placeholder is present
    if ($content -like '*__WLED_IP__*') {
        $content = $content -replace '__WLED_IP__', $secrets.WLED_IP
    }

    # Write to destination
    Set-Content -Path $dst -Value $content -Force
    Write-Host "Deployed $($entry.file) to $($entry.dest) with injected secrets."
}

Write-Host "Done."
