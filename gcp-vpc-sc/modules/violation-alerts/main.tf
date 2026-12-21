# Sends every VPC Service Controls denial, enforced and dry run, to one log
# bucket, and emails you when an enforced one appears.
#
# The bucket must be in a project outside the perimeter. People who are blocked
# by the perimeter can't read logs inside it, which is exactly when they need to.

terraform {
  required_version = ">= 1.9"

  required_providers {
    google = {
      source  = "hashicorp/google"
      version = ">= 7.41, < 9.0"
    }
  }
}

variable "parent" {
  description = "Where to collect denials from: organizations/ORG_NUMBER or folders/FOLDER_NUMBER."
  type        = string

  validation {
    condition     = can(regex("^(organizations|folders)/[0-9]+$", var.parent))
    error_message = "parent is organizations/ORG_NUMBER or folders/FOLDER_NUMBER."
  }
}

variable "project_id" {
  description = "ID of the project that holds the log bucket and the alert. It must be outside the perimeter."
  type        = string
}

variable "location" {
  description = "Location of the log bucket."
  type        = string
  default     = "global"
}

variable "bucket_id" {
  description = "Name of the log bucket to create."
  type        = string
  default     = "vpc-sc-denials"
}

variable "retention_days" {
  description = "Days to keep denials."
  type        = number
  default     = 90
}

variable "emails" {
  description = "Addresses to email when an enforced perimeter refuses a request. Empty creates no alert."
  type        = list(string)
  default     = []
}

locals {
  scope      = split("/", var.parent)[0]
  scope_id   = split("/", var.parent)[1]
  all_filter = "protoPayload.metadata.\"@type\"=\"type.googleapis.com/google.cloud.audit.VpcServiceControlAuditMetadata\""

  writer_identity = local.scope == "organizations" ? (
    one(google_logging_organization_sink.denials[*].writer_identity)
  ) : one(google_logging_folder_sink.denials[*].writer_identity)
}

resource "google_logging_project_bucket_config" "denials" {
  project        = var.project_id
  location       = var.location
  bucket_id      = var.bucket_id
  retention_days = var.retention_days
  description    = "VPC Service Controls denials, enforced and dry run."
}

resource "google_logging_organization_sink" "denials" {
  count = local.scope == "organizations" ? 1 : 0

  name             = var.bucket_id
  org_id           = local.scope_id
  destination      = "logging.googleapis.com/${google_logging_project_bucket_config.denials.id}"
  include_children = true
  filter           = local.all_filter
}

resource "google_logging_folder_sink" "denials" {
  count = local.scope == "folders" ? 1 : 0

  name             = var.bucket_id
  folder           = local.scope_id
  destination      = "logging.googleapis.com/${google_logging_project_bucket_config.denials.id}"
  include_children = true
  filter           = local.all_filter
}

resource "google_project_iam_member" "sink_writer" {
  project = var.project_id
  role    = "roles/logging.bucketWriter"
  member  = local.writer_identity
}

resource "google_logging_metric" "enforced" {
  count = length(var.emails) > 0 ? 1 : 0

  project     = var.project_id
  bucket_name = google_logging_project_bucket_config.denials.id
  name        = "vpc-sc-enforced-denials"
  description = "Requests that an enforced perimeter refused."
  filter      = "${local.all_filter} AND NOT protoPayload.metadata.dryRun=true"

  metric_descriptor {
    metric_kind = "DELTA"
    value_type  = "INT64"

    labels {
      key         = "principal"
      value_type  = "STRING"
      description = "Who called. Google redacts some callers."
    }
    labels {
      key         = "service"
      value_type  = "STRING"
      description = "The API that was called."
    }
    labels {
      key         = "reason"
      value_type  = "STRING"
      description = "The violationReason."
    }
  }

  label_extractors = {
    principal = "EXTRACT(protoPayload.authenticationInfo.principalEmail)"
    service   = "EXTRACT(protoPayload.serviceName)"
    reason    = "EXTRACT(protoPayload.metadata.violationReason)"
  }
}

resource "google_monitoring_notification_channel" "email" {
  for_each = toset(var.emails)

  project      = var.project_id
  display_name = "VPC-SC denials: ${each.value}"
  type         = "email"
  labels       = { email_address = each.value }
}

resource "google_monitoring_alert_policy" "enforced" {
  count = length(var.emails) > 0 ? 1 : 0

  project      = var.project_id
  display_name = "VPC-SC: request refused"
  combiner     = "OR"

  conditions {
    display_name = "An enforced perimeter refused a request"

    condition_threshold {
      filter          = "metric.type=\"logging.googleapis.com/user/${google_logging_metric.enforced[0].name}\" AND resource.type=\"logging_bucket\""
      comparison      = "COMPARISON_GT"
      threshold_value = 0
      duration        = "0s"

      # One incident per project, caller, API and reason. A single blocked
      # console page can make dozens of calls.
      aggregations {
        alignment_period     = "60s"
        per_series_aligner   = "ALIGN_SUM"
        cross_series_reducer = "REDUCE_SUM"
        group_by_fields = [
          "resource.label.source_resource_container",
          "metric.label.principal",
          "metric.label.service",
          "metric.label.reason",
        ]
      }

      trigger {
        count = 1
      }
    }
  }

  alert_strategy {
    auto_close = "1800s"
  }

  notification_channels = [for c in google_monitoring_notification_channel.email : c.id]

  documentation {
    mime_type = "text/markdown"
    content   = <<-EOT
      A VPC Service Controls perimeter refused `$${metric.label.principal}` calling
      `$${metric.label.service}` in **$${resource.label.source_resource_container}**
      (`$${metric.label.reason}`).

      Find the entry in the `${var.bucket_id}` log bucket in project
      `${var.project_id}`, decide whether the caller should have access, and only
      then add a rule. See docs/troubleshooting.md in the repository this
      configuration came from.
    EOT
  }
}

output "log_bucket" {
  description = "Full name of the log bucket that collects denials."
  value       = google_logging_project_bucket_config.denials.id
}

output "read_command" {
  description = "Command that lists the last week of denials."
  value       = "gcloud logging read --project=${var.project_id} --bucket=${var.bucket_id} --location=${var.location} --view=_AllLogs --freshness=7d --format=json"
}
