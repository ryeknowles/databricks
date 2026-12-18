# Serverless compute through endpoints dedicated to your Databricks account.
# Create them first with examples/serverless-psc-endpoint.
# docs/use-cases.md#serverless-through-a-dedicated-endpoint

serverless = {
  psc_endpoints = [
    "projects/example-databricks-project/global/forwardingRules/example-endpoint",
  ]

  # Only your workspaces can use the endpoint, so identities are optional here.
  # Listing them is still the tighter choice.
  storage_credential_service_accounts = [
    "db-uc-credential-example@uc-uscentral1.iam.gserviceaccount.com",
  ]
  workspace_service_accounts = [
    "db-1234567890123456@prod-gcp-us-central1.iam.gserviceaccount.com",
  ]
}
