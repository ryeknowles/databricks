# Which entries are collected, and which of them send an email.
# Run: terraform test

mock_provider "google" {}

variables {
  parent     = "organizations/123456789012"
  project_id = "security-admin"
  emails     = ["cloud-security@example.com"]
}

run "organization_collects_denials_and_changes" {
  command = plan

  assert {
    condition     = google_logging_organization_sink.denials[0].filter == "(${local.all_filter}) OR (${local.change_filter})"
    error_message = "The sink should collect both, each in parentheses: OR binds tighter than AND."
  }
  assert {
    condition     = google_logging_organization_sink.denials[0].include_children
    error_message = "Denials are logged in the projects."
  }
  assert {
    condition     = length(google_monitoring_alert_policy.enforced) == 1 && length(google_monitoring_alert_policy.changes) == 1
    error_message = "There should be an alert for denials and one for changes."
  }
}

run "metrics_dont_overlap" {
  command = plan

  assert {
    condition     = strcontains(google_logging_metric.enforced[0].filter, "VpcServiceControlAuditMetadata") && strcontains(google_logging_metric.enforced[0].filter, "NOT protoPayload.metadata.dryRun=true")
    error_message = "The denial alert should leave out the dry run."
  }
  assert {
    condition     = strcontains(google_logging_metric.changes[0].filter, "accesscontextmanager.googleapis.com") && !strcontains(google_logging_metric.changes[0].filter, "VpcServiceControlAuditMetadata")
    error_message = "The change alert should count only changes."
  }
  assert {
    condition     = endswith(google_logging_metric.changes[0].filter, " AND (operation.first=true OR NOT operation.id:*)")
    error_message = "A change that writes two entries should count once."
  }
  assert {
    condition     = strcontains(google_monitoring_alert_policy.changes[0].conditions[0].condition_threshold[0].filter, google_logging_metric.changes[0].name)
    error_message = "The change alert should read the change metric."
  }
}

run "folder_gets_denials_only" {
  command = plan
  variables {
    parent = "folders/123456789012"
  }

  assert {
    condition     = google_logging_folder_sink.denials[0].filter == local.all_filter
    error_message = "Perimeter changes are logged in the organization, never in a folder."
  }
  assert {
    condition     = length(google_monitoring_alert_policy.enforced) == 1 && length(google_monitoring_alert_policy.changes) == 0 && length(google_logging_metric.changes) == 0
    error_message = "A folder should have no change alert, because it could never fire."
  }
  assert {
    condition     = output.read_changes_command == null
    error_message = "There are no changes to read for a folder."
  }
}

run "no_emails_still_collects" {
  command = plan
  variables {
    emails = []
  }

  assert {
    condition     = strcontains(google_logging_organization_sink.denials[0].filter, "accesscontextmanager.googleapis.com")
    error_message = "The bucket should keep the changes even with nobody to email."
  }
  assert {
    condition     = length(google_monitoring_alert_policy.enforced) == 0 && length(google_monitoring_alert_policy.changes) == 0
    error_message = "Without addresses there should be no alerts."
  }
}

run "ignored_principals_send_no_change_alert" {
  command = plan
  variables {
    ignored_principals = ["deployer@admin-project.iam.gserviceaccount.com", "ana@example.com"]
  }

  assert {
    condition     = endswith(google_logging_metric.changes[0].filter, " AND NOT (protoPayload.authenticationInfo.principalEmail=\"deployer@admin-project.iam.gserviceaccount.com\" OR protoPayload.authenticationInfo.principalEmail=\"ana@example.com\")")
    error_message = "Changes by the listed principals shouldn't count."
  }
  assert {
    condition     = !strcontains(google_logging_organization_sink.denials[0].filter, "ana@example.com")
    error_message = "Their changes should still reach the log bucket."
  }
}
