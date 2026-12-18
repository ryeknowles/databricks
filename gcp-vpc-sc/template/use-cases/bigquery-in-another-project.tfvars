# Classic compute reads a BigQuery dataset in a project outside the perimeter.
# docs/use-cases.md#bigquery-federation

egress_rules = {
  "bigquery-partner-data" = {
    identities = [
      "serviceAccount:bigquery-federation@my-data-project.iam.gserviceaccount.com",
    ]
    project_numbers = ["444444444444"]
    services        = { "bigquery.googleapis.com" = ["*"] }
  }
}
