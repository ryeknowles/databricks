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
