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
