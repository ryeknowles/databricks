# Sends every VPC Service Controls denial, enforced and dry run, and every change
# to a perimeter or access level to one log bucket. Emails you when an enforced
# perimeter refuses a request, and when someone changes the configuration.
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
  description = "Where to collect from: organizations/ORG_NUMBER or folders/FOLDER_NUMBER. A folder gets denials only: Google logs perimeter changes in the organization."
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
  description = "Days to keep the entries."
  type        = number
  default     = 90
}

variable "ignored_principals" {
  description = "Email addresses of principals whose changes don't send an alert, such as the service account of the pipeline that applies the perimeter. Their changes still go to the log bucket. Leave empty to be told about every change, including your own applies."
  type        = list(string)
  default     = []

  validation {
    condition     = alltrue([for p in var.ignored_principals : can(regex("^[^@\\s\"]+@[^@\\s\"]+$", p))])
    error_message = "ignored_principals are email addresses, without a prefix such as serviceAccount:."
  }
}

variable "emails" {
  description = "Addresses to email when an enforced perimeter refuses a request, and when someone changes a perimeter or access level. Empty creates no alerts."
  type        = list(string)
  default     = []
}

locals {
  scope      = split("/", var.parent)[0]
  scope_id   = split("/", var.parent)[1]
  all_filter = "protoPayload.metadata.\"@type\"=\"type.googleapis.com/google.cloud.audit.VpcServiceControlAuditMetadata\""

  # Every write to the Access Context Manager API: perimeters, access levels,
  # policies, and who may change them. In this language OR binds tighter than AND,
  # so the parentheses matter.
  change_filter = "logName:\"cloudaudit.googleapis.com%2Factivity\" AND protoPayload.serviceName=\"accesscontextmanager.googleapis.com\""
  sink_filter   = local.scope == "organizations" ? "(${local.all_filter}) OR (${local.change_filter})" : local.all_filter

  read_flags = "--project=${var.project_id} --bucket=${var.bucket_id} --location=${var.location} --view=_AllLogs --freshness=7d"

  alert_on_changes = local.scope == "organizations" && length(var.emails) > 0

  writer_identity = local.scope == "organizations" ? (
    one(google_logging_organization_sink.denials[*].writer_identity)
  ) : one(google_logging_folder_sink.denials[*].writer_identity)
}

resource "google_logging_project_bucket_config" "denials" {
  project        = var.project_id
  location       = var.location
  bucket_id      = var.bucket_id
  retention_days = var.retention_days
  description    = "VPC Service Controls denials, enforced and dry run, and changes to perimeters."
}

resource "google_logging_organization_sink" "denials" {
  count = local.scope == "organizations" ? 1 : 0

  name             = var.bucket_id
  org_id           = local.scope_id
  destination      = "logging.googleapis.com/${google_logging_project_bucket_config.denials.id}"
  include_children = true
  filter           = local.sink_filter
}

resource "google_logging_folder_sink" "denials" {
  count = local.scope == "folders" ? 1 : 0

  name             = var.bucket_id
  folder           = local.scope_id
  destination      = "logging.googleapis.com/${google_logging_project_bucket_config.denials.id}"
  include_children = true
  filter           = local.sink_filter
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

resource "google_logging_metric" "changes" {
  count = local.alert_on_changes ? 1 : 0

  project     = var.project_id
  bucket_name = google_logging_project_bucket_config.denials.id
  name        = "vpc-sc-perimeter-changes"
  description = "Changes to perimeters, access levels and access policies, and failed attempts."

  # In a real log, each change wrote one entry, marked as both first and last, and
  # each failed attempt wrote one with no operation. An operation that writes more
  # than one entry marks its first and its last. This counts each change and each
  # failed attempt once: the first entry of an operation, or an entry with none.
  filter = join(" AND ", compact([
    local.change_filter,
    "(operation.first=true OR NOT operation.id:*)",
    length(var.ignored_principals) == 0 ? "" : "NOT (${join(" OR ", [for p in var.ignored_principals : "protoPayload.authenticationInfo.principalEmail=\"${p}\""])})",
  ]))

  metric_descriptor {
    metric_kind = "DELTA"
    value_type  = "INT64"

    labels {
      key         = "principal"
      value_type  = "STRING"
      description = "Who made the change."
    }
    labels {
      key         = "method"
      value_type  = "STRING"
      description = "What they called, for example UpdateServicePerimeter."
    }
    labels {
      key         = "target"
      value_type  = "STRING"
      description = "The perimeter, access level or policy. For a new one, the policy it's in."
    }
  }

  label_extractors = {
    principal = "EXTRACT(protoPayload.authenticationInfo.principalEmail)"
    method    = "REGEXP_EXTRACT(protoPayload.methodName, \"([^.]+)$\")"
    target    = "EXTRACT(protoPayload.resourceName)"
  }
}

resource "google_monitoring_notification_channel" "email" {
  for_each = toset(var.emails)

  project      = var.project_id
  display_name = "VPC-SC alerts: ${each.value}"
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

resource "google_monitoring_alert_policy" "changes" {
  count = local.alert_on_changes ? 1 : 0

  project      = var.project_id
  display_name = "VPC-SC: perimeter changed"
  combiner     = "OR"

  conditions {
    display_name = "Someone changed a perimeter, access level or access policy"

    condition_threshold {
      filter          = "metric.type=\"logging.googleapis.com/user/${google_logging_metric.changes[0].name}\" AND resource.type=\"logging_bucket\""
      comparison      = "COMPARISON_GT"
      threshold_value = 0
      duration        = "0s"

      # One incident per caller, call and target. One apply can make several calls.
      aggregations {
        alignment_period     = "60s"
        per_series_aligner   = "ALIGN_SUM"
        cross_series_reducer = "REDUCE_SUM"
        group_by_fields = [
          "metric.label.principal",
          "metric.label.method",
          "metric.label.target",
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
      `$${metric.label.principal}` called `$${metric.label.method}` on
      `$${metric.label.target}`, or tried to.

      Match it to a change you expected. If nobody can explain it, compare the
      perimeter with your Terraform configuration by running a plan, and treat
      the caller as compromised until you know more.

      The entries in the `${var.bucket_id}` log bucket in project
      `${var.project_id}` show the request and whether it succeeded.
    EOT
  }
}

output "log_bucket" {
  description = "Full name of the log bucket that collects denials and changes."
  value       = google_logging_project_bucket_config.denials.id
}

output "read_command" {
  description = "Command that lists the last week of denials."
  value       = "gcloud logging read '${local.all_filter}' ${local.read_flags} --format=json"
}

output "read_changes_command" {
  description = "Command that lists the last week of perimeter changes. Null for a folder."
  value       = local.scope == "organizations" ? "gcloud logging read '${local.change_filter}' ${local.read_flags} --format='table(timestamp,protoPayload.authenticationInfo.principalEmail,protoPayload.methodName,protoPayload.resourceName,protoPayload.status.message)'" : null
}
