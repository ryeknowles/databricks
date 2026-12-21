# Creates the endpoint that serverless compute uses to reach Google APIs.
# Run it as a Databricks account admin. The steps, in order, are in
# docs/serverless.md#option-b-a-dedicated-private-endpoint.

terraform {
  required_version = ">= 1.9"

  required_providers {
    databricks = {
      source  = "databricks/databricks"
      version = ">= 1.147.0"
    }
  }
}

provider "databricks" {
  host       = "https://accounts.gcp.databricks.com"
  account_id = var.databricks_account_id
}

variable "databricks_account_id" {
  description = "Your Databricks account ID, from the account console."
  type        = string
}

variable "region" {
  description = "Region of the workspaces that will use the endpoint."
  type        = string
}

variable "network_connectivity_config_id" {
  description = "Existing network connectivity configuration to add the endpoint to. Null creates one."
  type        = string
  default     = null
}

variable "google_apis" {
  description = "Google APIs to reach through the endpoint. Empty means every API that supports VPC Service Controls."
  type        = list(string)
  default     = ["storage.googleapis.com"]
}

variable "enabled" {
  description = "Null for the first apply. True after the perimeter admits the endpoint."
  type        = bool
  default     = null
}

module "endpoint" {
  source = "../../modules/serverless-psc-endpoint"

  region                         = var.region
  network_connectivity_config_id = var.network_connectivity_config_id
  google_apis                    = var.google_apis
  enabled                        = var.enabled
}

output "psc_endpoint_uri" {
  description = "Add this to serverless.psc_endpoints in the perimeter configuration."
  value       = module.endpoint.psc_endpoint_uri
}

output "connection_state" {
  description = "Wait for ESTABLISHED before you use the URI."
  value       = module.endpoint.connection_state
}

output "network_connectivity_config_id" {
  description = "Attach this to each workspace in the account console."
  value       = module.endpoint.network_connectivity_config_id
}
