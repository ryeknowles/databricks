# BI tools that download large results straight from the workspace bucket.
# docs/use-cases.md#bi-tools-and-cloud-fetch

access_levels = {
  bi_servers = {
    title          = "BI server egress"
    ip_subnetworks = ["198.51.100.10/32"]
  }
}

ingress_rules = {
  # The downloads use signed URLs. Google checks the account that signed the URL,
  # not the person downloading. The network source and the single read method are
  # what limit this rule. To name the signing account instead of ANY_IDENTITY,
  # see docs/operate.md#name-the-callers-of-a-broad-rule.
  "cloud-fetch-downloads" = {
    identity_type        = "ANY_IDENTITY"
    source_access_levels = ["bi_servers"]
    project_numbers      = ["222222222222"] # the project with the workspace bucket
    services             = { "storage.googleapis.com" = ["google.storage.objects.get"] }
  }
}
