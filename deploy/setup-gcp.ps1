# One-time Google Cloud setup so GitHub Actions can deploy ShopGuard to Cloud Run.
# Run it once in PowerShell, from the repo folder:   .\deploy\setup-gcp.ps1
# "already exists" errors are harmless if you run it twice.
#
# It does NOT create your API key secret. Do that yourself (see the end of this file).

$Project = "shopguard-516504"          # project ID (not the name)
$Number  = "485762024612"              # project number
$Repo    = "varsharavichandran06/shopguard"   # GitHub owner/repo allowed to deploy
$Region  = "us-central1"

$Sa = "github-deployer@${Project}.iam.gserviceaccount.com"
$RuntimeSa = "${Number}-compute@developer.gserviceaccount.com"   # the account the running app uses

gcloud config set project $Project

Write-Host "`n== Enable the services we use =="
gcloud services enable run.googleapis.com artifactregistry.googleapis.com secretmanager.googleapis.com iamcredentials.googleapis.com sts.googleapis.com

Write-Host "`n== A place to store the app images =="
gcloud artifacts repositories create shopguard --repository-format=docker --location=$Region --description="ShopGuard images"

Write-Host "`n== The account GitHub Actions deploys as (it can only deploy, nothing else) =="
gcloud iam service-accounts create github-deployer --display-name="GitHub Actions deployer"
foreach ($role in @("roles/run.admin", "roles/artifactregistry.writer", "roles/iam.serviceAccountUser")) {
    gcloud projects add-iam-policy-binding $Project --member="serviceAccount:$Sa" --role=$role --condition=None | Out-Null
}

Write-Host "`n== Let the running app read secrets from Secret Manager =="
gcloud projects add-iam-policy-binding $Project --member="serviceAccount:$RuntimeSa" --role="roles/secretmanager.secretAccessor" --condition=None | Out-Null

Write-Host "`n== Keyless login: only this GitHub repo can act as the deployer =="
gcloud iam workload-identity-pools create github --location=global --display-name="GitHub"
gcloud iam workload-identity-pools providers create-oidc github-actions `
    --location=global --workload-identity-pool=github `
    --issuer-uri="https://token.actions.githubusercontent.com" `
    --attribute-mapping="google.subject=assertion.sub,attribute.repository=assertion.repository" `
    --attribute-condition="assertion.repository=='$Repo'"
gcloud iam service-accounts add-iam-policy-binding $Sa `
    --role="roles/iam.workloadIdentityUser" `
    --member="principalSet://iam.googleapis.com/projects/$Number/locations/global/workloadIdentityPools/github/attribute.repository/$Repo"

Write-Host @"

== Done. Now do these two things ==

1) Put your OpenAI key in Secret Manager (replace sk-... with your key):
     "sk-..." | Out-File -NoNewline -Encoding ascii key.txt
     gcloud secrets create openai-api-key --data-file=key.txt
     Remove-Item key.txt

2) In GitHub: repo Settings > Secrets and variables > Actions > the "Variables" tab > New repository variable.
   Add these three (they are not secret):
     GCP_PROJECT_ID                  = $Project
     GCP_SERVICE_ACCOUNT             = $Sa
     GCP_WORKLOAD_IDENTITY_PROVIDER  = projects/$Number/locations/global/workloadIdentityPools/github/providers/github-actions

   (Or with the GitHub CLI:  gh variable set GCP_PROJECT_ID --body "$Project"  and so on.)

Then push to main. When the tests and all scripted cases pass, the app is deployed and the URL is shown in the run summary.
"@
