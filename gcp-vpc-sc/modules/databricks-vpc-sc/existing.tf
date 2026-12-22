# With var.existing_perimeter set, the module adds its rules to a perimeter that
# someone else manages, one resource per rule, instead of creating a perimeter.
# The dry-run resources always exist; the enforced ones only with var.enforce.
# The perimeter's projects and protected services stay the owner's.

locals {
  existing_perimeter_name = var.existing_perimeter == null ? null : "accessPolicies/${var.access_policy_id}/servicePerimeters/${var.existing_perimeter}"

  existing_rules = {
    dry_run_ingress  = var.existing_perimeter == null ? {} : local.ingress.dry_run
    dry_run_egress   = var.existing_perimeter == null ? {} : local.egress.dry_run
    enforced_ingress = var.existing_perimeter == null || !var.enforce ? {} : local.ingress.enforced
    enforced_egress  = var.existing_perimeter == null || !var.enforce ? {} : local.egress.enforced
  }
}

resource "google_access_context_manager_service_perimeter_dry_run_ingress_policy" "this" {
  for_each = local.existing_rules.dry_run_ingress

  perimeter = local.existing_perimeter_name
  title     = each.key

  ingress_from {
    identities    = length(each.value.identities) > 0 ? each.value.identities : null
    identity_type = each.value.identity_type
    dynamic "sources" {
      for_each = each.value.sources
      content {
        resource     = sources.value.kind == "resource" ? sources.value.name : null
        access_level = sources.value.kind == "access_level" ? sources.value.name : null
        dynamic "psc_endpoint" {
          for_each = sources.value.kind == "psc_endpoint" ? [sources.value.name] : []
          content {
            forwarding_rule = psc_endpoint.value
          }
        }
      }
    }
  }

  ingress_to {
    resources = [for n in each.value.projects : "projects/${n}"]
    dynamic "operations" {
      for_each = each.value.services
      content {
        service_name = operations.key
        dynamic "method_selectors" {
          for_each = operations.key == "*" ? [] : operations.value
          content {
            method = method_selectors.value
          }
        }
      }
    }
  }

  depends_on = [google_access_context_manager_access_level.this]
}

resource "google_access_context_manager_service_perimeter_ingress_policy" "this" {
  for_each = local.existing_rules.enforced_ingress

  perimeter = local.existing_perimeter_name
  title     = each.key

  ingress_from {
    identities    = length(each.value.identities) > 0 ? each.value.identities : null
    identity_type = each.value.identity_type
    dynamic "sources" {
      for_each = each.value.sources
      content {
        resource     = sources.value.kind == "resource" ? sources.value.name : null
        access_level = sources.value.kind == "access_level" ? sources.value.name : null
        dynamic "psc_endpoint" {
          for_each = sources.value.kind == "psc_endpoint" ? [sources.value.name] : []
          content {
            forwarding_rule = psc_endpoint.value
          }
        }
      }
    }
  }

  ingress_to {
    resources = [for n in each.value.projects : "projects/${n}"]
    dynamic "operations" {
      for_each = each.value.services
      content {
        service_name = operations.key
        dynamic "method_selectors" {
          for_each = operations.key == "*" ? [] : operations.value
          content {
            method = method_selectors.value
          }
        }
      }
    }
  }

  # Enforce only what has been in the dry run.
  # Enforced rules go in once the whole dry run is written, ingress and egress.
  depends_on = [
    google_access_context_manager_service_perimeter_dry_run_ingress_policy.this,
    google_access_context_manager_service_perimeter_dry_run_egress_policy.this,
  ]
}

resource "google_access_context_manager_service_perimeter_dry_run_egress_policy" "this" {
  for_each = local.existing_rules.dry_run_egress

  perimeter = local.existing_perimeter_name
  title     = each.key

  egress_from {
    identities    = length(each.value.identities) > 0 ? each.value.identities : null
    identity_type = each.value.identity_type
  }

  egress_to {
    resources = [for n in each.value.projects : "projects/${n}"]
    dynamic "operations" {
      for_each = each.value.services
      content {
        service_name = operations.key
        dynamic "method_selectors" {
          for_each = operations.key == "*" ? [] : operations.value
          content {
            method = method_selectors.value
          }
        }
      }
    }
  }
}

resource "google_access_context_manager_service_perimeter_egress_policy" "this" {
  for_each = local.existing_rules.enforced_egress

  perimeter = local.existing_perimeter_name
  title     = each.key

  egress_from {
    identities    = length(each.value.identities) > 0 ? each.value.identities : null
    identity_type = each.value.identity_type
  }

  egress_to {
    resources = [for n in each.value.projects : "projects/${n}"]
    dynamic "operations" {
      for_each = each.value.services
      content {
        service_name = operations.key
        dynamic "method_selectors" {
          for_each = operations.key == "*" ? [] : operations.value
          content {
            method = method_selectors.value
          }
        }
      }
    }
  }

  # Enforced rules go in once the whole dry run is written, ingress and egress.
  depends_on = [
    google_access_context_manager_service_perimeter_dry_run_ingress_policy.this,
    google_access_context_manager_service_perimeter_dry_run_egress_policy.this,
  ]
}

# Checks that apply in both modes, so they can't sit on the perimeter resource.
resource "terraform_data" "checks" {
  lifecycle {
    precondition {
      condition     = length(local.unknown_staged_rules) == 0
      error_message = "staged.remove_rules names rules that don't exist: ${join(", ", local.unknown_staged_rules)}. The perimeter has: ${join(", ", concat(keys(local.ingress.enforced), keys(local.egress.enforced)))}."
    }
  }
}
