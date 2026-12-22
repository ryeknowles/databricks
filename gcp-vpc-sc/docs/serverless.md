# Serverless compute

Serverless SQL warehouses, notebooks, jobs and pipelines run in Databricks' projects. They're outside your perimeter, so every read of your data needs an ingress rule.

There are two ways to say where they come from. Both are generally available.

| | Option A: serverless folder | Option B: dedicated endpoint |
|---|---|---|
| Source in the rule | `folders/507406462483`, or a regional folder | Your endpoint's URI |
| Who else shares it | Other Databricks customers | Nobody |
| Plan | Any with serverless compute | Enterprise |
| Work | One setting | Create an endpoint, admit it, turn it on, attach it to workspaces |

**Start with option A and named service accounts.** Move to option B if your policy forbids admitting shared infrastructure.

Some guides list a *regional serverless project number*, or numbers from a network connectivity configuration. The example rule on Databricks' [classic Private Service Connect page](https://docs.databricks.com/gcp/en/security/network/classic/private-service-connect#configure-vpc-service-controls-optional) still does. Use the folder instead: folder IDs [replaced the project numbers](https://docs.databricks.com/gcp/en/release-notes/product/2026/december) when they became generally available, and Databricks describes them as [a stable folder hierarchy](https://docs.databricks.com/gcp/en/resources/ip-domain-region).

## Option A: the serverless folder

```hcl
serverless = {
  folder_scope = "all"
  storage_credential_service_accounts = [
    "db-uc-credential-example@uc-uscentral1.iam.gserviceaccount.com",
  ]
  workspace_service_accounts = [
    "db-1234567890123456@prod-gcp-us-central1.iam.gserviceaccount.com",
  ]
}
```

This adds `databricks-serverless-folder`:

| | |
|---|---|
| Who | The service accounts you list |
| From | `folders/507406462483`, all regions. With `folder_scope = "regional"`, the folder of each region in `regions` |
| To | Every project in the perimeter |
| APIs | Cloud Storage, plus BigQuery if `bigquery_federation` is on |

Databricks recommends the all-regions folder. Regional folders are tighter, at the cost of a change when you add a region. In a December 2026 test, serverless SQL warehouse reads worked with regional folders in us-central1 and us-east4; for other regions, [test them enforced](#test-serverless-rules-enforced) first.

### Which identities?

| Identity | Used for | How to find it |
|---|---|---|
| **Storage credential** | Unity Catalog tables, volumes and external locations | Catalog > Connect > Credentials > your credential |
| **Workspace service account** | The workspace bucket, including Databricks' own maintenance | `db-WORKSPACE_ID@prod-gcp-REGION.iam.gserviceaccount.com` |
| **BigQuery connection** | BigQuery federation | The `client_email` in the connection's key |

Databricks documents the storage credential as the way to narrow this rule. The workspace service account comes from live testing, described [below](#serverless-runs-even-if-you-only-use-classic).

Remember to add each new storage credential here **before** you use it, or serverless queries on it fail while classic ones work.

### The folder isn't the whole story

The control plane [isn't in the serverless folder](https://docs.databricks.com/gcp/en/security/network/serverless-network-security/serverless-firewall-config). Checking an external location or uploading a file to a volume still comes from the region's control plane projects. The module always adds those rules, so this matters only if you write rules by hand: a folder rule alone gives you queries that work and external locations that fail validation.

## Option B: a dedicated private endpoint

Databricks creates a Private Service Connect endpoint from serverless compute to Google APIs, for your account only. You admit that endpoint instead of the folder.

**You need:** the Enterprise plan on every workspace that uses it, and a Databricks account admin. If the option isn't there, an account admin may have to turn on **Outbound (serverless) GCP Private Link to Google APIs** under **Previews** in the account console.

The order matters. Turning on the endpoint moves serverless traffic to it, so the perimeter must admit it first.

```mermaid
sequenceDiagram
  participant D as Databricks account
  participant P as Your perimeter
  D->>D: 1. Create the rule (disabled)
  D-->>D: Wait for ESTABLISHED
  D->>P: 2. Copy the endpoint URI into serverless.psc_endpoints
  P-->>P: Wait up to 30 minutes
  D->>D: 3. Enable the rule, attach it to the workspaces
  D->>P: 4. Test, then remove folder_scope
```

**1. Create the endpoint.** In the [account console](https://docs.databricks.com/gcp/en/security/network/serverless-network-security/pl-google-apis), or with [`examples/serverless-psc-endpoint`](../examples/serverless-psc-endpoint):

```bash
cd examples/serverless-psc-endpoint
cp terraform.tfvars.example terraform.tfvars   # replace the values
export DATABRICKS_TF_ENABLED_PF_RESOURCES=databricks_mws_ncc_private_endpoint_rule

terraform init
terraform apply
```

The environment variable is required. Without it, the Databricks provider uses an older implementation that doesn't support Google APIs.

A workspace can use only one network connectivity configuration. If it already has one, set `network_connectivity_config_id` to add the endpoint to that one.

Run `terraform apply -refresh-only` until `connection_state` is `ESTABLISHED`.

**2. Admit it.** Put `psc_endpoint_uri` in the perimeter's configuration, and apply. If you're moving from option A, keep `folder_scope` for now:

```hcl
serverless = {
  folder_scope  = "all" # remove in step 4
  psc_endpoints = ["projects/EXAMPLE/global/forwardingRules/EXAMPLE"]

  storage_credential_service_accounts = ["..."]
  workspace_service_accounts          = ["..."]
}
```

Wait up to 30 minutes.

**3. Turn it on.** Set `enabled = true` in the endpoint's `terraform.tfvars` and apply. Then attach the network connectivity configuration to each workspace: account console > **Workspaces** > your workspace > **Update Workspace** > **Network Connectivity Configuration**. Most changes reach serverless compute within 10 minutes, but it [can take up to 24 hours](https://docs.databricks.com/gcp/en/security/network/serverless-network-security/pl-google-apis).

**4. Test, then drop the folder.** Prove the endpoint works on its own in an [enforced test perimeter](#test-serverless-rules-enforced) that admits the endpoint and not the folder. A staged removal in dry run isn't a test here, because the dry run [may not log serverless requests](#test-serverless-rules-enforced). When the test passes, delete `folder_scope`, apply, and watch the denial log. Databricks doesn't document whether its background maintenance uses your endpoint, so watch for the workspace service accounts in particular.

### Which Google APIs?

The endpoint module's `google_apis` defaults to Cloud Storage. Add `bigquery.googleapis.com` if you federate BigQuery. An empty list covers every API that supports VPC Service Controls.

## Test serverless rules enforced

In a December 2026 test, the dry run logged none of the requests that serverless SQL warehouses made, in three setups: a perimeter with only a dry run and no serverless rule, an enforced perimeter with the folder rule removed from its dry run with `staged`, and an enforced perimeter whose dry run had no serverless rule at all. Enforcing refused the same requests at once, and the denial log showed them. The dry run did log classic clusters and people. An earlier test, in November 2026, did log serverless requests in a dry run, so the behaviour isn't consistent.

So test the serverless rule enforced, on something nobody else uses:

1. Create a test project with a bucket. In Databricks, add an external location for the bucket, with one of the storage credentials the rule names.
2. Put a perimeter around only that project, with the same serverless rule, and enforce it. Keep it apart from the real one: a project can be in only one regular perimeter, and the template manages one perimeter per state. With Terraform, use a second copy of `template/` with its own state, `access_policy_id` set to your policy's number (left null, the copy tries to create a second policy for the organization), `perimeter_name = "serverless_test"`, `compute_project_numbers = []`, the test project as its only `data_project_numbers`, `alert_emails = null` and `enforce = true`. With gcloud, generate the files with `--name serverless_test --data-project TEST_PROJECT_NUMBER`, your `--region` and the same serverless flags, then run the printed commands through `dry-run enforce`.
3. Read and write a table on the bucket from a serverless SQL warehouse, a serverless notebook and a serverless job. Then read the [denial log](deploy.md#3-read-the-dry-run-log): enforced denials appear within minutes.
4. When it passes, put the same rule in the real perimeter before you enforce it.

The workspace bucket is in the workspace's own project, so a test project can't cover it. List the workspace service account in the rule anyway. In the test here, a new workspace's serverless SQL warehouse failed until it was in the rule.

## Serverless runs even if you only use classic

Databricks runs some maintenance for you on serverless compute:

- [**Predictive optimization**](https://docs.databricks.com/gcp/en/optimizations/predictive-optimization) runs `OPTIMIZE`, `VACUUM` and `ANALYZE` on Unity Catalog managed tables.
- **Cleanup of dropped managed tables** was seen doing the same in live testing.

In a live perimeter with no serverless rule, both were refused at the workspace bucket. The caller was the workspace service account, `db-WORKSPACE_ID@prod-gcp-REGION`, and the source was a project that isn't on Databricks' list. Queries on classic compute weren't affected. The signs were a burst of denials that nobody had started, and tables that didn't get optimized.

Databricks doesn't document which workspace's serverless compute runs it, so admit it for every workspace that can see your managed catalogs.

Choose one:

| Choice | How |
|---|---|
| **Let it run** (recommended) | Set `serverless` with `folder_scope`, and list only `workspace_service_accounts` and the storage credentials of your managed catalogs |
| Don't run it | [Turn off predictive optimization](https://docs.databricks.com/gcp/en/optimizations/predictive-optimization) for the account, catalog or schema. Dropped tables may still be cleaned up this way |

## Other resources

Serverless compute reaches things that aren't Google APIs, such as a Cloud SQL database or a SaaS service, from [published IP addresses](https://docs.databricks.com/gcp/en/security/network/serverless-network-security/serverless-firewall-config#outbound-ip-addresses-for-other-resources) or through private endpoints. The perimeter isn't involved. Those addresses change, and Databricks asks you to automate the update.

To control where serverless compute can **send** data, use [serverless egress control](https://docs.databricks.com/gcp/en/security/network/serverless-network-security/network-policies). Your perimeter can't.
