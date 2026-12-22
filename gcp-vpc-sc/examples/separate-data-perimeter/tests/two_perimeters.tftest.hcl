# terraform test -var-file=terraform.tfvars.example

mock_provider "google" {}

run "both_sides_of_the_crossing" {
  command = plan

  assert {
    condition = alltrue([for p in output.rules.compute.egress : join(" ", p.egressTo.resources) == "projects/333333333333" if p.title == "to-data-lake"]) && (
      contains([for p in output.rules.compute.egress : p.title], "to-data-lake")
    )
    error_message = "The compute perimeter must let clusters out to the data projects."
  }
  assert {
    condition = alltrue([for p in output.rules.data.ingress : p.ingressFrom.sources[0].resource == "projects/111111111111" if p.title == "from-databricks-vpc"]) && (
      contains([for p in output.rules.data.ingress : p.title], "from-databricks-vpc")
    )
    error_message = "The data perimeter must let the Databricks VPC in."
  }
  assert {
    condition     = length(output.rules.data.egress) == 0
    error_message = "The data perimeter should let nothing out."
  }
}

run "bigquery_jobs_in_the_compute_perimeter" {
  command = plan
  variables {
    bigquery_jobs = {
      project_numbers = ["222222222222"]
      identities      = ["serviceAccount:bigquery-federation@example.iam.gserviceaccount.com"]
    }
  }

  assert {
    condition = (
      join(" ", [for p in output.rules.data.egress : p.title]) == "to-bigquery-job-projects" &&
      join(" ", output.rules.data.egress[0].egressTo.resources) == "projects/222222222222" &&
      join(" ", [for o in output.rules.data.egress[0].egressTo.operations : o.serviceName]) == "bigquery.googleapis.com" &&
      join(" ", output.rules.data.egress[0].egressFrom.identities) == "serviceAccount:bigquery-federation@example.iam.gserviceaccount.com"
    )
    error_message = "The data perimeter should let only the named account out, only to the job project, and only for BigQuery."
  }
  assert {
    condition = alltrue([for p in output.rules.compute.ingress :
      contains([for o in p.ingressTo.operations : o.serviceName], "bigquery.googleapis.com") if p.title == "databricks-serverless-folder"
    ])
    error_message = "Serverless compute starts the job in the compute perimeter, so it needs BigQuery there."
  }
}

run "rejects_jobs_in_a_project_outside_the_compute_perimeter" {
  command         = plan
  expect_failures = [var.bigquery_jobs]
  variables {
    bigquery_jobs = {
      project_numbers = ["333333333333"]
      identities      = ["serviceAccount:bigquery-federation@example.iam.gserviceaccount.com"]
    }
  }
}
