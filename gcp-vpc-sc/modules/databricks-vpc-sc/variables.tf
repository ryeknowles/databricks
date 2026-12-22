# ---------------------------------------------------------------------------
# The perimeter
# ---------------------------------------------------------------------------

variable "access_policy_id" {
  description = "Number of the Access Context Manager policy that holds the perimeter. Find it with: gcloud access-context-manager policies list --organization=ORG_ID"
  type        = string

  validation {
    condition     = can(regex("^[0-9]+$", var.access_policy_id))
    error_message = "access_policy_id is the policy's number, without the accessPolicies/ prefix."
  }
}

variable "name" {
  description = "Short name of the perimeter. Letters, digits and underscores, starting with a letter. Changing it replaces the perimeter."
  type        = string
  default     = "databricks"

  validation {
    condition     = can(regex("^[A-Za-z][A-Za-z0-9_]{0,49}$", var.name))
    error_message = "name starts with a letter and contains only letters, digits and underscores. The API rejects hyphens."
  }
}

variable "existing_perimeter" {
  description = "Short name of a perimeter that someone else manages, in the same access policy. The module then adds its rules to that perimeter, one resource per rule, and creates no perimeter: the projects and protected services stay as the owner set them. Set restricted_services to the services that perimeter protects. The perimeter must already have its own dry run (useExplicitDryRunSpec). Apply from one place at a time: some provider versions update an enforced rule by rewriting the perimeter's whole rule list without an etag (egress rules up to at least 8.12, ingress rules before 8.3), so a change someone else makes to that perimeter at the same moment can be lost. Null creates a perimeter named after var.name."
  type        = string
  default     = null

  validation {
    condition     = var.existing_perimeter == null ? true : can(regex("^[A-Za-z][A-Za-z0-9_]{0,49}$", var.existing_perimeter))
    error_message = "existing_perimeter is the perimeter's short name, without accessPolicies/.../servicePerimeters/."
  }

  validation {
    condition = var.existing_perimeter == null ? true : (
      length(concat(
        var.staged.compute_project_numbers, var.staged.data_project_numbers,
        var.staged.compute_folder_numbers, var.staged.data_folder_numbers, var.staged.restricted_services,
      )) == 0 &&
      var.vpc_accessible_services == null && var.staged.vpc_accessible_services == null
    )
    error_message = "With existing_perimeter, the owner manages the perimeter's projects, folders, protected services and VPC accessible services. staged can only remove rules, and vpc_accessible_services and staged.vpc_accessible_services must be null."
  }
}

variable "title" {
  description = "Title shown in the console. Defaults to the name."
  type        = string
  default     = null
}

variable "description" {
  description = "Description shown in the console."
  type        = string
  default     = "Databricks compute and data projects. Managed by Terraform."
}

variable "enforce" {
  description = "false: dry run, violations are logged and nothing is blocked. true: the same rules are enforced. Leave it false until the dry-run log is clean."
  type        = bool
  default     = false
}

variable "compute_project_numbers" {
  description = "Project numbers Databricks runs in: the VPC host project, each workspace project, and the project with the workspace buckets. Leave empty for a perimeter that holds only data."
  type        = list(string)
  default     = []

  validation {
    condition     = alltrue([for n in var.compute_project_numbers : can(regex("^[0-9]+$", n))])
    error_message = "Use project numbers, not IDs. Find one with: gcloud projects describe PROJECT_ID --format='value(projectNumber)'"
  }
}

variable "data_project_numbers" {
  description = "Project numbers that hold data Databricks reads or writes, such as Cloud Storage buckets and BigQuery datasets, and that aren't already in compute_project_numbers."
  type        = list(string)
  default     = []

  validation {
    condition     = alltrue([for n in var.data_project_numbers : can(regex("^[0-9]+$", n))])
    error_message = "Use project numbers, not IDs. Find one with: gcloud projects describe PROJECT_ID --format='value(projectNumber)'"
  }

  validation {
    condition     = length(setintersection(var.compute_project_numbers, var.data_project_numbers)) == 0
    error_message = "List each project once, in compute_project_numbers or data_project_numbers. Compute projects already get every rule that data projects get."
  }

  validation {
    condition     = length(concat(var.compute_project_numbers, var.data_project_numbers, var.compute_folder_numbers, var.data_folder_numbers)) > 0
    error_message = "The perimeter needs at least one project or folder."
  }
}

variable "compute_folder_numbers" {
  description = "Folders whose projects Databricks runs in. Every project inside is in the perimeter, in subfolders too, and so is any project created there or moved in later, at once and without a dry run. A project moved out leaves the perimeter. The module can't see which projects a folder holds, so it can't check them against excluded_project_numbers."
  type        = list(string)
  default     = []

  validation {
    condition     = alltrue([for n in var.compute_folder_numbers : can(regex("^[0-9]+$", n))])
    error_message = "Use folder numbers, without folders/. Find one with: gcloud resource-manager folders list --organization=ORG_ID"
  }
}

variable "data_folder_numbers" {
  description = "Folders whose projects hold data Databricks reads or writes, and that aren't already in compute_folder_numbers. They behave as described there."
  type        = list(string)
  default     = []

  validation {
    condition     = alltrue([for n in var.data_folder_numbers : can(regex("^[0-9]+$", n))])
    error_message = "Use folder numbers, without folders/. Find one with: gcloud resource-manager folders list --organization=ORG_ID"
  }

  validation {
    condition     = length(setintersection(var.compute_folder_numbers, var.data_folder_numbers)) == 0
    error_message = "List each folder once, in compute_folder_numbers or data_folder_numbers. Compute folders already get every rule that data folders get."
  }
}

variable "excluded_project_numbers" {
  description = "Projects that must never be in this perimeter. List the one that holds your Terraform state: a perimeter around the state bucket can lock you out of the configuration that would fix it. This checks the projects you list, not what a member folder holds."
  type        = list(string)
  default     = []

  validation {
    condition = length(setintersection(var.excluded_project_numbers, concat(
      var.compute_project_numbers, var.data_project_numbers, var.staged.compute_project_numbers, var.staged.data_project_numbers,
    ))) == 0
    error_message = "A project in excluded_project_numbers is also listed as a perimeter member."
  }
}

variable "restricted_services" {
  description = "Google APIs the perimeter protects. Null means the APIs that Databricks' example ingress rule allows: BigQuery, Cloud KMS, Resource Manager, Compute Engine, IAM, Cloud Logging, Service Usage and Cloud Storage. With existing_perimeter, set it to what that perimeter protects. Protecting bigquery.googleapis.com also protects the BigQuery Storage, Reservation and Connection APIs."
  type        = list(string)
  default     = null

  validation {
    condition     = var.restricted_services == null || contains(coalesce(var.restricted_services, []), "storage.googleapis.com")
    error_message = "Without storage.googleapis.com the perimeter doesn't protect the workspace bucket or your Unity Catalog data."
  }

  validation {
    condition     = var.existing_perimeter == null || var.restricted_services != null
    error_message = "With existing_perimeter, set restricted_services to the services that perimeter protects. The rules name only those, and the module can't read them from the perimeter."
  }
}

# ---------------------------------------------------------------------------
# Databricks
# ---------------------------------------------------------------------------

variable "regions" {
  description = "Google Cloud regions of the workspaces that use these projects, for example [\"us-central1\"]."
  type        = list(string)

  validation {
    condition     = length(var.regions) > 0 && alltrue([for r in var.regions : contains(keys(local.catalog.regions), r)])
    error_message = "List at least one region. Supported: ${join(", ", keys(local.catalog.regions))}."
  }
}

variable "classic_compute" {
  description = "Rules for classic compute: clusters and SQL warehouses in your VPC. Set workspace_creation only while you create workspaces; it also admits the us-central1 control plane. Set system_tables_egress only if the dry run shows you need it."
  type = object({
    enabled              = optional(bool, true)
    workspace_creation   = optional(bool, false)
    system_tables_egress = optional(bool, false)
  })
  default = {}
}

variable "serverless" {
  description = <<-EOT
    Rules for serverless compute, which runs in Databricks' projects, outside your perimeter. Null means no serverless access.

    Where it comes from, at least one of:
      folder_scope   "all" (recommended by Databricks) or "regional" (tested live in us-central1 and us-east4 only). Admits the Databricks serverless folder, which holds projects shared across Databricks customers.
      psc_endpoints  URIs of your dedicated endpoints to Google APIs, from your network connectivity configurations.

    Who it runs as, at least one, or allow_any_identity:
      storage_credential_service_accounts  Unity Catalog storage credentials.
      workspace_service_accounts           db-WORKSPACE_ID@prod-gcp-REGION.iam.gserviceaccount.com
      other_identities                     Anything else, with its prefix, such as the service account of a BigQuery connection.
  EOT
  type = object({
    folder_scope                        = optional(string)
    psc_endpoints                       = optional(list(string), [])
    storage_credential_service_accounts = optional(list(string), [])
    workspace_service_accounts          = optional(list(string), [])
    other_identities                    = optional(list(string), [])
    allow_any_identity                  = optional(bool, false)
  })
  default = null

  validation {
    condition     = var.serverless == null ? true : var.serverless.folder_scope == null ? true : contains(["all", "regional"], var.serverless.folder_scope)
    error_message = "serverless.folder_scope is \"all\" or \"regional\"."
  }

  validation {
    condition     = var.serverless == null ? true : var.serverless.folder_scope != null || length(var.serverless.psc_endpoints) > 0
    error_message = "serverless needs a source: set folder_scope, psc_endpoints, or both."
  }

  validation {
    condition     = var.serverless == null ? true : alltrue([for e in var.serverless.psc_endpoints : can(regex("projects/[^/]+/global/forwardingRules/[^/]+$", e))])
    error_message = "Each psc_endpoints entry must end in projects/PROJECT/global/forwardingRules/NAME. Copy the PSC endpoint URI from the private endpoint rule."
  }

  validation {
    condition = var.serverless == null ? true : var.serverless.allow_any_identity != (length(concat(
      var.serverless.storage_credential_service_accounts, var.serverless.workspace_service_accounts, var.serverless.other_identities,
    )) > 0)
    error_message = "serverless needs identities, or allow_any_identity = true, but not both. The serverless folder holds projects shared across Databricks customers, so list your service accounts. allow_any_identity suits a dedicated endpoint; with folder_scope the rule doesn't limit who calls, and every plan warns about it."
  }

  validation {
    condition = var.serverless == null ? true : alltrue([
      for a in concat(var.serverless.storage_credential_service_accounts, var.serverless.workspace_service_accounts) :
      can(regex("^(serviceAccount:)?[^@:\\s]+@[^@\\s]+\\.iam\\.gserviceaccount\\.com$", a))
    ])
    error_message = "storage_credential_service_accounts and workspace_service_accounts are service account email addresses."
  }

  validation {
    condition     = var.serverless == null ? true : alltrue([for i in var.serverless.other_identities : can(regex("^((user|group|serviceAccount):[^@\\s]+@[^@\\s]+|principal(Set)?://\\S+)$", i))])
    error_message = "serverless.other_identities must start with user:, group:, serviceAccount:, principal:// or principalSet://."
  }
}

variable "bigquery_federation" {
  description = "Also admit the Databricks control plane to BigQuery in your data projects, and serverless compute to BigQuery in the perimeter's projects. The control-plane rule for your compute projects has BigQuery already. Classic compute that reads BigQuery in the same perimeter doesn't need this."
  type        = bool
  default     = false
}

variable "audit_log_delivery" {
  description = "Admit Databricks audit log delivery. project_numbers are the perimeter projects with the destination buckets."
  type = object({
    project_numbers = list(string)
  })
  default = null

  validation {
    condition = var.audit_log_delivery == null ? true : (
      length(var.audit_log_delivery.project_numbers) > 0 &&
      (length(setsubtract(var.audit_log_delivery.project_numbers, concat(var.compute_project_numbers, var.data_project_numbers))) == 0 ||
      length(concat(var.compute_folder_numbers, var.data_folder_numbers)) > 0)
    )
    error_message = "audit_log_delivery.project_numbers must list at least one project, each of them in this perimeter. A bucket outside the perimeter needs no rule."
  }
}

# ---------------------------------------------------------------------------
# Your own people, pipelines and projects
# ---------------------------------------------------------------------------

variable "access_levels" {
  description = "Named sets of public IP ranges, such as your office or VPN egress. Use the key in ingress_rules.source_access_levels."
  type = map(object({
    title          = optional(string)
    ip_subnetworks = list(string)
  }))
  default = {}

  validation {
    condition     = alltrue([for k in keys(var.access_levels) : can(regex("^[A-Za-z][A-Za-z0-9_]{0,49}$", k))])
    error_message = "Access level keys start with a letter and contain only letters, digits and underscores."
  }

  validation {
    condition     = alltrue(flatten([for a in values(var.access_levels) : [for c in a.ip_subnetworks : can(cidrhost(c, 0))]]))
    error_message = "ip_subnetworks are CIDR ranges, for example 203.0.113.7/32."
  }

  validation {
    condition = alltrue(flatten([for a in values(var.access_levels) : [
      for c in a.ip_subnetworks : !can(regex("^(10\\.|192\\.168\\.|172\\.(1[6-9]|2[0-9]|3[01])\\.|100\\.(6[4-9]|[7-9][0-9]|1[01][0-9]|12[0-7])\\.|[fF][cCdD][0-9a-fA-F]{2}:)", c))
    ]]))
    error_message = "ip_subnetworks here match public addresses only. Private IPv4 ranges need the VPC network named too, which this module doesn't build. For callers on private addresses in a VPC, name the VPC's project in source_projects instead."
  }

  validation {
    condition = alltrue(flatten([for a in values(var.access_levels) : [
      for c in a.ip_subnetworks : try(cidrhost(c, 0) == cidrhost("${split("/", c)[0]}/${strcontains(c, ":") ? 128 : 32}", 0), true)
    ]]))
    error_message = "ip_subnetworks must start at the first address of the range: 203.0.113.0/24, not 203.0.113.7/24. The API rejects the second."
  }

  validation {
    condition = alltrue(flatten([for a in values(var.access_levels) : [
      for c in a.ip_subnetworks : try(tonumber(split("/", c)[1]) >= (strcontains(c, ":") ? 16 : 8), true)
    ]]))
    error_message = "ip_subnetworks can't be wider than /8 for IPv4 or /16 for IPv6, which would let in much of the internet. To admit named callers from any address, use from_anywhere in an ingress rule."
  }
}

variable "ingress_rules" {
  description = <<-EOT
    Your own ingress rules, keyed by title.

    Who: identities (with a prefix, such as user:, group: or serviceAccount:) or identity_type.
    From: any of the source_ lists, or from_anywhere = true for callers with no stable address, such as hosted CI runners.
    To: project_numbers (every project and folder in the perimeter if empty) and services, a map of API to methods. {"*" = ["*"]} is every API.
  EOT
  type = map(object({
    identities           = optional(list(string), [])
    identity_type        = optional(string)
    source_projects      = optional(list(string), [])
    source_networks      = optional(list(string), [])
    source_access_levels = optional(list(string), [])
    source_psc_endpoints = optional(list(string), [])
    from_anywhere        = optional(bool, false)
    project_numbers      = optional(list(string), [])
    services             = map(list(string))
  }))
  default = {}

  validation {
    condition     = alltrue([for k in keys(var.ingress_rules) : length(k) <= 100 && !startswith(k, "databricks-")])
    error_message = "Rule titles are at most 100 characters and can't start with databricks-, which the module uses for its own rules."
  }

  validation {
    condition     = alltrue([for r in values(var.ingress_rules) : (length(r.identities) > 0) != (r.identity_type != null)])
    error_message = "Each ingress rule sets exactly one of identities or identity_type."
  }

  validation {
    condition     = alltrue([for r in values(var.ingress_rules) : r.identity_type == null || contains(["ANY_IDENTITY", "ANY_USER_ACCOUNT", "ANY_SERVICE_ACCOUNT"], coalesce(r.identity_type, "-"))])
    error_message = "identity_type is ANY_IDENTITY, ANY_USER_ACCOUNT or ANY_SERVICE_ACCOUNT."
  }

  validation {
    condition = alltrue([for r in values(var.ingress_rules) :
      r.from_anywhere != (length(concat(r.source_projects, r.source_networks, r.source_access_levels, r.source_psc_endpoints)) > 0)
    ])
    error_message = "Each ingress rule names at least one source, or sets from_anywhere = true, but not both."
  }

  validation {
    condition     = alltrue([for r in values(var.ingress_rules) : !(r.from_anywhere && r.identity_type != null)])
    error_message = "from_anywhere needs a list of identities. With an identity_type it would open the perimeter to callers you haven't named."
  }

  validation {
    condition = alltrue(flatten([for r in values(var.ingress_rules) : [
      for a in r.source_access_levels : startswith(a, "accessPolicies/") || contains(keys(var.access_levels), a)
    ]]))
    error_message = "source_access_levels entries are keys of access_levels, or full names such as accessPolicies/123/accessLevels/corp."
  }

  validation {
    condition = alltrue(flatten([for r in values(var.ingress_rules) : [
      for s in keys(r.services) : s == "*" || contains(concat(local.restricted_services, var.staged.restricted_services), s)
    ]]))
    error_message = "An ingress rule names a service that isn't in restricted_services. The perimeter doesn't protect that service, so the rule would do nothing."
  }

  validation {
    condition     = alltrue(flatten([for r in values(var.ingress_rules) : [for i in r.identities : can(regex("^((user|group|serviceAccount):[^@\\s]+@[^@\\s]+|principal(Set)?://\\S+)$", i))]]))
    error_message = "identities in ingress rules must start with user:, group:, serviceAccount:, principal:// or principalSet://."
  }

  validation {
    condition     = alltrue(flatten([for r in values(var.ingress_rules) : [for n in concat(r.source_projects, r.project_numbers) : can(regex("^[0-9]+$", n))]]))
    error_message = "source_projects and project_numbers in ingress rules are project numbers, not IDs. Find one with: gcloud projects describe PROJECT_ID --format='value(projectNumber)'"
  }

  # The owner's perimeter, or a member folder, can hold projects that aren't listed here.
  validation {
    condition = var.existing_perimeter != null || length(concat(
      var.compute_folder_numbers, var.data_folder_numbers, var.staged.compute_folder_numbers, var.staged.data_folder_numbers,
      )) > 0 || alltrue(flatten([for r in values(var.ingress_rules) : [
        for n in r.project_numbers : contains(concat(
          var.compute_project_numbers, var.data_project_numbers, var.staged.compute_project_numbers, var.staged.data_project_numbers,
        ), n)
    ]]))
    error_message = "An ingress rule's project_numbers names a project that isn't in the perimeter, so the rule would do nothing for it. For the project a caller comes from, use source_projects."
  }

  validation {
    condition     = alltrue([for r in values(var.ingress_rules) : length(r.services) > 0 && alltrue([for methods in values(r.services) : length(methods) > 0])])
    error_message = "Each ingress rule names at least one service, and at least one method for each. [\"*\"] is every method."
  }
}

variable "egress_rules" {
  description = <<-EOT
    Your own egress rules, keyed by title. They let callers inside the perimeter reach projects outside it.

    Who: identities or identity_type.
    To: project_numbers outside the perimeter, and services, a map of API to methods.
  EOT
  type = map(object({
    identities      = optional(list(string), [])
    identity_type   = optional(string)
    project_numbers = list(string)
    services        = map(list(string))
  }))
  default = {}

  validation {
    condition     = alltrue([for k in keys(var.egress_rules) : length(k) <= 100 && !startswith(k, "databricks-")])
    error_message = "Rule titles are at most 100 characters and can't start with databricks-, which the module uses for its own rules."
  }

  validation {
    condition     = alltrue([for r in values(var.egress_rules) : (length(r.identities) > 0) != (r.identity_type != null)])
    error_message = "Each egress rule sets exactly one of identities or identity_type."
  }

  validation {
    condition     = alltrue([for r in values(var.egress_rules) : r.identity_type == null || contains(["ANY_IDENTITY", "ANY_USER_ACCOUNT", "ANY_SERVICE_ACCOUNT"], coalesce(r.identity_type, "-"))])
    error_message = "identity_type is ANY_IDENTITY, ANY_USER_ACCOUNT or ANY_SERVICE_ACCOUNT."
  }

  validation {
    condition     = alltrue([for r in values(var.egress_rules) : length(r.project_numbers) > 0 && alltrue([for n in r.project_numbers : can(regex("^[0-9]+$", n))])])
    error_message = "Each egress rule lists the project numbers it can reach. Reaching every project would defeat the perimeter."
  }

  validation {
    condition = alltrue(flatten([for r in values(var.egress_rules) : [
      for s in keys(r.services) : s == "*" || contains(concat(local.restricted_services, var.staged.restricted_services), s)
    ]]))
    error_message = "An egress rule names a service that isn't in restricted_services. The perimeter doesn't protect that service, so the rule would do nothing."
  }

  validation {
    condition     = alltrue(flatten([for r in values(var.egress_rules) : [for i in r.identities : can(regex("^((user|group|serviceAccount):[^@\\s]+@[^@\\s]+|principal(Set)?://\\S+)$", i))]]))
    error_message = "identities in egress rules must start with user:, group:, serviceAccount:, principal:// or principalSet://."
  }

  validation {
    condition     = alltrue([for r in values(var.egress_rules) : length(r.services) > 0 && alltrue([for methods in values(r.services) : length(methods) > 0])])
    error_message = "Each egress rule names at least one service, and at least one method for each. [\"*\"] is every method."
  }

  validation {
    condition     = length(setintersection(keys(var.ingress_rules), keys(var.egress_rules))) == 0
    error_message = "A title is used in both ingress_rules and egress_rules. A title must be unique in the perimeter."
  }
}

# ---------------------------------------------------------------------------
# API limit for VMs, and staged changes
# ---------------------------------------------------------------------------

variable "vpc_accessible_services" {
  description = "Limit which Google APIs VMs in the perimeter's VPCs can call. Null leaves them unlimited. [\"RESTRICTED-SERVICES\"] limits them to the services the perimeter protects."
  type        = list(string)
  default     = null

  validation {
    condition     = var.vpc_accessible_services == null || length(coalesce(var.vpc_accessible_services, [])) > 0
    error_message = "An empty vpc_accessible_services list cuts every VM in the perimeter's VPCs off from all Google APIs. Use null for no limit, or name the APIs."
  }
}

variable "staged" {
  description = "Tightening to test in dry run while the current rules stay enforced: projects, folders and services to add, rule titles to remove, and a vpc_accessible_services list for the dry run only (null leaves it out). Once the dry-run log is clean, make each change in its own variable and empty this one."
  type = object({
    compute_project_numbers = optional(list(string), [])
    data_project_numbers    = optional(list(string), [])
    compute_folder_numbers  = optional(list(string), [])
    data_folder_numbers     = optional(list(string), [])
    restricted_services     = optional(list(string), [])
    remove_rules            = optional(list(string), [])
    vpc_accessible_services = optional(list(string))
  })
  default = {}

  validation {
    condition     = var.staged.vpc_accessible_services == null || length(coalesce(var.staged.vpc_accessible_services, [])) > 0
    error_message = "An empty staged.vpc_accessible_services list allows no Google API at all. Leave it out, or name the APIs."
  }

  validation {
    condition     = length(setintersection(var.staged.compute_project_numbers, var.staged.data_project_numbers)) == 0
    error_message = "List each staged project once, in compute_project_numbers or data_project_numbers."
  }

  validation {
    condition = length(setintersection(
      concat(var.staged.compute_project_numbers, var.staged.data_project_numbers),
      concat(var.compute_project_numbers, var.data_project_numbers),
    )) == 0
    error_message = "A staged project is already in the perimeter. Remove it from staged."
  }

  validation {
    condition     = alltrue([for n in concat(var.staged.compute_folder_numbers, var.staged.data_folder_numbers) : can(regex("^[0-9]+$", n))])
    error_message = "Staged folders are folder numbers, without folders/."
  }

  validation {
    condition = length(setintersection(var.staged.compute_folder_numbers, var.staged.data_folder_numbers)) == 0 && length(setintersection(
      concat(var.staged.compute_folder_numbers, var.staged.data_folder_numbers),
      concat(var.compute_folder_numbers, var.data_folder_numbers),
    )) == 0
    error_message = "A staged folder is listed twice, or is already in the perimeter. List it once."
  }
}
