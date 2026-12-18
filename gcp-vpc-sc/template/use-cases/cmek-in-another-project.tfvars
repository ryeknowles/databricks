# Customer-managed keys in a central KMS project outside the perimeter.
# docs/use-cases.md#customer-managed-keys-in-another-project

egress_rules = {
  "customer-managed-keys" = {
    identity_type   = "ANY_IDENTITY"
    project_numbers = ["555555555555"] # the KMS project
    services        = { "cloudkms.googleapis.com" = ["*"] }
  }
}
