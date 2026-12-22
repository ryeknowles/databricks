# Administrators from the office, analysts from a VPC, and a CI/CD pipeline.
# docs/use-cases.md#people-and-pipelines

access_levels = {
  office = {
    title          = "Office and VPN egress"
    ip_subnetworks = ["203.0.113.0/24"]
  }
}

ingress_rules = {
  "platform-admins-from-office" = {
    identities           = ["group:platform-admins@example.com"]
    source_access_levels = ["office"]
    services             = { "*" = ["*"] }
  }

  "analysts-from-corporate-vpc" = {
    identities      = ["group:analysts@example.com"]
    source_projects = ["666666666666"] # the project with the analysts' VPC
    project_numbers = ["333333333333"]
    services = {
      "storage.googleapis.com"  = ["*"]
      "bigquery.googleapis.com" = ["*"]
    }
  }

  # From anywhere, so it names what the pipeline manages and leaves out data:
  # no BigQuery, and buckets but not the objects in them.
  "terraform-pipeline" = {
    identities    = ["serviceAccount:terraform@my-cicd.iam.gserviceaccount.com"]
    from_anywhere = true
    services = {
      "cloudresourcemanager.googleapis.com" = ["*"]
      "compute.googleapis.com"              = ["*"]
      "iam.googleapis.com"                  = ["*"]
      "serviceusage.googleapis.com"         = ["*"]
      "storage.googleapis.com" = [
        "google.storage.buckets.create",
        "google.storage.buckets.get",
        "google.storage.buckets.getIamPolicy",
        "google.storage.buckets.list",
        "google.storage.buckets.setIamPolicy",
        "google.storage.buckets.update",
      ]
    }
  }
}
