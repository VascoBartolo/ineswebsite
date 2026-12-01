<#
    create-sweep-job.ps1 — create, once, the ib-sweep Container Apps Job that runs
    backend/sweep.py every 15 minutes: payment-link reminders and deadlines, and
    requests left unconfirmed past their payment deadline.

    It copies ib-backend's image, env vars and secrets, so the job reaches the same
    database and signs pay links with the same ADMIN_TOKEN_SECRET. deploy-azure.ps1
    keeps the job's image in step with the backend afterwards.

    Usage (from the repo root, after `az account set --subscription 8a6d121a-...`):
        pwsh ./deploy/create-sweep-job.ps1
#>

[CmdletBinding()]
param(
    [string]$ResourceGroup = "rg-ibnutricao-prod",
    [string]$BackendApp    = "ib-backend",
    [string]$JobName       = "ib-sweep",
    [string]$Schedule      = "*/15 * * * *"
)

$ErrorActionPreference = "Stop"

if (az containerapp job show -n $JobName -g $ResourceGroup --query name -o tsv 2>$null) {
    Write-Host "$JobName already exists; deploy-azure.ps1 keeps its image current."
    return
}

$app = az containerapp show -n $BackendApp -g $ResourceGroup -o json | ConvertFrom-Json
$container = $app.properties.template.containers[0]
# Secret values stay in memory; nothing below prints them.
$secrets = az containerapp secret list -n $BackendApp -g $ResourceGroup --show-values -o json | ConvertFrom-Json
$secretArgs = @($secrets | ForEach-Object { "$($_.name)=$($_.value)" })
$envArgs = @($container.env | ForEach-Object {
    if ($_.secretRef) { "$($_.name)=secretref:$($_.secretRef)" } else { "$($_.name)=$($_.value)" }
})

# entrypoint.sh writes the Google credentials and waits for the database, then runs
# the command it is given instead of the web server.
az containerapp job create -n $JobName -g $ResourceGroup --environment $app.properties.environmentId `
    --trigger-type Schedule --cron-expression $Schedule `
    --replica-timeout 300 --replica-retry-limit 0 --parallelism 1 --replica-completion-count 1 `
    --image $container.image --registry-server $app.properties.configuration.registries[0].server `
    --registry-identity system --cpu 0.25 --memory 0.5Gi `
    --command "./entrypoint.sh" --args "python" "sweep.py" `
    --secrets @secretArgs --env-vars @envArgs --only-show-errors | Out-Null
if ($LASTEXITCODE -ne 0) { throw "creating $JobName failed" }

Write-Host "$JobName created: runs sweep.py on '$Schedule' with $($container.image)."
