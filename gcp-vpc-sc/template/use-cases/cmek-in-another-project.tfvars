# Customer-managed keys in a central KMS project outside the perimeter.
# docs/use-cases.md#customer-managed-keys-in-another-project

egress_rules = {
  # Start with any identity, limited to one project and one API. To name the
  # callers instead, see docs/operate.md#name-the-callers-of-a-broad-rule.
  "customer-managed-keys" = {
    identity_type   = "ANY_IDENTITY"
    project_numbers = ["555555555555"] # the KMS project
    services        = { "cloudkms.googleapis.com" = ["*"] }
  }
}
