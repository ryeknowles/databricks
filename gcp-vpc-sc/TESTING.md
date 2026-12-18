# What was tested

This says how far to trust each part. Where something is untested, your dry run is the test.

## Tested live

In an enforced perimeter around a us-central1 workspace on classic compute, between October and December 2026. That perimeter was built by hand-written Terraform with the same kinds of rule, before this module existed.

| What | Result |
|---|---|
| Control plane, Unity Catalog and asset project rules | Clusters start, stop and restart; job clusters run |
| Classic compute to data in the same perimeter | Managed tables and BigQuery reads and writes work with no extra rule |
| System tables from classic compute | Work with no rule for the system tables project |
| Cloud SQL federation from classic compute | Works. It isn't a Google API call |
| Pipeline admitted by identity from any network | Terraform runs from hosted runners |
| Administrators admitted by an access level | Work from the listed address, refused elsewhere |
| Background maintenance without a serverless rule | Refused at the workspace bucket, as described in [Serverless compute](docs/serverless.md#serverless-runs-even-if-you-only-use-classic) |
| Network Connectivity Center spoke across the perimeter | Refused until an egress rule for `NetworksService.Get` was added |
| Egress to a project in another organization | Refused, with no entry in our logs |
| Denials in a log bucket outside the perimeter, and the alert | Work |

That perimeter used **one** control plane rule that covered every project, every API and the audit log delivery projects, as in Databricks' example.

## Not tested live

| What | Based on |
|---|---|
| **This module and template, applied to a real organization** | Plans against the real Google provider, and the tests below. They've never been applied, so neither has the [rollback](docs/deploy.md#roll-back) |
| Splitting the control plane rule into compute and data, with only Cloud Storage and BigQuery for data | Our narrowing of [Databricks' example](https://docs.databricks.com/gcp/en/security/network/classic/private-service-connect#configure-vpc-service-controls-optional). [How to widen it](docs/classic.md#if-you-need-to-widen-it) |
| A separate rule for audit log delivery, limited to its service account | Our narrowing. The account is from [Databricks' setup guide](https://docs.databricks.com/gcp/en/admin/account-settings/audit-log-delivery) |
| Dropping Compute Engine for serverless-only workspaces | Our narrowing |
| Serverless folder rules | [Databricks' documentation](https://docs.databricks.com/gcp/en/security/network/serverless-network-security/serverless-firewall-config) |
| Regional serverless folders (`folder_scope = "regional"`) | Databricks' [folder table](https://docs.databricks.com/gcp/en/resources/ip-domain-region). Databricks [recommends the all-regions folder](https://docs.databricks.com/gcp/en/security/network/serverless-network-security/serverless-firewall-config), which is the default in the examples |
| Workspace service accounts in the serverless rule | Inferred from the refused maintenance calls above |
| Dedicated endpoints for serverless | [Databricks' documentation](https://docs.databricks.com/gcp/en/security/network/serverless-network-security/pl-google-apis) and the Terraform provider's |
| Regions other than us-central1 | Databricks' list of project numbers |
| Customer-managed keys in another project | Google's rules. A rule like this was in place in the live perimeter, but we didn't confirm which identities use it |
| Two perimeters, Cloud Fetch, audit log delivery, creating workspaces, sharing | Documentation |
| VPC accessible services with Databricks | Google's documentation |
| Adding the rules to an existing perimeter with `render_gcloud.py --merge-with`, its etag check and its undo | The [gcloud reference](https://cloud.google.com/sdk/gcloud/reference/access-context-manager/perimeters/dry-run/update) and gcloud's source code for `dry-run update` and `dry-run enforce`, and the tests below on sample perimeters |

If you test one of these, please open an issue with what you saw. Remove project numbers, emails and workspace IDs first.

## Automated checks

`scripts/check.sh` runs on every push. It uses no credentials and creates nothing.

- The module's rules for each setting, and the mistakes it must reject.
- With nothing staged, the enforced configuration equals the dry run.
- The template plans with the example values and with each use-case file.
- The `gcloud` renderer and the Terraform module produce the same rules.
- Merged into an existing perimeter, the renderer keeps the owner's rules and replaces only its own.
- The denial summary names the right cause for each kind of denial.
- Links between the documents work.

Every Monday, a workflow compares the project numbers and folder IDs with Databricks' page.
