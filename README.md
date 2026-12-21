# Databricks on Google Cloud

Tools, Terraform templates and tested reference implementations for running Databricks on Google Cloud privately. Each folder stands on its own, with its own README, tests and MIT license.

| Folder | What it is |
|---|---|
| [`gcp-vpc-sc`](gcp-vpc-sc/) | VPC Service Controls for Databricks: a Terraform template and guide that puts Databricks and its data behind a perimeter, for classic and serverless compute, tested in dry run and then enforced |
| [`gcp-psc-browser-tunnel`](gcp-psc-browser-tunnel/) | Open a workspace that accepts only front-end Private Service Connect traffic in the browser on your own computer, through a small jump VM and Identity-Aware Proxy. macOS, Linux and Windows |
| [`gcp-gha-terraform`](gcp-gha-terraform/) | Keyless Terraform from GitHub Actions for classic-compute workspaces with Private Service Connect, when the Databricks account signs in through its own identity provider. Reference implementation and test record |

Each folder was a repository of its own until December 2026 (`ryeknowles/databricks-<folder>`), and its commit history came with it: `git log -- <folder>` shows it.

## License

[MIT](LICENSE).
