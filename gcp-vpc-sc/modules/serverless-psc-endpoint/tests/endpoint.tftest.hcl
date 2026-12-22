# Run from the module folder with: terraform init && terraform test
# The provider is mocked, so this needs no credentials and changes nothing.

mock_provider "databricks" {}

variables {
  region = "us-central1"
}

run "creates_a_configuration_when_none_is_given" {
  command = plan

  assert {
    condition     = length(databricks_mws_network_connectivity_config.this) == 1 && databricks_mws_network_connectivity_config.this[0].region == "us-central1"
    error_message = "Without network_connectivity_config_id, the module should create one in the region."
  }
}

run "reuses_an_existing_configuration" {
  command = plan
  variables {
    network_connectivity_config_id = "11111111-1111-1111-1111-111111111111"
  }

  assert {
    condition     = length(databricks_mws_network_connectivity_config.this) == 0
    error_message = "An existing configuration should be used, not a new one."
  }
  assert {
    condition     = databricks_mws_ncc_private_endpoint_rule.google_apis.network_connectivity_config_id == "11111111-1111-1111-1111-111111111111"
    error_message = "The rule should go into the existing configuration."
  }
}

run "cloud_storage_by_default" {
  command = plan

  assert {
    condition     = databricks_mws_ncc_private_endpoint_rule.google_apis.gcp_endpoint[0].google_api_endpoints[0].endpoints == tolist(["storage.googleapis.com"])
    error_message = "By default the endpoint should reach Cloud Storage only."
  }
}

run "an_empty_list_means_every_api" {
  command = plan
  variables {
    google_apis = []
  }

  assert {
    condition     = databricks_mws_ncc_private_endpoint_rule.google_apis.gcp_endpoint[0].all_vpc_sc_services == true && length(databricks_mws_ncc_private_endpoint_rule.google_apis.gcp_endpoint[0].google_api_endpoints) == 0
    error_message = "An empty google_apis should ask for every API that supports VPC Service Controls."
  }
}

run "enabled_is_passed_through" {
  command = plan
  variables {
    enabled = true
  }

  assert {
    condition     = databricks_mws_ncc_private_endpoint_rule.google_apis.enabled == true
    error_message = "enabled = true should reach the rule."
  }
}
