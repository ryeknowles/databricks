# Use cases

Each section says when to use it, what to add to `terraform.tfvars`, and what to check. The linked files are complete blocks to paste. Terraform refuses a variables file that sets the same variable twice ("Attribute redefined"), so keep one block for each variable: if yours already has it, merge the two. `ingress_rules` and `egress_rules` are maps: put all your rules in one map each.

| Compute | Data and keys | People and tools |
|---|---|---|
| [Classic compute only](#classic-compute-only) | [Data lake in its own perimeter](#data-lake-in-its-own-perimeter) | [People and pipelines](#people-and-pipelines) |
| [Classic and serverless](#classic-and-serverless) | [BigQuery federation](#bigquery-federation) | [BI tools and Cloud Fetch](#bi-tools-and-cloud-fetch) |
| [Serverless only](#serverless-only) | [Customer-managed keys in another project](#customer-managed-keys-in-another-project) | [Creating workspaces inside the perimeter](#creating-workspaces-inside-the-perimeter) |
| [Serverless through a dedicated endpoint](#serverless-through-a-dedicated-endpoint) | [Audit log delivery](#audit-log-delivery) | [Sharing data with other organizations](#sharing-data-with-other-organizations) |
| | [Projects in an Assured Workloads folder](#projects-in-an-assured-workloads-folder) | |

## Classic compute only

**When:** all clusters and SQL warehouses run in your VPC, and serverless is turned off.

**Add:** [`use-cases/classic-only.tfvars`](../template/use-cases/classic-only.tfvars)

**Check:** start a cluster from stopped, and run a query on a managed table.

**Watch for:** background maintenance still runs on serverless compute. Without a serverless rule it's refused. [What to do about it](serverless.md#serverless-runs-even-if-you-only-use-classic).

## Classic and serverless

**When:** the usual case. Clusters in your VPC, plus serverless SQL warehouses, notebooks or jobs on the same data.

**Add:** [`use-cases/classic-and-serverless.tfvars`](../template/use-cases/classic-and-serverless.tfvars)

**Check:** read the same table from a cluster and from a serverless warehouse, then run `LIST 'gs://BUCKET/PATH'` on the warehouse.

**Watch for:** new storage credentials. Add each one to the list before you use it.

## Serverless only

**When:** no compute in your VPC.

**Add:** [`use-cases/serverless-only.tfvars`](../template/use-cases/serverless-only.tfvars)

This drops the egress rule and the control plane's access to Compute Engine, because there are no VMs. If the workspace uses Databricks [default storage](https://docs.databricks.com/gcp/en/storage/default-storage) and has no bucket in your project, leave `compute_project_numbers` empty and list only data projects.

**Check:** query a table in your own bucket, and validate an external location.

**Watch for:** the perimeter can't limit where serverless compute sends data. Add [serverless egress control](https://docs.databricks.com/gcp/en/security/network/serverless-network-security/network-policies).

## Serverless through a dedicated endpoint

**When:** your policy doesn't allow admitting infrastructure that other companies share. Needs the Enterprise plan.

**Add:** [`use-cases/serverless-private-endpoint.tfvars`](../template/use-cases/serverless-private-endpoint.tfvars), after you create the endpoint.

**Follow:** [Option B, step by step](serverless.md#option-b-a-dedicated-private-endpoint). The order of the steps matters.

## Data lake in its own perimeter

**When:** the data already has a perimeter, or other platforms use it and you don't want Databricks' rules to apply to them.

**Use:** [`examples/separate-data-perimeter`](../examples/separate-data-perimeter) instead of `template/`.

```mermaid
flowchart LR
  subgraph dbx["Databricks"]
    sl["Serverless compute"]
    cp["Control plane"]
  end
  subgraph c["Compute perimeter"]
    vpc["Clusters"]
  end
  subgraph d["Data perimeter"]
    lake[("Data lake")]
  end
  vpc -- "egress rule here<br/>and ingress rule there" --> lake
  sl -- "ingress rule" --> lake
  cp -- "ingress rule" --> lake
```

Clusters cross both lines, so they need a rule in each perimeter: egress from compute, and ingress to data. If only one exists, the request is still refused. Serverless compute and the control plane start outside both, so they need only the ingress rule.

If another team owns the data perimeter, send them the `data` part of the example's `rules` output.

**Enforce in this order:** the compute perimeter, then the data perimeter, with the [tests](deploy.md#3-read-the-dry-run-log) after each. While the data perimeter is in dry run, its log shows you the ingress side on its own.

**Check:** read from a cluster and from serverless. They use different rules.

## BigQuery federation

**When:** you query BigQuery tables through Lakehouse Federation.

| Where the dataset is | Classic compute | Serverless compute |
|---|---|---|
| Inside the perimeter | No extra rule | [`use-cases/bigquery-federation.tfvars`](../template/use-cases/bigquery-federation.tfvars) |
| Outside the perimeter | [`use-cases/bigquery-in-another-project.tfvars`](../template/use-cases/bigquery-in-another-project.tfvars) | No rule: both ends are outside. If the dataset is in someone else's perimeter, they need to admit you |

`bigquery_federation = true` also lets the control plane reach BigQuery in your data projects, which Databricks lists as needed for federation. The rule for your compute projects has BigQuery already, as Databricks' example rule does. The identity is the service account whose key is in the connection, so add it to `serverless.other_identities`.

**Check:** query a table. Don't rely on **Test connection**: Databricks says it [doesn't use the BigQuery Storage API](https://docs.databricks.com/gcp/en/query-federation/bigquery), which is what reads the rows.

**Watch for:**

- The BigQuery **job** must run in a project inside the perimeter, or one an egress rule allows. The job runs in the connection's project, so check that too.
- Public datasets such as `bigquery-public-data` are outside. Clusters need an egress rule for them.
- BigQuery [Standard edition can't read data in a perimeter](https://cloud.google.com/vpc-service-controls/docs/supported-products#table_bigquery).

## Customer-managed keys in another project

**When:** a central security project holds the Cloud KMS keys for your workspace, disks or buckets, and it's outside the perimeter.

**Add:** [`use-cases/cmek-in-another-project.tfvars`](../template/use-cases/cmek-in-another-project.tfvars)

The rule starts with `ANY_IDENTITY`, because the calls can come from Google's service agents as well as Databricks. It's limited to one project and one API. When the dry-run log shows the callers, name them instead.

If the key project can be inside the perimeter, you don't need the rule.

**Check:** start a cluster, write a table, and upload a file to the workspace.

## Audit log delivery

**When:** Databricks [delivers audit logs](https://docs.databricks.com/gcp/en/admin/account-settings/audit-log-delivery) to a bucket in the perimeter.

**Add:** [`use-cases/audit-log-delivery.tfvars`](../template/use-cases/audit-log-delivery.tfvars)

The rule admits one identity, `log-delivery@databricks-prod-master.iam.gserviceaccount.com`, from the delivery projects of your regions, to Cloud Storage only. You still need to grant that service account access to the bucket.

**Check:** new files arrive in the bucket. Delivery [begins up to an hour](https://docs.databricks.com/gcp/en/admin/account-settings/audit-log-delivery) after you set it up, and events typically arrive within an hour after that.

## Projects in an Assured Workloads folder

**When:** your Databricks projects sit in an [Assured Workloads](https://cloud.google.com/assured-workloads/docs/overview) folder, for example one with a US data boundary.

The folder sets organization policies on everything in it, such as the locations and APIs that can be used. It doesn't create a perimeter. For FedRAMP High and IL4, Google [recommends](https://cloud.google.com/assured-workloads/docs/configure-vpc-sc) a VPC Service Controls perimeter around the regulated environment. This module puts projects in the perimeter, so list the folder's projects in `compute_project_numbers` and `data_project_numbers` as usual. VPC Service Controls can also [hold folders as members](https://cloud.google.com/vpc-service-controls/docs/release-notes), which this module doesn't do.

**Add:** nothing specific to Assured Workloads. Check these instead:

- **Protected services.** Google says to restrict the services that are in scope for the folder. The folder's `gcp.restrictServiceUsage` policy lists the APIs it allows:

  ```bash
  gcloud org-policies describe gcp.restrictServiceUsage --effective --folder=FOLDER_NUMBER
  ```

  The list can lag. Google adds BigQuery to a new folder only after an internal process, and then you [allow it](https://cloud.google.com/assured-workloads/docs/supported-products) with **Review Available Updates**. In the new folder tested here, BigQuery wasn't on the list yet. Keep `bigquery.googleapis.com` in `restricted_services` if you use BigQuery or may later.
- **The admin project stays outside the folder.** The folder's location policy applies to the log bucket too. A US Data Boundary folder refused a log bucket in `global`, the alert module's default. The admin project is outside the perimeter anyway; keep it outside the folder as well.
- **Domain restricted sharing.** If your organization limits which domains can be granted roles, allow [Databricks' customer ID, `C01p0oudw`](https://docs.databricks.com/gcp/en/getting-started/free-trial#requirements), as well as your own, on the workspace and data projects. Databricks grants roles to its service accounts in the workspace project, and you grant your storage credentials' service accounts roles on your buckets.

**Tested:** in a free US Data Boundary folder, a classic workspace (Databricks-managed VPC, us-east4) was created in a project in the folder. The template was applied around that project and a data project in the same folder, then enforced. Classic reads and writes and serverless SQL warehouse reads worked. Details in [TESTING.md](../TESTING.md).

**Check:** the folder's policies only restrict what's inside it. Databricks' control plane and serverless compute run in Databricks' projects, outside both the folder and the perimeter, so the rules in this repository decide what they can reach. Whether that meets your regime is for your compliance team to decide.

**Watch for:** Premium data boundaries, such as IL4 or FedRAMP High, add controls that the free US Data Boundary doesn't, such as who can provide support. The test here didn't cover them.

## People and pipelines

**When:** always, in some form. Without these rules, enforcing locks out your own team.

**Add:** [`use-cases/people-and-pipelines.tfvars`](../template/use-cases/people-and-pipelines.tfvars), with only the rules you need.

| Caller | Rule on | Why |
|---|---|---|
| Administrators on the office network or VPN | Access level with the public egress addresses, plus a group | Both who and where are checked |
| People or tools in another VPC, or on-premises through Interconnect or VPN into one | `source_projects` with that VPC's project | Google sees the VPC, not a public address. A plain range such as `10.0.0.0/8` in an access level doesn't match: private IPv4 ranges [need the VPC network named too](https://cloud.google.com/access-context-manager/docs/create-basic-access-level), which this module doesn't build, so it rejects them |
| CI/CD on hosted runners | The pipeline's service account, `from_anywhere = true` | The addresses change. This relies on the identity alone, so use keyless sign-in, and set `services` to the APIs the pipeline calls: `{"*" = ["*"]}` would admit every API for that identity from anywhere |
| CI/CD on your own runners | Access level or `source_projects` | Tighter than the row above |

**Check:** each person opens a bucket in the console from where they normally work. Run the pipeline end to end.

**Watch for:**

- If the office's public address changes, every administrator loses access at once. Fix the access level; that's possible from anywhere.
- Some VPN and secure web gateway services run on Google Cloud. In the test here, requests through one reached Google from the VPN service's own Google Cloud project: the denial log showed that project as the `source`, with `NETWORK_NOT_IN_SAME_SERVICE_PERIMETER`, as well as a public `callerIp`. Check that an IP-based access level matches such requests before you rely on it.
- Roles such as Organization Administrator, or Owner on the organization, don't bypass a perimeter.
- Google redacts some callers in denial logs, so a `NO_MATCHING_ACCESS_LEVEL` entry may not name the person.

## BI tools and Cloud Fetch

**When:** Power BI, Tableau or another JDBC or ODBC client returns small results but fails or hangs on large ones.

For results over 1 MB, [the ODBC and JDBC drivers download files straight from the workspace bucket](https://docs.databricks.com/gcp/en/integrations/odbc/capability) with signed URLs. This is Cloud Fetch. The download comes from the client's network, not from Databricks, so the perimeter must admit that network.

**Add:** [`use-cases/bi-tools-cloud-fetch.tfvars`](../template/use-cases/bi-tools-cloud-fetch.tfvars)

The rule allows `ANY_IDENTITY`, because Google doesn't support the narrower identity types [for signed URLs](https://cloud.google.com/vpc-service-controls/docs/supported-products#table_storage). What limits it is the source network, the single project, and the single read method.

**Or turn it off** in the client, with `EnableQueryResultDownload=0`. Results then come through Databricks, more slowly, and you need no rule. This is the better choice for laptops on changing networks.

**Check:** fetch a result of more than 1 MB.

## Creating workspaces inside the perimeter

**When:** you create a workspace in a project that's already in an enforced perimeter.

**Add:** [`use-cases/create-workspaces.tfvars`](../template/use-cases/create-workspaces.tfvars)

Databricks creates workspaces from its us-central1 control plane, whatever the workspace's region. This setting admits those projects as well.

**Remove it** when the workspace is running. If your workspaces are in us-central1, it changes nothing, because those projects are already admitted.

**Easier:** create the workspace first and add its project to the perimeter afterwards, with [`staged`](operate.md#add-a-project).

**After:** add the new workspace's service account to `serverless.workspace_service_accounts`, and its region to `regions` if it's new.

## Sharing data with other organizations

**When:** you share tables from buckets in the perimeter through OpenSharing (Delta Sharing).

Recipients read your buckets [directly, with temporary credentials or pre-signed URLs](https://docs.databricks.com/gcp/en/opensharing/create-share). Their compute is outside your perimeter, so it's refused. This hasn't been tested here. The choices:

| Choice | Trade-off |
|---|---|
| **Share from a separate project outside the perimeter** (recommended) | You copy the shared tables there. The perimeter stays simple |
| Admit the recipient's network | Like the [Cloud Fetch](#bi-tools-and-cloud-fetch) rule, with the recipient's addresses, also allowing `google.storage.objects.list`. You depend on their network |
| Admit their serverless compute | The folder rule already covers the source. List the identity that an enforced test's denial log shows |

When you **receive** a share, clusters in the perimeter read the provider's bucket. That's egress, and needs an `egress_rules` entry for the provider's project number.
