# BI tools that download large results straight from the workspace bucket.
# docs/use-cases.md#bi-tools-and-cloud-fetch

access_levels = {
  bi_servers = {
    title          = "BI server egress"
    ip_subnetworks = ["198.51.100.10/32"]
  }
}

ingress_rules = {
  # The downloads use signed URLs, so the caller isn't one of your users.
  # Google's workaround for signed URLs is ANY_IDENTITY; the network source and
  # the single read method are what limit this rule.
  "cloud-fetch-downloads" = {
    identity_type        = "ANY_IDENTITY"
    source_access_levels = ["bi_servers"]
    project_numbers      = ["222222222222"] # the project with the workspace bucket
    services             = { "storage.googleapis.com" = ["google.storage.objects.get"] }
  }
}
