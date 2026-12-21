resource "google_access_context_manager_access_level" "this" {
  for_each = var.access_levels

  parent = "accessPolicies/${var.access_policy_id}"
  name   = local.access_level_names[each.key]
  title  = coalesce(each.value.title, each.key)

  basic {
    conditions {
      ip_subnetworks = each.value.ip_subnetworks
    }
  }

  # A level can't be deleted while a perimeter still names it.
  lifecycle {
    create_before_destroy = true
  }
}

resource "google_access_context_manager_service_perimeter" "this" {
  # None when the rules go into someone else's perimeter (existing.tf).
  count = var.existing_perimeter == null ? 1 : 0

  parent         = "accessPolicies/${var.access_policy_id}"
  name           = "accessPolicies/${var.access_policy_id}/servicePerimeters/${var.name}"
  title          = coalesce(var.title, var.name)
  description    = var.description
  perimeter_type = "PERIMETER_TYPE_REGULAR"

  # Keeps the dry run separate from the enforced configuration. Without it
  # the two are always the same and var.staged couldn't work.
  use_explicit_dry_run_spec = true

  # spec is the dry run and is always present. status is what's enforced. They
  # are written out twice because a dynamic block can't choose its own name.
  spec {
    resources           = [for n in concat(local.configs.dry_run.compute, local.configs.dry_run.data) : "projects/${n}"]
    restricted_services = local.configs.dry_run.services

    dynamic "vpc_accessible_services" {
      for_each = var.vpc_accessible_services == null ? [] : [1]
      content {
        enable_restriction = true
        allowed_services   = var.vpc_accessible_services
      }
    }

    dynamic "ingress_policies" {
      for_each = local.ingress.dry_run
      content {
        title = ingress_policies.key
        ingress_from {
          identities    = length(ingress_policies.value.identities) > 0 ? ingress_policies.value.identities : null
          identity_type = ingress_policies.value.identity_type
          dynamic "sources" {
            for_each = ingress_policies.value.sources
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
          resources = [for n in ingress_policies.value.projects : "projects/${n}"]
          dynamic "operations" {
            for_each = ingress_policies.value.services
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
    }

    dynamic "egress_policies" {
      for_each = local.egress.dry_run
      content {
        title = egress_policies.key
        egress_from {
          identities    = length(egress_policies.value.identities) > 0 ? egress_policies.value.identities : null
          identity_type = egress_policies.value.identity_type
        }
        egress_to {
          resources = [for n in egress_policies.value.projects : "projects/${n}"]
          dynamic "operations" {
            for_each = egress_policies.value.services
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
    }
  }

  dynamic "status" {
    for_each = var.enforce ? [1] : []
    content {
      resources           = [for n in concat(local.configs.enforced.compute, local.configs.enforced.data) : "projects/${n}"]
      restricted_services = local.configs.enforced.services

      dynamic "vpc_accessible_services" {
        for_each = var.vpc_accessible_services == null ? [] : [1]
        content {
          enable_restriction = true
          allowed_services   = var.vpc_accessible_services
        }
      }

      dynamic "ingress_policies" {
        for_each = local.ingress.enforced
        content {
          title = ingress_policies.key
          ingress_from {
            identities    = length(ingress_policies.value.identities) > 0 ? ingress_policies.value.identities : null
            identity_type = ingress_policies.value.identity_type
            dynamic "sources" {
              for_each = ingress_policies.value.sources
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
            resources = [for n in ingress_policies.value.projects : "projects/${n}"]
            dynamic "operations" {
              for_each = ingress_policies.value.services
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
      }

      dynamic "egress_policies" {
        for_each = local.egress.enforced
        content {
          title = egress_policies.key
          egress_from {
            identities    = length(egress_policies.value.identities) > 0 ? egress_policies.value.identities : null
            identity_type = egress_policies.value.identity_type
          }
          egress_to {
            resources = [for n in egress_policies.value.projects : "projects/${n}"]
            dynamic "operations" {
              for_each = egress_policies.value.services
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
      }
    }
  }

  depends_on = [google_access_context_manager_access_level.this, terraform_data.checks]
}

# Earlier versions had no count. This keeps their state.
moved {
  from = google_access_context_manager_service_perimeter.this
  to   = google_access_context_manager_service_perimeter.this[0]
}
