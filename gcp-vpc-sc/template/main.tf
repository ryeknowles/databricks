# One perimeter around your Databricks projects, and an alert for what it blocks.
# Copy terraform.tfvars.example to terraform.tfvars and fill it in. docs/deploy.md
# walks through it.

terraform {
  required_version = ">= 1.9"

  required_providers {
    google = {
      source  = "hashicorp/google"
      version = ">= 7.41, < 9.0"
    }
  }

  # Keep the state in a project that will never be in the perimeter, and list
  # that project in excluded_project_numbers.
  #
  # backend "gcs" {
  #   bucket = "YOUR_STATE_BUCKET"
  #   prefix = "databricks-vpc-sc"
  # }
}

# The Access Context Manager API needs a project to bill its quota to when you
# sign in as yourself. Use one outside the perimeter.
provider "google" {
  billing_project       = var.admin_project_id
  user_project_override = true
}

# An organization has at most one organization-level access policy, so create it
# only if you don't have one.
resource "google_access_context_manager_access_policy" "this" {
  count = var.access_policy_id == null ? 1 : 0

  parent = "organizations/${var.organization_id}"
  title  = "Organization policy"

  # The policy can hold other teams' perimeters too, so never delete it here.
  lifecycle {
    prevent_destroy = true
  }
}

module "perimeter" {
  source = "../modules/databricks-vpc-sc"

  access_policy_id   = var.access_policy_id != null ? var.access_policy_id : google_access_context_manager_access_policy.this[0].name
  name               = var.perimeter_name
  existing_perimeter = var.existing_perimeter
  enforce            = var.enforce

  regions                  = var.regions
  compute_project_numbers  = var.compute_project_numbers
  data_project_numbers     = var.data_project_numbers
  excluded_project_numbers = var.excluded_project_numbers
  restricted_services      = var.restricted_services
  vpc_accessible_services  = var.vpc_accessible_services

  classic_compute     = var.classic_compute
  serverless          = var.serverless
  bigquery_federation = var.bigquery_federation
  audit_log_delivery  = var.audit_log_delivery

  access_levels = var.access_levels
  ingress_rules = var.ingress_rules
  egress_rules  = var.egress_rules
  staged        = var.staged
}

module "alerts" {
  source = "../modules/violation-alerts"
  count  = var.alert_emails == null ? 0 : 1

  parent     = "organizations/${var.organization_id}"
  project_id = var.admin_project_id
  emails     = var.alert_emails
}

output "perimeter" {
  description = "Full resource name of the perimeter."
  value       = module.perimeter.perimeter_name
}

output "status" {
  description = "What the perimeter does now."
  value       = var.enforce ? "ENFORCED: requests that break a rule are refused." : "DRY RUN: requests that break a rule are logged, not refused."
}

output "ingress_policies" {
  description = "The ingress rules, for review."
  value       = module.perimeter.ingress_policies
}

output "egress_policies" {
  description = "The egress rules, for review."
  value       = module.perimeter.egress_policies
}
