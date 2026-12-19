output "perimeter_name" {
  description = "Full resource name of the perimeter."
  value       = coalesce(local.existing_perimeter_name, one(google_access_context_manager_service_perimeter.this[*].name))
}

output "enforced" {
  description = "Whether the perimeter blocks requests, or only logs what it would block."
  value       = var.enforce
}

output "access_level_names" {
  description = "Full names of the access levels this module created, by key."
  value       = { for k in keys(var.access_levels) : k => local.access_level_names[k] }
}

output "ingress_policies" {
  description = "Ingress rules in the perimeter API's format, to review or to pass to gcloud."
  value = [for title, r in local.ingress.enforced : {
    title = title
    ingressFrom = merge(
      length(r.identities) > 0 ? { identities = r.identities } : {},
      r.identity_type != null ? { identityType = r.identity_type } : {},
      { sources = [for s in r.sources : merge(
        s.kind == "resource" ? { resource = s.name } : {},
        s.kind == "access_level" ? { accessLevel = s.name } : {},
        s.kind == "psc_endpoint" ? { pscEndpoint = { forwardingRule = s.name } } : {},
      )] },
    )
    ingressTo = {
      resources  = [for n in r.projects : "projects/${n}"]
      operations = [for s, methods in r.services : merge({ serviceName = s }, s == "*" ? {} : { methodSelectors = [for m in methods : { method = m }] })]
    }
  }]
}

output "egress_policies" {
  description = "Egress rules in the perimeter API's format, to review or to pass to gcloud."
  value = [for title, r in local.egress.enforced : {
    title = title
    egressFrom = merge(
      length(r.identities) > 0 ? { identities = r.identities } : {},
      r.identity_type != null ? { identityType = r.identity_type } : {},
    )
    egressTo = {
      resources  = [for n in r.projects : "projects/${n}"]
      operations = [for s, methods in r.services : merge({ serviceName = s }, s == "*" ? {} : { methodSelectors = [for m in methods : { method = m }] })]
    }
  }]
}
