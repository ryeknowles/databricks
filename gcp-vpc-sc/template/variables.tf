# Full descriptions and the checks on each value are in
# ../modules/databricks-vpc-sc/variables.tf.

variable "organization_id" {
  description = "Google Cloud organization number. gcloud organizations list"
  type        = string
}

variable "admin_project_id" {
  description = "ID of a project outside the perimeter. It's used for API quota, and for the log bucket and alert."
  type        = string
}

variable "access_policy_id" {
  description = "Number of your existing access policy. Null creates the organization's policy. gcloud access-context-manager policies list --organization=ORG_ID"
  type        = string
  default     = null
}

variable "existing_perimeter" {
  description = "Short name of a perimeter someone else manages. The rules are added to it and no perimeter is created. Needs access_policy_id."
  type        = string
  default     = null

  validation {
    condition     = var.existing_perimeter == null || var.access_policy_id != null
    error_message = "existing_perimeter needs access_policy_id, the policy that holds that perimeter."
  }
}

variable "perimeter_name" {
  description = "Short name of the perimeter: letters, digits and underscores."
  type        = string
  default     = "databricks"
}

variable "enforce" {
  description = "false logs violations. true blocks them."
  type        = bool
  default     = false
}

variable "regions" {
  description = "Regions of your workspaces."
  type        = list(string)
}

variable "compute_project_numbers" {
  description = "VPC host project, workspace projects, and the project with the workspace buckets."
  type        = list(string)
  default     = []
}

variable "data_project_numbers" {
  description = "Other projects with data that Databricks reads or writes."
  type        = list(string)
  default     = []
}

variable "compute_folder_numbers" {
  description = "Folders whose projects Databricks runs in. Read docs/use-cases.md#whole-folders first."
  type        = list(string)
  default     = []
}

variable "data_folder_numbers" {
  description = "Folders whose projects hold data that Databricks reads or writes."
  type        = list(string)
  default     = []
}

variable "excluded_project_numbers" {
  description = "Projects that must never be in the perimeter, such as the one with your Terraform state. Not checked against what a member folder holds."
  type        = list(string)
  default     = []
}

variable "restricted_services" {
  description = "Google APIs the perimeter protects. Null means the module's default, the APIs in Databricks' example ingress rule. With existing_perimeter, set it to what that perimeter protects."
  type        = list(string)
  default     = null
}

variable "vpc_accessible_services" {
  description = "Limit the Google APIs your VMs can call. Null leaves them unlimited."
  type        = list(string)
  default     = null
}

variable "classic_compute" {
  description = "Rules for clusters and SQL warehouses in your VPC."
  type = object({
    enabled              = optional(bool, true)
    workspace_creation   = optional(bool, false)
    system_tables_egress = optional(bool, false)
  })
  default = {}
}

variable "serverless" {
  description = "Rules for serverless compute. Null means none."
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

variable "bigquery_federation" {
  description = "Admit the control plane and serverless compute to BigQuery in the perimeter."
  type        = bool
  default     = false
}

variable "audit_log_delivery" {
  description = "Admit Databricks audit log delivery to these perimeter projects."
  type = object({
    project_numbers = list(string)
  })
  default = null
}

variable "access_levels" {
  description = "Named sets of public IP ranges, such as your office or VPN egress."
  type = map(object({
    title          = optional(string)
    ip_subnetworks = list(string)
  }))
  default = {}
}

variable "ingress_rules" {
  description = "Your own ingress rules: people, pipelines and other projects."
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
}

variable "egress_rules" {
  description = "Your own egress rules: projects outside the perimeter that Databricks needs."
  type = map(object({
    identities      = optional(list(string), [])
    identity_type   = optional(string)
    project_numbers = list(string)
    services        = map(list(string))
  }))
  default = {}
}

variable "staged" {
  description = "Tightening to try in dry run while the current rules stay enforced."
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
}

variable "alert_emails" {
  description = "Addresses to email when an enforced perimeter refuses a request, and when someone changes a perimeter or access level. Null skips the log bucket and the alerts."
  type        = list(string)
  default     = null
}

variable "alert_ignored_principals" {
  description = "Email addresses whose perimeter changes don't send an alert, such as your pipeline's service account. Their changes still go to the log bucket."
  type        = list(string)
  default     = []
}
