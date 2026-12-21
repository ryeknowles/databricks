# Query BigQuery datasets in the perimeter from serverless compute.
# docs/use-cases.md#bigquery-federation

bigquery_federation = true

serverless = {
  folder_scope = "all"
  storage_credential_service_accounts = [
    "db-uc-credential-example@uc-uscentral1.iam.gserviceaccount.com",
  ]
  workspace_service_accounts = [
    "db-1234567890123456@prod-gcp-us-central1.iam.gserviceaccount.com",
  ]

  # The service account whose key is in the BigQuery connection.
  other_identities = [
    "serviceAccount:bigquery-federation@my-data-project.iam.gserviceaccount.com",
  ]
}
