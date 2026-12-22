# A private endpoint from Databricks serverless compute to Google APIs, dedicated
# to your Databricks account. Its URI goes in the perimeter's ingress rule.
#
# Set this wherever Terraform runs, including CI. The provider's default
# implementation of the resource doesn't support Google API targets:
#
#   DATABRICKS_TF_ENABLED_PF_RESOURCES=databricks_mws_ncc_private_endpoint_rule

terraform {
  required_version = ">= 1.9"

  required_providers {
    databricks = {
      source  = "databricks/databricks"
      version = ">= 1.147.0"
    }
  }
}

variable "region" {
  description = "Region of the workspaces that will use the endpoint."
  type        = string
}

variable "name" {
  description = "Name of the network connectivity configuration to create. Ignored if network_connectivity_config_id is set."
  type        = string
  default     = "vpc-sc"
}

variable "network_connectivity_config_id" {
  description = "Use an existing network connectivity configuration in the same region instead of creating one. A workspace can have only one, so use the one it already has."
  type        = string
  default     = null
}

variable "google_apis" {
  description = "Google APIs to reach through the endpoint. An empty list means every API that supports VPC Service Controls."
  type        = list(string)
  default     = ["storage.googleapis.com"]
}

variable "enabled" {
  description = "Leave null for the first apply. Set true only after the endpoint is in the perimeter's ingress rule: enabling it moves serverless traffic to the endpoint."
  type        = bool
  default     = null
}

resource "databricks_mws_network_connectivity_config" "this" {
  count = var.network_connectivity_config_id == null ? 1 : 0

  name   = var.name
  region = var.region
}

resource "databricks_mws_ncc_private_endpoint_rule" "google_apis" {
  network_connectivity_config_id = coalesce(
    var.network_connectivity_config_id,
    one(databricks_mws_network_connectivity_config.this[*].network_connectivity_config_id),
  )
  enabled = var.enabled

  gcp_endpoint {
    all_vpc_sc_services = length(var.google_apis) == 0 ? true : null

    dynamic "google_api_endpoints" {
      for_each = length(var.google_apis) == 0 ? [] : [1]
      content {
        endpoints = var.google_apis
      }
    }
  }
}

output "psc_endpoint_uri" {
  description = "Add this to serverless.psc_endpoints in the perimeter configuration. If it's empty after the first apply, apply again once connection_state is ESTABLISHED."
  value       = one(databricks_mws_ncc_private_endpoint_rule.google_apis.gcp_endpoint[*].psc_endpoint_uri)
}

output "connection_state" {
  description = "ESTABLISHED once the endpoint is ready to use."
  value       = databricks_mws_ncc_private_endpoint_rule.google_apis.connection_state
}

output "network_connectivity_config_id" {
  description = "Attach this configuration to each workspace in the account console."
  value       = databricks_mws_ncc_private_endpoint_rule.google_apis.network_connectivity_config_id
}
