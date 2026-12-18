terraform {
  required_version = ">= 1.9"

  required_providers {
    google = {
      source = "hashicorp/google"
      # 7.41 is the first release whose documentation covers Private Service
      # Connect endpoints as ingress sources.
      version = ">= 7.41, < 9.0"
    }
  }
}
