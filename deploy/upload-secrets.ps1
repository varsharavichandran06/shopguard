# Copies every variable in your local .env into Google Secret Manager, one secret per variable.
# Values are never printed. Run from the repo folder:   .\deploy\upload-secrets.ps1
# Preview first (changes nothing, shows names only):    .\deploy\upload-secrets.ps1 -DryRun
#
# Secret names: if a secret already exists under the variable's name (AGENT_MODEL) or the lowercase-hyphen
# form (agent-model), it is reused and gets a new version. Otherwise a new secret named exactly like the
# variable is created.
# At the end it prints one line to paste into a GitHub repo variable called CLOUD_RUN_SECRETS.

param([switch]$DryRun, [string]$EnvFile = ".env", [string]$Project = "shopguard-516504")

if (-not (Test-Path $EnvFile)) { Write-Error "Cannot find $EnvFile. Run this from the repo folder."; exit 1 }

function Test-Secret([string]$id) {
    gcloud secrets describe $id --project=$Project *> $null
    return ($LASTEXITCODE -eq 0)
}

$mappings = @()
$failed = $false
foreach ($line in Get-Content $EnvFile) {
    $line = $line.Trim()
    if ($line -eq "" -or $line.StartsWith("#")) { continue }
    $eq = $line.IndexOf("=")
    if ($eq -lt 1) { continue }
    $name  = $line.Substring(0, $eq).Trim()
    $value = $line.Substring($eq + 1).Trim().Trim('"').Trim("'")
    if ($value -eq "") { Write-Host "skip     $name (empty)"; continue }

    # Reuse an existing secret if there is one, otherwise create one named like the variable.
    $secretId = $null
    foreach ($candidate in @($name, $name.ToLower().Replace("_", "-"))) {
        if (Test-Secret $candidate) { $secretId = $candidate; break }
    }
    $existed = [bool]$secretId
    if (-not $existed) { $secretId = $name }

    if ($DryRun) {
        $mappings += "${name}=${secretId}:latest"
        Write-Host ("would {0}  {1}  ->  secret '{2}'" -f $(if ($existed) { "add a version to" } else { "create" }), $name, $secretId)
        continue
    }

    $path = (New-TemporaryFile).FullName
    [System.IO.File]::WriteAllText($path, $value, [System.Text.Encoding]::ASCII)
    if ($existed) {
        gcloud secrets versions add $secretId "--data-file=$path" --project=$Project --quiet | Out-Null
    } else {
        gcloud secrets create $secretId "--data-file=$path" --project=$Project --quiet | Out-Null
    }
    Remove-Item $path -Force

    if (Test-Secret $secretId) {          # check it really exists, do not trust the exit code alone
        $mappings += "${name}=${secretId}:latest"
        Write-Host ("{0,-8} {1}  ->  secret '{2}'" -f $(if ($existed) { "updated" } else { "created" }), $name, $secretId)
    } else {
        Write-Host "FAILED   $name  ->  secret '$secretId' (see the error above)" -ForegroundColor Red
        $failed = $true
    }
}

if ($failed) { Write-Host "`nSome secrets were NOT stored. Fix the errors above and run again." -ForegroundColor Red }
Write-Host "`nIn GitHub: Settings > Secrets and variables > Actions > Variables > New repository variable"
Write-Host "  Name:  CLOUD_RUN_SECRETS"
Write-Host "  Value: $($mappings -join ',')"
