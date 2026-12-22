# Builds the rules twice: once for the enforced configuration and once for the
# dry run, which also carries whatever is in var.staged.

locals {
  catalog = jsondecode(file("${path.module}/regions.json"))

  # The APIs that Databricks' example ingress rule allows, unless restricted_services says otherwise.
  default_restricted_services = [
    "bigquery.googleapis.com",
    "cloudkms.googleapis.com",
    "cloudresourcemanager.googleapis.com",
    "compute.googleapis.com",
    "iam.googleapis.com",
    "logging.googleapis.com",
    "serviceusage.googleapis.com",
    "storage.googleapis.com",
  ]
  restricted_services = var.restricted_services == null ? local.default_restricted_services : var.restricted_services
  regions             = [for r in var.regions : local.catalog.regions[r]]

  control_plane_projects = distinct(flatten([for r in local.regions : r.control_plane_projects]))
  unity_catalog_projects = distinct(flatten([for r in local.regions : r.unity_catalog_projects]))
  asset_projects         = distinct(flatten([for r in local.regions : r.asset_projects]))
  audit_log_projects     = distinct(flatten([for r in local.regions : r.audit_log_projects]))
  system_tables_projects = distinct(flatten([for r in local.regions : r.system_tables_projects]))
  creation_projects      = var.classic_compute.workspace_creation ? local.catalog.regions[local.catalog.workspace_creation_region].control_plane_projects : []

  serverless_folders = var.serverless == null ? [] : (
    var.serverless.folder_scope == "all" ? [local.catalog.all_regions_serverless_folder] :
    var.serverless.folder_scope == "regional" ? distinct([for r in local.regions : r.serverless_folder]) : []
  )
  serverless_psc_endpoints = var.serverless == null ? [] : [for e in var.serverless.psc_endpoints : local.psc_names[e]]
  serverless_identities = var.serverless == null ? [] : distinct(concat(
    [for a in var.serverless.storage_credential_service_accounts : "serviceAccount:${trimprefix(a, "serviceAccount:")}"],
    [for a in var.serverless.workspace_service_accounts : "serviceAccount:${trimprefix(a, "serviceAccount:")}"],
    var.serverless.other_identities,
  ))

  # An endpoint can be written as a Compute API URL or a bare path. Keep the
  # projects/... part and add the prefix the perimeter API asks for.
  psc_names = {
    for e in distinct(concat(
      var.serverless == null ? [] : var.serverless.psc_endpoints,
      flatten([for r in values(var.ingress_rules) : r.source_psc_endpoints]),
    )) : e => "//compute.googleapis.com/${try(regex("projects/[^/]+/global/forwardingRules/[^/]+$", e), e)}"
  }

  access_level_names = merge(
    { for k in keys(var.access_levels) : k => "accessPolicies/${var.access_policy_id}/accessLevels/${k}" },
    { for a in flatten([for r in values(var.ingress_rules) : r.source_access_levels]) : a => a if startswith(a, "accessPolicies/") },
  )

  # What the control plane calls in the projects Databricks runs in. Without
  # classic compute there are no VMs to manage, so the Compute API drops out.
  control_plane_services = setsubtract([
    "bigquery.googleapis.com",
    "cloudkms.googleapis.com",
    "cloudresourcemanager.googleapis.com",
    "compute.googleapis.com",
    "iam.googleapis.com",
    "logging.googleapis.com",
    "serviceusage.googleapis.com",
    "storage.googleapis.com",
  ], var.classic_compute.enabled ? [] : ["compute.googleapis.com"])

  data_services = concat(["storage.googleapis.com"], var.bigquery_federation ? ["bigquery.googleapis.com"] : [])

  staged_projects = concat(var.staged.compute_project_numbers, var.staged.data_project_numbers)

  # Members and rule targets are full names, projects/N or folders/N.
  configs = {
    enforced = {
      compute  = concat([for n in var.compute_project_numbers : "projects/${n}"], [for n in var.compute_folder_numbers : "folders/${n}"])
      data     = concat([for n in var.data_project_numbers : "projects/${n}"], [for n in var.data_folder_numbers : "folders/${n}"])
      services = local.restricted_services
      remove   = []
      vpc      = var.vpc_accessible_services
    }
    dry_run = {
      compute = concat(
        [for n in concat(var.compute_project_numbers, var.staged.compute_project_numbers) : "projects/${n}"],
        [for n in concat(var.compute_folder_numbers, var.staged.compute_folder_numbers) : "folders/${n}"],
      )
      data = concat(
        [for n in concat(var.data_project_numbers, var.staged.data_project_numbers) : "projects/${n}"],
        [for n in concat(var.data_folder_numbers, var.staged.data_folder_numbers) : "folders/${n}"],
      )
      services = distinct(concat(local.restricted_services, var.staged.restricted_services))
      remove   = var.staged.remove_rules
      vpc      = var.staged.vpc_accessible_services != null ? var.staged.vpc_accessible_services : var.vpc_accessible_services
    }
  }

  # Every rule has the same shape, whoever wrote it. The filters below drop
  # rules that have no projects or folders, or no protected services, to apply to.
  databricks_ingress = {
    for config, c in local.configs : config => {
      "databricks-control-plane" = {
        identities    = []
        identity_type = "ANY_IDENTITY"
        sources       = [for n in distinct(concat(local.control_plane_projects, local.unity_catalog_projects, local.creation_projects)) : { kind = "resource", name = "projects/${n}" }]
        resources     = c.compute
        services      = { for s in local.control_plane_services : s => ["*"] if contains(c.services, s) }
      }
      "databricks-control-plane-data" = {
        identities    = []
        identity_type = "ANY_IDENTITY"
        sources       = [for n in distinct(concat(local.control_plane_projects, local.unity_catalog_projects)) : { kind = "resource", name = "projects/${n}" }]
        resources     = c.data
        services      = { for s in local.data_services : s => ["*"] if contains(c.services, s) }
      }
      "databricks-serverless-folder" = {
        identities    = local.serverless_identities
        identity_type = length(local.serverless_identities) == 0 ? "ANY_IDENTITY" : null
        sources       = [for f in local.serverless_folders : { kind = "resource", name = "folders/${f}" }]
        resources     = length(local.serverless_folders) == 0 ? [] : concat(c.compute, c.data)
        services      = { for s in local.data_services : s => ["*"] if contains(c.services, s) }
      }
      "databricks-serverless-psc-endpoint" = {
        identities    = local.serverless_identities
        identity_type = length(local.serverless_identities) == 0 ? "ANY_IDENTITY" : null
        sources       = [for e in local.serverless_psc_endpoints : { kind = "psc_endpoint", name = e }]
        resources     = length(local.serverless_psc_endpoints) == 0 ? [] : concat(c.compute, c.data)
        services      = { for s in local.data_services : s => ["*"] if contains(c.services, s) }
      }
      "databricks-audit-log-delivery" = {
        identities    = [local.catalog.audit_log_delivery_identity]
        identity_type = null
        sources       = [for n in local.audit_log_projects : { kind = "resource", name = "projects/${n}" }]
        resources     = var.audit_log_delivery == null ? [] : [for n in var.audit_log_delivery.project_numbers : "projects/${n}"]
        services      = { "storage.googleapis.com" = ["*"] }
      }
    }
  }

  custom_ingress = {
    for config, c in local.configs : config => {
      for title, r in var.ingress_rules : title => {
        identities    = r.identities
        identity_type = r.identity_type
        sources = concat(
          r.from_anywhere ? [{ kind = "access_level", name = "*" }] : [],
          [for n in r.source_projects : { kind = "resource", name = "projects/${n}" }],
          [for n in r.source_networks : { kind = "resource", name = "//compute.googleapis.com/${trimprefix(n, "//compute.googleapis.com/")}" }],
          [for a in r.source_access_levels : { kind = "access_level", name = local.access_level_names[a] }],
          [for e in r.source_psc_endpoints : { kind = "psc_endpoint", name = local.psc_names[e] }],
        )
        # A project that's only staged isn't in the enforced configuration yet,
        # so a rule that names it stays in the dry run too. A project that isn't
        # listed can be in a member folder, which the module can't see into.
        resources = length(r.project_numbers) == 0 ? concat(c.compute, c.data) : [
          for n in r.project_numbers : "projects/${n}" if(
            var.existing_perimeter != null ||
            contains(concat(c.compute, c.data), "projects/${n}") ||
            (anytrue([for m in concat(c.compute, c.data) : startswith(m, "folders/")]) && !contains(local.staged_projects, n))
          )
        ]
        services = { for s, methods in r.services : s => methods if s == "*" || contains(c.services, s) }
      }
    }
  }

  ingress = {
    for config, c in local.configs : config => {
      for title, r in merge(local.databricks_ingress[config], local.custom_ingress[config]) : title => r
      if length(r.resources) > 0 && length(r.services) > 0 && !contains(c.remove, title)
    }
  }

  databricks_egress = {
    for config, c in local.configs : config => {
      "databricks-managed-resources" = {
        identities    = []
        identity_type = "ANY_IDENTITY"
        resources     = length(c.compute) > 0 && var.classic_compute.enabled ? [for n in distinct(concat(local.asset_projects, local.control_plane_projects)) : "projects/${n}"] : []
        services = { for s, methods in {
          "storage.googleapis.com" = ["*"]
          "compute.googleapis.com" = ["InstancesService.BulkInsert"]
        } : s => methods if contains(c.services, s) }
      }
      "databricks-system-tables" = {
        identities    = []
        identity_type = "ANY_IDENTITY"
        resources     = length(c.compute) > 0 && var.classic_compute.system_tables_egress ? [for n in local.system_tables_projects : "projects/${n}"] : []
        services      = { "storage.googleapis.com" = ["*"] }
      }
    }
  }

  custom_egress = {
    for config, c in local.configs : config => {
      for title, r in var.egress_rules : title => {
        identities    = r.identities
        identity_type = r.identity_type
        resources     = [for n in r.project_numbers : "projects/${n}"]
        services      = { for s, methods in r.services : s => methods if s == "*" || contains(c.services, s) }
      }
    }
  }

  egress = {
    for config, c in local.configs : config => {
      for title, r in merge(local.databricks_egress[config], local.custom_egress[config]) : title => r
      if length(r.resources) > 0 && length(r.services) > 0 && !contains(c.remove, title)
    }
  }

  # A typo here would look like a clean dry run of a removal that never happened.
  unknown_staged_rules = setsubtract(var.staged.remove_rules, concat(keys(local.ingress.enforced), keys(local.egress.enforced)))
}

# Databricks' serverless page offers Any identity for the folder rule, so the module
# allows it with allow_any_identity, but warns at every plan: the folder's projects
# are shared across Databricks customers.
check "serverless_folder_admits_any_identity" {
  assert {
    condition     = !(try(var.serverless.allow_any_identity, false) && try(var.serverless.folder_scope, null) != null)
    error_message = "serverless.allow_any_identity with folder_scope admits any identity from the Databricks serverless folder, whose projects Databricks shares across customers: the rule limits where calls come from, not who makes them, and IAM on your resources decides who can read. Name your storage credential and workspace service accounts instead, unless you have a reason not to."
  }
}
