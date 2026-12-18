# No clusters in your VPC. compute_project_numbers still lists the project with
# the workspace bucket, if the workspace has one in your project.
# docs/use-cases.md#serverless-only

classic_compute = {
  enabled = false
}

serverless = {
  folder_scope = "all"
  storage_credential_service_accounts = [
    "db-uc-credential-example@uc-uscentral1.iam.gserviceaccount.com",
  ]
  workspace_service_accounts = [
    "db-1234567890123456@prod-gcp-us-central1.iam.gserviceaccount.com",
  ]
}
