# Plans the template with the example values. scripts/check.sh runs this once on
# its own and once for each file in use-cases/. Nothing is created.
#
#   terraform test -var-file=terraform.tfvars.example
#   terraform test -var-file=terraform.tfvars.example -var-file=use-cases/classic-only.tfvars

mock_provider "google" {}

run "plans_in_dry_run" {
  command = plan

  assert {
    condition     = startswith(output.status, "DRY RUN")
    error_message = "The example values must not enforce anything."
  }
  assert {
    condition     = length(output.ingress_policies) > 0
    error_message = "The perimeter should have ingress rules."
  }
  assert {
    condition     = alltrue([for p in output.ingress_policies : length(p.ingressFrom.sources) > 0])
    error_message = "Every ingress rule needs a source."
  }
}

run "plans_enforced" {
  command = plan
  variables {
    enforce = true
  }

  assert {
    condition     = startswith(output.status, "ENFORCED")
    error_message = "enforce = true should enforce the perimeter."
  }
}

run "shows_staged_rules_only_when_they_differ" {
  command = plan

  assert {
    condition     = output.staged_ingress_policies == null && output.staged_egress_policies == null
    error_message = "With nothing staged there's nothing more to review."
  }
}

run "shows_what_staged_changes" {
  command = plan
  variables {
    staged = { remove_rules = ["databricks-control-plane"] }
  }

  assert {
    condition     = !contains([for p in output.staged_ingress_policies : p.title], "databricks-control-plane")
    error_message = "The staged rules should leave out the removed rule."
  }
}
