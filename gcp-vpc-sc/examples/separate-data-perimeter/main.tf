# Two perimeters: one around the projects Databricks runs in, and one around the
# data lake. Use this when the data already has its own perimeter, or when other
# platforms share it.
#
# A request that crosses both needs a rule in each: egress from the compute
# perimeter and ingress to the data perimeter. Requests that start outside both,
# from serverless compute and the control plane, need only the ingress rule.

terraform {
  required_version = ">= 1.9"

  required_providers {
    google = {
      source  = "hashicorp/google"
      version = ">= 7.41, < 9.0"
    }
  }
}

provider "google" {
  billing_project       = var.admin_project_id
  user_project_override = true
}

variable "admin_project_id" {
  description = "ID of a project outside both perimeters, used for API quota."
  type        = string
}

variable "access_policy_id" {
  description = "Number of your access policy. Both perimeters must be in the same one."
  type        = string
}

variable "regions" {
  description = "Regions of your workspaces."
  type        = list(string)
}

variable "vpc_host_project_number" {
  description = "Project that owns the VPC your clusters run in."
  type        = string
}

variable "workspace_project_numbers" {
  description = "Workspace projects and the project with the workspace buckets, other than the VPC host project."
  type        = list(string)
  default     = []
}

variable "data_project_numbers" {
  description = "Data lake projects."
  type        = list(string)
}

variable "data_services" {
  description = "APIs that Databricks uses in the data projects."
  type        = list(string)
  default     = ["storage.googleapis.com"]
}

variable "bigquery_jobs" {
  description = "Only if BigQuery jobs that read the data lake run in a project of the compute perimeter: those projects, and the accounts that run the jobs. It lets those accounts take data out of the data perimeter, into those projects. Null means the jobs run in a data project, which needs no extra rule. See docs/use-cases.md#bigquery-with-two-perimeters."
  type = object({
    project_numbers = list(string)
    identities      = list(string)
  })
  default = null

  validation {
    condition     = var.bigquery_jobs == null ? true : length(var.bigquery_jobs.project_numbers) > 0 && length(var.bigquery_jobs.identities) > 0
    error_message = "bigquery_jobs needs at least one project and one identity."
  }

  validation {
    condition     = var.bigquery_jobs == null ? true : length(setsubtract(var.bigquery_jobs.project_numbers, concat([var.vpc_host_project_number], var.workspace_project_numbers))) == 0
    error_message = "bigquery_jobs.project_numbers must be projects of the compute perimeter. Jobs in a data project need no rule."
  }

  validation {
    condition     = var.bigquery_jobs == null ? true : contains(var.data_services, "bigquery.googleapis.com")
    error_message = "bigquery_jobs needs bigquery.googleapis.com in data_services."
  }
}

variable "serverless" {
  description = "Same as the module's serverless variable. Null means no serverless access."
  type = object({
    folder_scope                        = optional(string)
    psc_endpoints                       = optional(list(string), [])
    storage_credential_service_accounts = optional(list(string), [])
    workspace_service_accounts          = optional(list(string), [])
    other_identities                    = optional(list(string), [])
    allow_any_identity                  = optional(bool, false)
  })
  default = null
}

variable "enforce" {
  description = "Enforce each perimeter. Enforce the compute perimeter first; see docs/use-cases.md."
  type = object({
    compute = optional(bool, false)
    data    = optional(bool, false)
  })
  default = {}
}

locals {
  data_access = { for s in var.data_services : s => ["*"] }
}

module "compute" {
  source = "../../modules/databricks-vpc-sc"

  access_policy_id        = var.access_policy_id
  name                    = "databricks_compute"
  enforce                 = var.enforce.compute
  regions                 = var.regions
  compute_project_numbers = concat([var.vpc_host_project_number], var.workspace_project_numbers)
  serverless              = var.serverless
  bigquery_federation     = var.bigquery_jobs != null

  egress_rules = {
    "to-data-lake" = {
      identity_type   = "ANY_IDENTITY"
      project_numbers = var.data_project_numbers
      services        = local.data_access
    }
  }
}

module "data" {
  source = "../../modules/databricks-vpc-sc"

  access_policy_id     = var.access_policy_id
  name                 = "data_lake"
  enforce              = var.enforce.data
  regions              = var.regions
  data_project_numbers = var.data_project_numbers
  serverless           = var.serverless
  bigquery_federation  = contains(var.data_services, "bigquery.googleapis.com")

  ingress_rules = {
    # Clusters run in the workspace projects, on the host project's network. Both
    # are listed, so the rule matches whichever project Google records as the source.
    "from-databricks-vpc" = {
      identity_type   = "ANY_IDENTITY"
      source_projects = concat([var.vpc_host_project_number], var.workspace_project_numbers)
      services        = local.data_access
    }
  }

  # BigQuery reads the tables from the project the job runs in. If that project is
  # outside this perimeter, the data leaves it, and only an egress rule allows that.
  egress_rules = var.bigquery_jobs == null ? {} : {
    "to-bigquery-job-projects" = {
      identities      = var.bigquery_jobs.identities
      project_numbers = var.bigquery_jobs.project_numbers
      services        = { "bigquery.googleapis.com" = ["*"] }
    }
  }
}

output "compute_perimeter" {
  description = "Perimeter around the projects Databricks runs in."
  value       = module.compute.perimeter_name
}

output "data_perimeter" {
  description = "Perimeter around the data lake."
  value       = module.data.perimeter_name
}

output "rules" {
  description = "Rules of both perimeters, for review."
  value = {
    compute = { ingress = module.compute.ingress_policies, egress = module.compute.egress_policies }
    data    = { ingress = module.data.ingress_policies, egress = module.data.egress_policies }
  }
}
