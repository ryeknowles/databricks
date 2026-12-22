# Classic compute

Clusters and classic or pro SQL warehouses run as VMs in your VPC, so they're inside the perimeter. They need three things: the control plane let in, a way out to Databricks' files, and a network path to Google APIs.

```hcl
regions                 = ["us-central1"]
compute_project_numbers = ["111111111111", "222222222222"] # VPC host, workspace
data_project_numbers    = ["333333333333"]

classic_compute = {
  enabled = true
}
```

## The rules

### In: `databricks-control-plane`

The control plane creates VMs, manages the workspace bucket and checks permissions in your compute projects.

| | |
|---|---|
| Who | `ANY_IDENTITY` |
| From | The region's control plane VPC host projects and its Unity Catalog project |
| To | `compute_project_numbers` |
| APIs | Cloud Storage, Compute Engine, Service Usage, Cloud Logging, Resource Manager, IAM, Cloud KMS, BigQuery; all methods |

This is Databricks' [documented example](https://docs.databricks.com/gcp/en/security/network/classic/private-service-connect#configure-vpc-service-controls-optional), without the parts you may not need: audit log delivery, serverless compute and the us-central1 projects for workspace creation are each a separate setting.

**Why `ANY_IDENTITY`?** Databricks documents it that way. The calls are made by several identities, including your workspace's service account, your storage credentials, and whoever creates the workspace. The rule is limited by its source, which is Databricks' own control plane projects, and by IAM.

### In: `databricks-control-plane-data`

Unity Catalog checks external locations and volumes in your data projects. Same sources, but only Cloud Storage, plus BigQuery if `bigquery_federation` is on.

Databricks' example gives the control plane every API in the list for data projects too. This is narrower, because data projects have no VMs or workspace bucket to manage. If your dry-run log shows the control plane calling another API there, add it with an [`ingress_rules`](#if-you-need-to-widen-it) entry.

### Out: `databricks-managed-resources`

| | |
|---|---|
| Who | `ANY_IDENTITY` |
| To | The asset project and the region's control plane VPC host projects |
| APIs | Cloud Storage, all methods; Compute Engine, only `InstancesService.BulkInsert` |

Clusters can't start without it.

This rule, and `databricks-system-tables` if you turn it on, are where data could leave through a Databricks rule: code on a cluster could write to a bucket in those Databricks-owned projects if it had IAM access to one. They're Databricks' projects, so your users shouldn't. It's still the reason to restrict the rule to these projects and never to `*`.

### Reading your data

If the data project is in the same perimeter, clusters need no rule. Both ends are inside.

## The network path

A perimeter checks requests. It doesn't route them. Databricks recommends sending Google API traffic to the [restricted VIP](https://docs.databricks.com/gcp/en/security/network/classic/firewall#allow-google-apis), which answers only for APIs that support VPC Service Controls. Without it, code on a cluster can call Google APIs that no perimeter can protect.

You need all of these in the VPC:

1. Private Google Access on the subnet.
2. A private DNS zone for `googleapis.com`, with `*.googleapis.com` pointing to `restricted.googleapis.com` (`199.36.153.4/30`).
3. Firewall rules that allow egress to `199.36.153.4/30`, and on TCP 443 to `34.126.0.0/18`.
4. Routes to both ranges.

Databricks' [firewall guide](https://docs.databricks.com/gcp/en/security/network/classic/firewall) has the commands. A [Private Service Connect endpoint with the `vpc-sc` bundle](https://cloud.google.com/vpc/docs/configure-private-service-connect-apis) does the same job with an address of your own.

### Limit which APIs VMs can call

Optional. [VPC accessible services](https://cloud.google.com/vpc-service-controls/docs/vpc-accessible-services) refuses any API that's not on a list, for VMs in the perimeter:

```hcl
vpc_accessible_services = ["RESTRICTED-SERVICES"] # only the APIs the perimeter protects
```

It affects every VM in those projects, not only clusters. Add it to a working perimeter through a dry run, not on day one: set `staged.vpc_accessible_services` first, which changes the dry run only, and read the dry-run log for `SERVICE_NOT_ALLOWED_FROM_VPC`. Google writes those entries in the project that owns the VPC network: with Shared VPC, the host project. Once it's clean, move the list to `vpc_accessible_services` and remove `staged.vpc_accessible_services`. The module refuses an empty list, which would allow no API at all. That the dry run logs these denials hasn't been tested here, so try it in a dev perimeter too.

## Things to know

- **Creating a workspace is different.** It also needs the us-central1 control plane, whatever your region. See [Creating workspaces inside the perimeter](use-cases.md#creating-workspaces-inside-the-perimeter).
- **Custom containers and packages.** If clusters pull images or packages from Artifact Registry, and you protect `artifactregistry.googleapis.com`, the registry's project must be inside, or have an egress rule. PyPI and Maven aren't Google APIs, so the perimeter doesn't affect them; your firewall does.
- **System tables.** In a live us-central1 test, classic compute needed no rule for them. If your dry-run log shows egress to the system tables project, set `classic_compute.system_tables_egress = true`, or with gcloud add `--system-tables-egress`.
- **Classic-only workspaces still run serverless jobs in the background.** Read [this](serverless.md#serverless-runs-even-if-you-only-use-classic) before you decide that you don't need serverless rules.

## If you need to widen it

Use your own rule, so that the module's rules stay as documented:

```hcl
ingress_rules = {
  "control-plane-kms-in-data-project" = {
    identity_type   = "ANY_IDENTITY"
    source_projects = ["68422481410", "85638097580", "52212564371"] # from docs/regions.md
    project_numbers = ["333333333333"]
    services        = { "cloudkms.googleapis.com" = ["*"] }
  }
}
```
