# Run from the module folder with: terraform init && terraform test
# The provider is mocked, so this needs no credentials and changes nothing.

mock_provider "google" {}

variables {
  access_policy_id        = "123456789"
  regions                 = ["us-east4"]
  compute_project_numbers = ["111111111111", "222222222222"]
  data_project_numbers    = ["333333333333"]
}

run "dry_run_is_the_default" {
  command = plan

  assert {
    condition     = length(google_access_context_manager_service_perimeter.this.status) == 0
    error_message = "Nothing should be enforced by default."
  }
  assert {
    condition     = google_access_context_manager_service_perimeter.this.use_explicit_dry_run_spec
    error_message = "The dry run must be separate from the enforced configuration."
  }
  assert {
    condition     = google_access_context_manager_service_perimeter.this.spec[0].resources == toset(["projects/111111111111", "projects/222222222222", "projects/333333333333"])
    error_message = "The perimeter should contain the compute and data projects."
  }
}

run "classic_only_rules" {
  command = plan

  assert {
    condition     = keys(local.ingress.enforced) == ["databricks-control-plane", "databricks-control-plane-data"]
    error_message = "Classic compute needs the control plane rules and nothing else."
  }
  assert {
    condition     = keys(local.egress.enforced) == ["databricks-managed-resources"]
    error_message = "Classic compute needs egress to the Databricks-managed projects and nothing else."
  }
  assert {
    condition = toset([for s in local.ingress.enforced["databricks-control-plane"].sources : s.name]) == toset([
      "projects/121886670913", "projects/263270992834", "projects/522339604799",
    ])
    error_message = "The sources should be the us-east4 control plane and Unity Catalog projects."
  }
  assert {
    condition     = keys(local.ingress.enforced["databricks-control-plane-data"].services) == ["storage.googleapis.com"]
    error_message = "In data projects the control plane only needs Cloud Storage."
  }
  assert {
    condition     = local.egress.enforced["databricks-managed-resources"].services["compute.googleapis.com"] == ["InstancesService.BulkInsert"]
    error_message = "Compute egress should be limited to BulkInsert."
  }
}

run "enforced_matches_the_dry_run" {
  command = plan
  variables {
    enforce = true
    serverless = {
      folder_scope                        = "all"
      storage_credential_service_accounts = ["cred@uc-useast4.iam.gserviceaccount.com"]
    }
  }

  assert {
    condition     = jsonencode(google_access_context_manager_service_perimeter.this.status[0]) == jsonencode(google_access_context_manager_service_perimeter.this.spec[0])
    error_message = "With nothing staged, what's enforced must be exactly what was dry run."
  }
}

run "workspace_creation_adds_us_central1" {
  command = plan
  variables {
    classic_compute = { workspace_creation = true }
  }

  assert {
    condition     = contains([for s in local.ingress.enforced["databricks-control-plane"].sources : s.name], "projects/68422481410")
    error_message = "Creating a workspace needs the us-central1 control plane."
  }
  assert {
    condition     = !contains([for s in local.ingress.enforced["databricks-control-plane-data"].sources : s.name], "projects/68422481410")
    error_message = "Creating a workspace doesn't touch the data projects."
  }
}

run "serverless_by_folder" {
  command = plan
  variables {
    serverless = {
      folder_scope                        = "all"
      storage_credential_service_accounts = ["cred@uc-useast4.iam.gserviceaccount.com"]
      workspace_service_accounts          = ["serviceAccount:db-1234567890123456@prod-gcp-us-east4.iam.gserviceaccount.com"]
    }
  }

  assert {
    condition     = [for s in local.ingress.enforced["databricks-serverless-folder"].sources : s.name] == ["folders/507406462483"]
    error_message = "The all-regions folder should be the only source."
  }
  assert {
    condition = join(" ", local.ingress.enforced["databricks-serverless-folder"].identities) == join(" ", [
      "serviceAccount:cred@uc-useast4.iam.gserviceaccount.com",
      "serviceAccount:db-1234567890123456@prod-gcp-us-east4.iam.gserviceaccount.com",
    ])
    error_message = "Service accounts should get the serviceAccount: prefix exactly once."
  }
  assert {
    condition     = local.ingress.enforced["databricks-serverless-folder"].identity_type == null
    error_message = "A rule can't have both identities and an identity type."
  }
}

run "serverless_by_regional_folder" {
  command = plan
  variables {
    regions = ["us-east4", "us-central1"]
    serverless = {
      folder_scope     = "regional"
      other_identities = ["group:databricks-sas@example.com"]
    }
  }

  assert {
    condition     = [for s in local.ingress.enforced["databricks-serverless-folder"].sources : s.name] == ["folders/324972772890", "folders/56286946935"]
    error_message = "Each region should contribute its own folder."
  }
}

run "serverless_by_psc_endpoint" {
  command = plan
  variables {
    serverless = {
      psc_endpoints      = ["https://www.googleapis.com/compute/v1/projects/example/global/forwardingRules/one", "//compute.googleapis.com/projects/example/global/forwardingRules/two"]
      allow_any_identity = true
    }
    bigquery_federation = true
  }

  assert {
    condition = [for s in local.ingress.enforced["databricks-serverless-psc-endpoint"].sources : s.name] == [
      "//compute.googleapis.com/projects/example/global/forwardingRules/one",
      "//compute.googleapis.com/projects/example/global/forwardingRules/two",
    ]
    error_message = "Endpoint URIs should be rewritten to the perimeter API's format."
  }
  assert {
    condition     = !contains(keys(local.ingress.enforced), "databricks-serverless-folder")
    error_message = "The shared folder must not be admitted when only endpoints are configured."
  }
  assert {
    condition     = keys(local.ingress.enforced["databricks-serverless-psc-endpoint"].services) == ["bigquery.googleapis.com", "storage.googleapis.com"]
    error_message = "BigQuery federation should add BigQuery to the serverless rule."
  }
}

run "data_only_perimeter" {
  command = plan
  variables {
    compute_project_numbers = []
    ingress_rules = {
      "compute-perimeter" = {
        identity_type   = "ANY_IDENTITY"
        source_projects = ["111111111111"]
        services        = { "storage.googleapis.com" = ["*"] }
      }
    }
  }

  assert {
    condition     = length(local.egress.enforced) == 0
    error_message = "A perimeter with no compute has nothing to send out."
  }
  assert {
    condition     = keys(local.ingress.enforced) == ["compute-perimeter", "databricks-control-plane-data"]
    error_message = "A data perimeter needs the control plane data rule and your own rule."
  }
}

run "audit_logs_people_and_pipelines" {
  command = plan
  variables {
    audit_log_delivery = { project_numbers = ["333333333333"] }
    access_levels      = { office = { ip_subnetworks = ["203.0.113.0/24"] } }
    ingress_rules = {
      "admins" = {
        identities           = ["group:platform-admins@example.com"]
        source_access_levels = ["office"]
        services             = { "*" = ["*"] }
      }
      "ci" = {
        identities    = ["serviceAccount:terraform@example-cicd.iam.gserviceaccount.com"]
        from_anywhere = true
        services      = { "storage.googleapis.com" = ["*"] }
      }
    }
  }

  assert {
    condition     = join(" ", local.ingress.enforced["databricks-audit-log-delivery"].projects) == "333333333333"
    error_message = "Audit log delivery should reach only the projects with the buckets."
  }
  assert {
    condition     = local.ingress.enforced["admins"].sources[0].name == "accessPolicies/123456789/accessLevels/office"
    error_message = "An access level key should become its full name."
  }
  assert {
    condition     = local.ingress.enforced["ci"].sources[0].name == "*"
    error_message = "from_anywhere should become the any-network access level."
  }
  assert {
    condition = alltrue([for p in google_access_context_manager_service_perimeter.this.spec[0].ingress_policies :
      length(p.ingress_to[0].operations[0].method_selectors) == 0 if p.title == "admins"
    ])
    error_message = "The all-services rule can't have method selectors; the API rejects it."
  }
}

run "staged_changes_reach_only_the_dry_run" {
  command = plan
  variables {
    enforce = true
    staged = {
      data_project_numbers = ["444444444444"]
      restricted_services  = ["pubsub.googleapis.com"]
      remove_rules         = ["databricks-control-plane-data"]
    }
  }

  assert {
    condition = (
      contains(google_access_context_manager_service_perimeter.this.spec[0].resources, "projects/444444444444") &&
      !contains(google_access_context_manager_service_perimeter.this.status[0].resources, "projects/444444444444")
    )
    error_message = "A staged project belongs in the dry run only."
  }
  assert {
    condition = (
      contains(google_access_context_manager_service_perimeter.this.spec[0].restricted_services, "pubsub.googleapis.com") &&
      !contains(google_access_context_manager_service_perimeter.this.status[0].restricted_services, "pubsub.googleapis.com")
    )
    error_message = "A staged service belongs in the dry run only."
  }
  assert {
    condition = (
      !contains(keys(local.ingress.dry_run), "databricks-control-plane-data") &&
      contains(keys(local.ingress.enforced), "databricks-control-plane-data")
    )
    error_message = "A staged removal must leave the enforced rule in place."
  }
}

# ---------------------------------------------------------------------------
# Mistakes the module should catch at plan time
# ---------------------------------------------------------------------------

run "rejects_project_ids" {
  command         = plan
  expect_failures = [var.compute_project_numbers]
  variables {
    compute_project_numbers = ["my-project-id"]
  }
}

run "rejects_unknown_region" {
  command         = plan
  expect_failures = [var.regions]
  variables {
    regions = ["us-south1"]
  }
}

run "rejects_state_project_in_perimeter" {
  command         = plan
  expect_failures = [var.excluded_project_numbers]
  variables {
    excluded_project_numbers = ["333333333333"]
  }
}

run "rejects_serverless_without_identities" {
  command         = plan
  expect_failures = [var.serverless]
  variables {
    serverless = { folder_scope = "all" }
  }
}

run "rejects_serverless_without_source" {
  command         = plan
  expect_failures = [var.serverless]
  variables {
    serverless = { allow_any_identity = true }
  }
}

run "rejects_private_address_in_access_level" {
  command         = plan
  expect_failures = [var.access_levels]
  variables {
    access_levels = { vpn = { ip_subnetworks = ["10.0.0.0/8"] } }
  }
}

run "rejects_shared_address_space_in_access_level" {
  command         = plan
  expect_failures = [var.access_levels]
  variables {
    access_levels = { vpn = { ip_subnetworks = ["100.64.0.0/10"] } }
  }
}

run "rejects_ipv6_unique_local_in_access_level" {
  command         = plan
  expect_failures = [var.access_levels]
  variables {
    access_levels = { vpn = { ip_subnetworks = ["fd00:1234::/48"] } }
  }
}

run "accepts_public_address_near_shared_space" {
  command = plan
  variables {
    access_levels = { office = { ip_subnetworks = ["100.128.0.1/32", "2001:db8::/32"] } }
  }
}

run "rejects_rule_for_unprotected_service" {
  command         = plan
  expect_failures = [var.egress_rules]
  variables {
    egress_rules = {
      "to-pubsub" = {
        identity_type   = "ANY_IDENTITY"
        project_numbers = ["555555555555"]
        services        = { "pubsub.googleapis.com" = ["*"] }
      }
    }
  }
}

run "rejects_open_door" {
  command         = plan
  expect_failures = [var.ingress_rules]
  variables {
    ingress_rules = {
      "everyone" = {
        identity_type = "ANY_IDENTITY"
        from_anywhere = true
        services      = { "storage.googleapis.com" = ["*"] }
      }
    }
  }
}

run "rejects_unknown_staged_rule" {
  command         = plan
  expect_failures = [google_access_context_manager_service_perimeter.this]
  variables {
    staged = { remove_rules = ["databricks-control-plain"] }
  }
}
