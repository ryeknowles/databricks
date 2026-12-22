# terraform test -var-file=terraform.tfvars.example

mock_provider "databricks" {}

# Checks the example values: the module's own tests cover what it does with them.
run "first_apply_leaves_the_rule_disabled" {
  command = plan

  assert {
    condition     = var.enabled == null
    error_message = "The first apply must not move serverless traffic to the endpoint."
  }
}

run "all_vpc_sc_services" {
  command = plan
  variables {
    google_apis                    = []
    network_connectivity_config_id = "11111111-1111-1111-1111-111111111111"
  }

  assert {
    condition     = output.network_connectivity_config_id == "11111111-1111-1111-1111-111111111111"
    error_message = "An existing network connectivity configuration should be reused."
  }
}
