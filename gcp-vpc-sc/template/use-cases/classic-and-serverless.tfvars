# Classic compute in your VPC, plus serverless SQL warehouses, notebooks and jobs.
# docs/use-cases.md#classic-and-serverless

classic_compute = {
  enabled = true
}

serverless = {
  folder_scope = "all"

  # Catalog > Connect > Credentials > your credential
  storage_credential_service_accounts = [
    "db-uc-credential-example@uc-uscentral1.iam.gserviceaccount.com",
  ]

  # db-WORKSPACE_ID@prod-gcp-REGION.iam.gserviceaccount.com, for each workspace
  workspace_service_accounts = [
    "db-1234567890123456@prod-gcp-us-central1.iam.gserviceaccount.com",
  ]
}
