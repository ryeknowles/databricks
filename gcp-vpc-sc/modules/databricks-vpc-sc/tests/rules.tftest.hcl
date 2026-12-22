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
    condition     = length(google_access_context_manager_service_perimeter.this[0].status) == 0
    error_message = "Nothing should be enforced by default."
  }
  assert {
    condition     = google_access_context_manager_service_perimeter.this[0].use_explicit_dry_run_spec
    error_message = "The dry run must be separate from the enforced configuration."
  }
  assert {
    condition     = google_access_context_manager_service_perimeter.this[0].spec[0].resources == toset(["projects/111111111111", "projects/222222222222", "projects/333333333333"])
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
    condition     = jsonencode(google_access_context_manager_service_perimeter.this[0].status[0]) == jsonencode(google_access_context_manager_service_perimeter.this[0].spec[0])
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
    condition     = join(" ", local.ingress.enforced["databricks-audit-log-delivery"].resources) == "projects/333333333333"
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
    condition = alltrue([for p in google_access_context_manager_service_perimeter.this[0].spec[0].ingress_policies :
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
      contains(google_access_context_manager_service_perimeter.this[0].spec[0].resources, "projects/444444444444") &&
      !contains(google_access_context_manager_service_perimeter.this[0].status[0].resources, "projects/444444444444")
    )
    error_message = "A staged project belongs in the dry run only."
  }
  assert {
    condition = (
      contains(google_access_context_manager_service_perimeter.this[0].spec[0].restricted_services, "pubsub.googleapis.com") &&
      !contains(google_access_context_manager_service_perimeter.this[0].status[0].restricted_services, "pubsub.googleapis.com")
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

run "rule_for_a_staged_project_stays_in_the_dry_run" {
  command = plan
  variables {
    enforce = true
    staged  = { data_project_numbers = ["444444444444"] }
    ingress_rules = {
      "only-staged" = {
        identities      = ["group:analysts@example.com"]
        from_anywhere   = true
        project_numbers = ["444444444444"]
        services        = { "storage.googleapis.com" = ["*"] }
      }
      "both" = {
        identities      = ["group:analysts@example.com"]
        from_anywhere   = true
        project_numbers = ["333333333333", "444444444444"]
        services        = { "storage.googleapis.com" = ["*"] }
      }
    }
  }

  assert {
    condition     = contains(keys(local.ingress.dry_run), "only-staged") && !contains(keys(local.ingress.enforced), "only-staged")
    error_message = "A rule for a project that's only staged belongs in the dry run only."
  }
  assert {
    condition     = join(" ", local.ingress.enforced["both"].resources) == "projects/333333333333" && join(" ", local.ingress.dry_run["both"].resources) == "projects/333333333333 projects/444444444444"
    error_message = "The enforced copy of a rule should name only enforced projects."
  }
}

run "folders_as_members" {
  command = plan
  variables {
    enforce                 = true
    compute_project_numbers = []
    data_project_numbers    = ["333333333333"]
    compute_folder_numbers  = ["777777777777"]
    data_folder_numbers     = ["888888888888"]
    serverless = {
      folder_scope                        = "all"
      storage_credential_service_accounts = ["cred@uc-useast4.iam.gserviceaccount.com"]
    }
    ingress_rules = {
      "whole-perimeter" = {
        identities    = ["group:analysts@example.com"]
        from_anywhere = true
        services      = { "storage.googleapis.com" = ["*"] }
      }
    }
  }

  assert {
    condition     = google_access_context_manager_service_perimeter.this[0].status[0].resources == toset(["folders/777777777777", "folders/888888888888", "projects/333333333333"])
    error_message = "The perimeter should hold the folders next to the listed project."
  }
  assert {
    condition     = jsonencode(google_access_context_manager_service_perimeter.this[0].status[0]) == jsonencode(google_access_context_manager_service_perimeter.this[0].spec[0])
    error_message = "With nothing staged, what's enforced must be exactly what was dry run."
  }
  assert {
    condition = (
      join(" ", local.ingress.enforced["databricks-control-plane"].resources) == "folders/777777777777" &&
      join(" ", local.ingress.enforced["databricks-control-plane-data"].resources) == "projects/333333333333 folders/888888888888"
    )
    error_message = "Each kind of folder should get the rules its kind of project gets."
  }
  assert {
    condition = alltrue([for title in ["databricks-serverless-folder", "whole-perimeter"] :
      join(" ", local.ingress.enforced[title].resources) == "folders/777777777777 projects/333333333333 folders/888888888888"
    ])
    error_message = "A rule for the whole perimeter should cover the folders too."
  }
  assert {
    condition     = contains(keys(local.egress.enforced), "databricks-managed-resources")
    error_message = "A compute folder holds clusters, so it needs the managed-resources egress rule."
  }
}

run "rules_can_name_a_project_in_a_member_folder" {
  command = plan
  variables {
    enforce             = true
    data_folder_numbers = ["888888888888"]
    audit_log_delivery  = { project_numbers = ["555555555555"] }
    staged              = { data_project_numbers = ["444444444444"] }
    ingress_rules = {
      "in-the-folder" = {
        identities      = ["group:analysts@example.com"]
        from_anywhere   = true
        project_numbers = ["555555555555", "444444444444"]
        services        = { "storage.googleapis.com" = ["*"] }
      }
    }
  }

  assert {
    condition = (
      join(" ", local.ingress.enforced["in-the-folder"].resources) == "projects/555555555555" &&
      join(" ", local.ingress.dry_run["in-the-folder"].resources) == "projects/555555555555 projects/444444444444"
    )
    error_message = "A project the module can't see in a folder is passed on, and a staged one still stays in the dry run."
  }
  assert {
    condition     = contains(keys(local.ingress.enforced), "databricks-audit-log-delivery")
    error_message = "The audit log bucket's project can be in a member folder."
  }
}

run "staged_folder_reaches_only_the_dry_run" {
  command = plan
  variables {
    enforce = true
    staged  = { compute_folder_numbers = ["777777777777"], data_folder_numbers = ["888888888888"] }
    ingress_rules = {
      "in-the-staged-folder" = {
        identities      = ["group:analysts@example.com"]
        from_anywhere   = true
        project_numbers = ["555555555555"]
        services        = { "storage.googleapis.com" = ["*"] }
      }
    }
  }

  assert {
    condition = (
      length(setintersection(google_access_context_manager_service_perimeter.this[0].spec[0].resources, ["folders/777777777777", "folders/888888888888"])) == 2 &&
      length([for r in google_access_context_manager_service_perimeter.this[0].status[0].resources : r if startswith(r, "folders/")]) == 0
    )
    error_message = "A staged folder belongs in the dry run only."
  }
  assert {
    condition     = contains(keys(local.ingress.dry_run), "in-the-staged-folder") && !contains(keys(local.ingress.enforced), "in-the-staged-folder")
    error_message = "A rule for a project in a staged folder belongs in the dry run only."
  }
}

run "outputs_show_the_dry_run_and_the_enforced_rules" {
  command = plan
  variables {
    staged = { remove_rules = ["databricks-control-plane-data", "databricks-managed-resources"] }
  }

  assert {
    condition = (
      contains([for p in output.ingress_policies : p.title], "databricks-control-plane-data") &&
      !contains([for p in output.dry_run_ingress_policies : p.title], "databricks-control-plane-data")
    )
    error_message = "Only the dry-run output should reflect a staged ingress removal."
  }
  assert {
    condition     = length(output.egress_policies) == 1 && length(output.dry_run_egress_policies) == 0
    error_message = "Only the dry-run output should reflect a staged egress removal."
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

run "rejects_a_folder_with_its_prefix" {
  command         = plan
  expect_failures = [var.data_folder_numbers]
  variables {
    data_folder_numbers = ["folders/888888888888"]
  }
}

run "rejects_a_folder_listed_twice" {
  command         = plan
  expect_failures = [var.data_folder_numbers]
  variables {
    compute_folder_numbers = ["888888888888"]
    data_folder_numbers    = ["888888888888"]
  }
}

run "rejects_staging_a_folder_that_is_already_in" {
  command         = plan
  expect_failures = [var.staged]
  variables {
    data_folder_numbers = ["888888888888"]
    staged              = { compute_folder_numbers = ["888888888888"] }
  }
}

run "rejects_an_empty_perimeter" {
  command         = plan
  expect_failures = [var.data_project_numbers]
  variables {
    compute_project_numbers = []
    data_project_numbers    = []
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

run "warns_about_any_identity_from_the_folder" {
  command         = plan
  expect_failures = [check.serverless_folder_admits_any_identity]
  variables {
    serverless = { folder_scope = "all", allow_any_identity = true }
  }
}

run "vpc_accessible_services_can_be_tried_in_the_dry_run" {
  command = plan
  variables {
    enforce = true
    staged  = { vpc_accessible_services = ["RESTRICTED-SERVICES"] }
  }

  assert {
    condition     = google_access_context_manager_service_perimeter.this[0].spec[0].vpc_accessible_services[0].allowed_services == toset(["RESTRICTED-SERVICES"])
    error_message = "The staged list should limit the dry run."
  }
  assert {
    condition     = length(google_access_context_manager_service_perimeter.this[0].status[0].vpc_accessible_services) == 0
    error_message = "The enforced configuration should stay unlimited until vpc_accessible_services is set."
  }
}

run "rejects_an_empty_vpc_accessible_services_list" {
  command         = plan
  expect_failures = [var.vpc_accessible_services]
  variables {
    vpc_accessible_services = []
  }
}

run "rejects_an_empty_staged_vpc_accessible_services_list" {
  command         = plan
  expect_failures = [var.staged]
  variables {
    staged = { vpc_accessible_services = [] }
  }
}

run "default_services_when_unset" {
  command = plan

  assert {
    condition     = contains(google_access_context_manager_service_perimeter.this[0].spec[0].restricted_services, "compute.googleapis.com") && length(google_access_context_manager_service_perimeter.this[0].spec[0].restricted_services) == 8
    error_message = "With restricted_services unset, the perimeter should protect the eight default APIs."
  }
}

run "rejects_an_unknown_ingress_identity_type" {
  command         = plan
  expect_failures = [var.ingress_rules]
  variables {
    ingress_rules = { scanner = { identity_type = "ANY_USER", source_projects = ["555555555555"], services = { "storage.googleapis.com" = ["*"] } } }
  }
}

run "rejects_an_unknown_egress_identity_type" {
  command         = plan
  expect_failures = [var.egress_rules]
  variables {
    egress_rules = { export = { identity_type = "ANY_SERVICE", project_numbers = ["999"], services = { "storage.googleapis.com" = ["*"] } } }
  }
}

run "rejects_a_project_staged_twice" {
  command         = plan
  expect_failures = [var.staged]
  variables {
    staged = { compute_project_numbers = ["444444444444"], data_project_numbers = ["444444444444"] }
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
  expect_failures = [terraform_data.checks]
  variables {
    staged = { remove_rules = ["databricks-control-plain"] }
  }
}

# With this range, an ANY_IDENTITY rule would be the open door above.
run "rejects_the_whole_internet_as_an_access_level" {
  command         = plan
  expect_failures = [var.access_levels]
  variables {
    access_levels = { world = { ip_subnetworks = ["0.0.0.0/0"] } }
  }
}

run "rejects_the_internet_in_two_halves" {
  command         = plan
  expect_failures = [var.access_levels]
  variables {
    access_levels = { world = { ip_subnetworks = ["0.0.0.0/1", "128.0.0.0/1"] } }
  }
}

run "rejects_the_whole_ipv6_internet" {
  command         = plan
  expect_failures = [var.access_levels]
  variables {
    access_levels = { world = { ip_subnetworks = ["::/0"] } }
  }
}

run "rejects_a_range_with_host_bits" {
  command         = plan
  expect_failures = [var.access_levels]
  variables {
    access_levels = { office = { ip_subnetworks = ["203.0.113.7/24"] } }
  }
}

run "accepts_any_spelling_of_an_ipv6_range" {
  command = plan
  variables {
    access_levels = { office = { ip_subnetworks = ["2001:0DB8:0::/48", "203.0.113.7/32"] } }
  }
}

run "rejects_an_ingress_identity_without_a_prefix" {
  command         = plan
  expect_failures = [var.ingress_rules]
  variables {
    ingress_rules = { r = { identities = ["ana@example.com"], from_anywhere = true, services = { "storage.googleapis.com" = ["*"] } } }
  }
}

run "rejects_all_users" {
  command         = plan
  expect_failures = [var.ingress_rules]
  variables {
    ingress_rules = { r = { identities = ["allUsers"], from_anywhere = true, services = { "storage.googleapis.com" = ["*"] } } }
  }
}

run "rejects_a_serverless_identity_without_a_prefix" {
  command         = plan
  expect_failures = [var.serverless]
  variables {
    serverless = { folder_scope = "all", other_identities = ["bq@example.iam.gserviceaccount.com"] }
  }
}

run "rejects_an_egress_identity_without_a_prefix" {
  command         = plan
  expect_failures = [var.egress_rules]
  variables {
    egress_rules = { r = { identities = ["bq@example.iam.gserviceaccount.com"], project_numbers = ["555555555555"], services = { "storage.googleapis.com" = ["*"] } } }
  }
}

run "accepts_every_kind_of_identity" {
  command = plan
  variables {
    ingress_rules = {
      r = {
        identities = [
          "user:ana@example.com",
          "group:analysts@example.com",
          "serviceAccount:ci@example.iam.gserviceaccount.com",
          "principal://iam.googleapis.com/projects/1/locations/global/workloadIdentityPools/github/subject/repo:example/app:ref:refs/heads/main",
          "principalSet://cloudresourcemanager.googleapis.com/projects/1/type/ServiceAgent",
        ]
        from_anywhere = true
        services      = { "storage.googleapis.com" = ["*"] }
      }
    }
  }
}

run "accepts_service_agents_in_an_egress_rule" {
  command = plan
  variables {
    egress_rules = {
      keys = {
        identities      = ["principalSet://cloudresourcemanager.googleapis.com/projects/222222222222/type/ServiceAgent"]
        project_numbers = ["555555555555"]
        services        = { "cloudkms.googleapis.com" = ["*"] }
      }
    }
  }
}

run "a_named_rule_can_be_tried_in_place_of_a_broad_one" {
  command = plan
  variables {
    enforce = true
    staged  = { remove_rules = ["keys"] }
    egress_rules = {
      keys = {
        identity_type   = "ANY_IDENTITY"
        project_numbers = ["555555555555"]
        services        = { "cloudkms.googleapis.com" = ["*"] }
      }
      keys-named = {
        identities      = ["principalSet://cloudresourcemanager.googleapis.com/projects/222222222222/type/ServiceAgent"]
        project_numbers = ["555555555555"]
        services        = { "cloudkms.googleapis.com" = ["*"] }
      }
    }
  }

  assert {
    condition     = contains(keys(local.egress.enforced), "keys") && !contains(keys(local.egress.dry_run), "keys") && contains(keys(local.egress.dry_run), "keys-named")
    error_message = "The dry run should show who the named rule misses, while the broad rule stays enforced."
  }
}

run "rejects_a_source_project_id" {
  command         = plan
  expect_failures = [var.ingress_rules]
  variables {
    ingress_rules = { r = { identities = ["group:a@example.com"], source_projects = ["my-project"], services = { "storage.googleapis.com" = ["*"] } } }
  }
}

run "rejects_a_rule_for_a_project_outside" {
  command         = plan
  expect_failures = [var.ingress_rules]
  variables {
    ingress_rules = { r = { identities = ["group:a@example.com"], from_anywhere = true, project_numbers = ["999999999999"], services = { "storage.googleapis.com" = ["*"] } } }
  }
}

run "rejects_an_ingress_rule_without_services" {
  command         = plan
  expect_failures = [var.ingress_rules]
  variables {
    ingress_rules = { r = { identities = ["group:a@example.com"], from_anywhere = true, services = {} } }
  }
}

run "rejects_a_service_without_methods" {
  command         = plan
  expect_failures = [var.ingress_rules]
  variables {
    ingress_rules = { r = { identities = ["group:a@example.com"], from_anywhere = true, services = { "storage.googleapis.com" = [] } } }
  }
}

run "rejects_an_egress_rule_without_services" {
  command         = plan
  expect_failures = [var.egress_rules]
  variables {
    egress_rules = { r = { identity_type = "ANY_IDENTITY", project_numbers = ["555555555555"], services = {} } }
  }
}

run "rejects_a_title_used_twice" {
  command         = plan
  expect_failures = [var.egress_rules]
  variables {
    ingress_rules = { r = { identities = ["group:a@example.com"], from_anywhere = true, services = { "storage.googleapis.com" = ["*"] } } }
    egress_rules  = { r = { identities = ["group:a@example.com"], project_numbers = ["555555555555"], services = { "storage.googleapis.com" = ["*"] } } }
  }
}
