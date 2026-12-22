# The rules added to someone else's perimeter. Run with: terraform test
# The provider is mocked, so this needs no credentials and changes nothing.

mock_provider "google" {}

variables {
  access_policy_id        = "123456789"
  existing_perimeter      = "shared"
  regions                 = ["us-east4"]
  compute_project_numbers = ["111111111111"]
  data_project_numbers    = ["333333333333"]
  restricted_services     = ["storage.googleapis.com", "compute.googleapis.com"]
  serverless = {
    folder_scope                        = "all"
    storage_credential_service_accounts = ["cred@uc-useast4.iam.gserviceaccount.com"]
  }
}

run "adds_rules_and_creates_no_perimeter" {
  command = plan

  assert {
    condition     = length(google_access_context_manager_service_perimeter.this) == 0
    error_message = "The module must not create a perimeter when it adds rules to an existing one."
  }
  assert {
    condition     = keys(google_access_context_manager_service_perimeter_dry_run_ingress_policy.this) == ["databricks-control-plane", "databricks-control-plane-data", "databricks-serverless-folder"]
    error_message = "Every Databricks ingress rule should be added to the dry run."
  }
  assert {
    condition     = keys(google_access_context_manager_service_perimeter_dry_run_egress_policy.this) == ["databricks-managed-resources"]
    error_message = "The managed-resources egress rule should be added to the dry run."
  }
  assert {
    condition     = length(google_access_context_manager_service_perimeter_ingress_policy.this) + length(google_access_context_manager_service_perimeter_egress_policy.this) == 0
    error_message = "Nothing should be enforced by default."
  }
  assert {
    condition     = google_access_context_manager_service_perimeter_dry_run_ingress_policy.this["databricks-serverless-folder"].perimeter == "accessPolicies/123456789/servicePerimeters/shared"
    error_message = "The rules should go to the named perimeter in the given policy."
  }
  assert {
    condition     = output.perimeter_name == "accessPolicies/123456789/servicePerimeters/shared"
    error_message = "perimeter_name should name the existing perimeter."
  }
}

run "follows_the_owners_protected_services" {
  command = plan

  assert {
    condition     = [for o in google_access_context_manager_service_perimeter_dry_run_ingress_policy.this["databricks-control-plane"].ingress_to[0].operations : o.service_name] == ["compute.googleapis.com", "storage.googleapis.com"]
    error_message = "Rules should only name services the perimeter protects."
  }
}

run "enforce_adds_the_same_rules_to_the_enforced_side" {
  command = plan
  variables {
    enforce = true
  }

  assert {
    condition     = keys(google_access_context_manager_service_perimeter_ingress_policy.this) == keys(google_access_context_manager_service_perimeter_dry_run_ingress_policy.this)
    error_message = "With nothing staged, the enforced rules must be the dry-run rules."
  }
  assert {
    condition = jsonencode(google_access_context_manager_service_perimeter_ingress_policy.this["databricks-serverless-folder"].ingress_from) == jsonencode(
    google_access_context_manager_service_perimeter_dry_run_ingress_policy.this["databricks-serverless-folder"].ingress_from)
    error_message = "An enforced rule must match its dry-run copy."
  }
  assert {
    condition     = keys(google_access_context_manager_service_perimeter_egress_policy.this) == ["databricks-managed-resources"]
    error_message = "The egress rule should be enforced too."
  }
}

run "staged_removal_applies_to_the_dry_run_only" {
  command = plan
  variables {
    enforce = true
    staged  = { remove_rules = ["databricks-serverless-folder"] }
  }

  assert {
    condition = (
      !contains(keys(google_access_context_manager_service_perimeter_dry_run_ingress_policy.this), "databricks-serverless-folder") &&
      contains(keys(google_access_context_manager_service_perimeter_ingress_policy.this), "databricks-serverless-folder")
    )
    error_message = "A staged removal should leave the enforced rule in place."
  }
}

run "rejects_staged_projects" {
  command         = plan
  expect_failures = [var.existing_perimeter]
  variables {
    staged = { data_project_numbers = ["444444444444"] }
  }
}

run "rejects_staged_folders" {
  command         = plan
  expect_failures = [var.existing_perimeter]
  variables {
    staged = { data_folder_numbers = ["888888888888"] }
  }
}

run "names_the_owners_folders_in_its_rules" {
  command = plan
  variables {
    data_project_numbers = []
    data_folder_numbers  = ["888888888888"]
  }

  assert {
    condition     = google_access_context_manager_service_perimeter_dry_run_ingress_policy.this["databricks-control-plane-data"].ingress_to[0].resources == tolist(["folders/888888888888"])
    error_message = "The rules should admit Databricks to the owner's folder."
  }
}

run "rejects_vpc_accessible_services" {
  command         = plan
  expect_failures = [var.existing_perimeter]
  variables {
    vpc_accessible_services = ["RESTRICTED-SERVICES"]
  }
}

run "needs_the_owners_restricted_services" {
  command         = plan
  expect_failures = [var.restricted_services]
  variables {
    restricted_services = null
  }
}

run "rejects_a_staged_vpc_accessible_services_list" {
  command         = plan
  expect_failures = [var.existing_perimeter]
  variables {
    staged = { vpc_accessible_services = ["RESTRICTED-SERVICES"] }
  }
}

run "rejects_full_perimeter_name" {
  command         = plan
  expect_failures = [var.existing_perimeter]
  variables {
    existing_perimeter = "accessPolicies/123456789/servicePerimeters/shared"
  }
}

run "accepts_a_rule_for_the_owners_other_projects" {
  command = plan
  variables {
    ingress_rules = {
      "analysts" = {
        identities      = ["group:analysts@example.com"]
        from_anywhere   = true
        project_numbers = ["999999999999"]
        services        = { "storage.googleapis.com" = ["*"] }
      }
    }
  }

  assert {
    condition     = google_access_context_manager_service_perimeter_dry_run_ingress_policy.this["analysts"].ingress_to[0].resources == tolist(["projects/999999999999"])
    error_message = "The owner's perimeter can hold projects that aren't listed here."
  }
}
