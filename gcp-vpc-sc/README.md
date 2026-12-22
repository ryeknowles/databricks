# VPC Service Controls for Databricks on Google Cloud

A Terraform template and guide for putting Databricks and its data behind a [VPC Service Controls](https://cloud.google.com/vpc-service-controls/docs/overview) perimeter, for classic and serverless compute.

With a perimeter in place, a stolen key or an over-broad IAM grant isn't enough to read your buckets from a network you haven't allowed. The request must also come from somewhere you allow. Databricks runs partly outside your projects, so the perimeter needs rules for it. This repository builds those rules, tests them without blocking anything, and then enforces them.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/overview-dark.svg">
  <img src="docs/overview.svg" width="960" alt="A perimeter around your classic clusters, data lake and workspace bucket. Clusters read the data lake with no rule. Serverless compute, the Databricks control plane, and your admins and pipelines come in through ingress rules. Clusters reach Databricks' managed files through an egress rule. A stolen credential used from any other network is refused at the perimeter.">
</picture>

## Start here

| You want to | Read |
|---|---|
| Understand what a perimeter does, and what it doesn't | [Concepts](docs/concepts.md) |
| Gather what you need and make three decisions | [Plan](docs/plan.md) |
| Deploy it: dry run, test, enforce, roll back | [Deploy](docs/deploy.md) |
| Add the rules to a perimeter you already have | [Existing perimeter](docs/shared-perimeter.md) |
| See the rules for clusters in your VPC | [Classic compute](docs/classic.md) |
| See the rules for serverless, and choose between its two options | [Serverless compute](docs/serverless.md) |
| Copy the configuration for a specific case | [Use cases](docs/use-cases.md) |
| Fix a `Request is prohibited by organization's policy` error | [Troubleshooting](docs/troubleshooting.md) |
| Keep it working after launch | [Operate](docs/operate.md) |
| Look up a project number or folder ID | [Regions](docs/regions.md) |

## Quick start

This creates a perimeter in **dry run**. It logs what would be blocked, and blocks nothing.

You need Terraform 1.9 or later, the Access Context Manager Admin role on your Google Cloud organization, Service Usage Consumer (or another role with `serviceusage.services.use`) on the admin project, and the [project numbers](docs/plan.md#2-fill-in-the-worksheet) of your Databricks projects. The email alert also needs [logging roles](docs/plan.md#3-get-access); set `alert_emails = null` to skip it.

```bash
git clone https://github.com/ryeknowles/databricks.git
cd databricks/gcp-vpc-sc/template
cp terraform.tfvars.example terraform.tfvars   # then replace every value
# Create a state bucket in a project outside the perimeter, list that project in
# excluded_project_numbers, and uncomment the backend in main.tf to use the bucket.

gcloud auth application-default login
terraform init
terraform plan -out=plan
terraform apply plan
```

Keep the state in that bucket from the first apply: rolling back runs through Terraform, and needs the state, maybe from another machine.

Then use Databricks normally for a few days, [read the dry-run log](docs/deploy.md#3-read-the-dry-run-log), fix what it shows, and [enforce](docs/deploy.md#5-enforce).

No Terraform? [`scripts/render_gcloud.py`](scripts/render_gcloud.py) writes the same rules as YAML and prints the `gcloud` commands ([Deploy with gcloud](docs/deploy.md#deploy-with-gcloud)). For files a security team reviews first, add `--annotate`: it comments every Databricks project and account, and writes entries to switch on later ([Annotated files](docs/deploy.md#annotated-files)). Then check the files with [`scripts/check_rules.py`](scripts/check_rules.py), which uses gcloud's own parser.

## Use cases

Each has a ready-made block for `terraform.tfvars`.

| Use case | Configuration |
|---|---|
| [Classic compute only](docs/use-cases.md#classic-compute-only) | [`classic-only.tfvars`](template/use-cases/classic-only.tfvars) |
| [Classic and serverless](docs/use-cases.md#classic-and-serverless) | [`classic-and-serverless.tfvars`](template/use-cases/classic-and-serverless.tfvars) |
| [Serverless only](docs/use-cases.md#serverless-only) | [`serverless-only.tfvars`](template/use-cases/serverless-only.tfvars) |
| [Serverless through a dedicated endpoint](docs/use-cases.md#serverless-through-a-dedicated-endpoint) | [`serverless-private-endpoint.tfvars`](template/use-cases/serverless-private-endpoint.tfvars) |
| [Data lake in its own perimeter](docs/use-cases.md#data-lake-in-its-own-perimeter) | [`examples/separate-data-perimeter`](examples/separate-data-perimeter) |
| [BigQuery federation](docs/use-cases.md#bigquery-federation) | [`bigquery-federation.tfvars`](template/use-cases/bigquery-federation.tfvars) |
| [Customer-managed keys in another project](docs/use-cases.md#customer-managed-keys-in-another-project) | [`cmek-in-another-project.tfvars`](template/use-cases/cmek-in-another-project.tfvars) |
| [Audit log delivery](docs/use-cases.md#audit-log-delivery) | [`audit-log-delivery.tfvars`](template/use-cases/audit-log-delivery.tfvars) |
| [Whole folders](docs/use-cases.md#whole-folders) | [`whole-folders.tfvars`](template/use-cases/whole-folders.tfvars) |
| [People and pipelines](docs/use-cases.md#people-and-pipelines) | [`people-and-pipelines.tfvars`](template/use-cases/people-and-pipelines.tfvars) |
| [BI tools and Cloud Fetch](docs/use-cases.md#bi-tools-and-cloud-fetch) | [`bi-tools-cloud-fetch.tfvars`](template/use-cases/bi-tools-cloud-fetch.tfvars) |
| [Creating workspaces inside the perimeter](docs/use-cases.md#creating-workspaces-inside-the-perimeter) | [`create-workspaces.tfvars`](template/use-cases/create-workspaces.tfvars) |
| [Sharing data with other organizations](docs/use-cases.md#sharing-data-with-other-organizations) | Guidance only |

## What's in the repository

| Path | What it is |
|---|---|
| [`template/`](template) | The configuration to copy: one perimeter, its rules, and two alerts |
| [`modules/databricks-vpc-sc/`](modules/databricks-vpc-sc) | The perimeter module. It knows Databricks' project numbers for all 15 regions and rejects common mistakes at plan time |
| [`modules/violation-alerts/`](modules/violation-alerts) | Collects denials and perimeter changes in a log bucket outside the perimeter, and emails you |
| [`modules/serverless-psc-endpoint/`](modules/serverless-psc-endpoint) | A private endpoint from serverless compute to Google APIs |
| [`examples/`](examples) | Two perimeters, and the serverless endpoint |
| [`scripts/summarize_violations.py`](scripts/summarize_violations.py) | Groups the denial log and says what each group probably is |
| [`scripts/render_gcloud.py`](scripts/render_gcloud.py) | The same rules as YAML, for `gcloud`, for a new perimeter or merged into one you have |
| [`scripts/update_regions.py`](scripts/update_regions.py) | Rereads Databricks' page of project numbers. A weekly workflow runs it and fails if they changed |
| [`scripts/check.sh`](scripts/check.sh) | Runs every test, without credentials |

## Before you rely on it

- **Start in dry run, whatever this guide says.** Databricks' documentation says the controls a deployment needs [vary and can change over time](https://docs.databricks.com/gcp/en/lakehouse-architecture/deployment-guide/network), and that it doesn't offer a fixed least-privilege configuration with an SLA. Your dry-run log is the real test, except for serverless compute: the dry run [may not log](docs/serverless.md#test-serverless-rules-enforced) requests from serverless SQL warehouses, so test serverless rules enforced instead.
- **Not everything here has been tested live.** [TESTING.md](TESTING.md) says what was tested, what comes from documentation only, and what's narrower than Databricks' own example.
- This is a community project. It isn't an official Databricks or Google product, and neither supports it.

## Sources and credit

The rules follow Databricks' documentation for [classic compute](https://docs.databricks.com/gcp/en/security/network/classic/private-service-connect), [serverless folder IDs](https://docs.databricks.com/gcp/en/security/network/serverless-network-security/serverless-firewall-config) and [private connectivity to Google APIs](https://docs.databricks.com/gcp/en/security/network/serverless-network-security/pl-google-apis), and Google's [ingress and egress rule reference](https://cloud.google.com/vpc-service-controls/docs/ingress-egress-rules).

Thanks to Bhavin Kukadia, whose [guide to configuring VPC Service Controls for Databricks on Google Cloud](https://github.com/bhavink/databricks/blob/master/gcpdb4u/security/Configure-VPC-SC.md) prompted this project.

[MIT license](LICENSE)
