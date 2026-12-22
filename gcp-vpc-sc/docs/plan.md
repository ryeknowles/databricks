# Plan

Three decisions and one worksheet. Do this before you touch a perimeter: most outages come from a caller nobody wrote down.

## 1. Make three decisions

### One perimeter or two?

| | One perimeter | Two perimeters |
|---|---|---|
| Contains | Databricks projects and data projects | Databricks in one, data lake in the other |
| Choose it when | Databricks is the main user of the data, or you're starting out | The data lake already has a perimeter, or other platforms use it too |
| Classic compute to data | No rule needed | A rule in each perimeter |
| Configuration | [`template/`](../template) | [`examples/separate-data-perimeter`](../examples/separate-data-perimeter) |

**Recommended: one perimeter**, unless the data already has its own. A project can be in only one enforced perimeter.

### How does serverless compute get in?

| | Option A: serverless folder | Option B: dedicated endpoint |
|---|---|---|
| What you admit | A folder of Databricks projects, shared by its customers | A Private Service Connect endpoint only your workspaces can use |
| Databricks plan | Any with serverless compute | Enterprise |
| Set up in | Google Cloud only | Databricks account console or Terraform, then Google Cloud |
| Limits | None of its own | 10 private endpoints per region, 20 network connectivity configurations per region, 50 workspaces each |
| Needs identities to be tight | Yes | Recommended |

**Recommended: option A with named service accounts** to start, then option B if your policy forbids admitting shared infrastructure. You can run both during the move. Details: [Serverless compute](serverless.md).

If you don't use serverless, read [Serverless runs even if you only use classic](serverless.md#serverless-runs-even-if-you-only-use-classic) before you set it to `null`.

### Which APIs to protect?

**Recommended: the default list**, which holds the APIs that Databricks' example ingress rule allows: Cloud Storage, BigQuery, Compute Engine, Cloud KMS, IAM, Cloud Logging, Service Usage and Resource Manager. Add more later, through a dry run.

Google lists perimeter support for two of them, IAM and Resource Manager, as [Preview](https://cloud.google.com/vpc-service-controls/docs/supported-products): "not fully supported for production environments" (checked December 2026). If your policy rules out Preview features, set `restricted_services` without `iam.googleapis.com` and `cloudresourcemanager.googleapis.com`.

Protecting Cloud Logging, Resource Manager and Service Usage affects people as well as Databricks: the Google Cloud console calls them on many pages. If that's too much at first, start with `storage.googleapis.com` and `bigquery.googleapis.com`, which hold the data.

## 2. Fill in the worksheet

### Projects

| Item | Variable | Value |
|---|---|---|
| VPC host project | `compute_project_numbers` | |
| Each workspace's project | `compute_project_numbers` | |
| Project with the workspace buckets, if different | `compute_project_numbers` | |
| Data lake and BigQuery projects | `data_project_numbers` | |
| Whole folders of either kind, if you use them | `compute_folder_numbers`, `data_folder_numbers`. [Read this first](use-cases.md#whole-folders) | |
| Terraform state project | `excluded_project_numbers` | |
| Admin project for logs and alerts | `admin_project_id` (the ID) | |

Perimeters use project **numbers**. To find them:

```bash
gcloud projects describe PROJECT_ID --format='value(projectNumber)'
```

- **Shared VPC:** put the host project in the same perimeter as its service projects. Google warns that requests can [fail otherwise](https://cloud.google.com/vpc-service-controls/docs/troubleshooting).
- **This template's perimeter holds whole projects.** Everything else in these projects is affected too. Look for other workloads in them now.
- **Never include the project with your Terraform state.** If the perimeter blocks the state bucket, Terraform can't undo it. `excluded_project_numbers` makes the plan fail if someone lists it. It can't see inside a [folder](use-cases.md#whole-folders), so check that yourself.
- **Keep the admin project outside.** People who are locked out need to read the denial log.

### Databricks

| Item | Variable | Where to find it |
|---|---|---|
| Workspace regions | `regions` | Account console > Workspaces |
| Workspace service accounts | `serverless.workspace_service_accounts` | `db-WORKSPACE_ID@prod-gcp-REGION.iam.gserviceaccount.com`. The ID is the number in the workspace URL |
| Storage credential service accounts | `serverless.storage_credential_service_accounts` | Catalog > Connect > Credentials > your credential |
| BigQuery connection service accounts | `serverless.other_identities` | The `client_email` in the connection's key |

List every storage credential, including the ones for external locations:

```bash
databricks storage-credentials list -o json | jq -r '.[].databricks_gcp_service_account.email // empty'
```

### Who else calls these projects?

This is the part that Databricks' documentation can't do for you. Go through the list with the project owners.

| Caller | Crosses? | Rule |
|---|---|---|
| Administrators using the console or `gcloud` | Yes, from a laptop | [Access level](use-cases.md#people-and-pipelines) |
| Terraform and CI/CD | Yes, usually from addresses that change | [Identity rule](use-cases.md#people-and-pipelines) |
| BI tools that fetch results directly | Yes, if Cloud Fetch is on | [Cloud Fetch](use-cases.md#bi-tools-and-cloud-fetch) |
| Ingestion tools and other platforms writing to the buckets | Yes, if outside | `ingress_rules` |
| Security scanners and backup tools | Yes | `ingress_rules` |
| Encryption keys in a central project | Yes, outward | [Customer-managed keys](use-cases.md#customer-managed-keys-in-another-project) |
| Datasets in other projects, including public ones | Yes, outward | `egress_rules` |
| People using the Databricks UI | No. Browsers talk to Databricks, not to your projects | None, except for [Cloud Fetch](use-cases.md#bi-tools-and-cloud-fetch) |

The audit logs can answer some of it. This lists who has made administrative changes in a project in the last 30 days:

```bash
gcloud logging read 'logName:"cloudaudit.googleapis.com%2Factivity"' \
  --project=PROJECT_ID --freshness=30d \
  --format='value(protoPayload.authenticationInfo.principalEmail)' | sort | uniq -c | sort -rn
```

The dry run finds the rest.

## 3. Get access

| Task | Role | On |
|---|---|---|
| Create perimeters and access levels | Access Context Manager Admin (`roles/accesscontextmanager.policyAdmin`) | The organization. Organization Administrator (`roles/resourcemanager.organizationAdmin`) doesn't include it |
| Use the admin project for API quota | Service Usage Consumer (`roles/serviceusage.serviceUsageConsumer`) | The admin project |
| Turn on the APIs below, once | Service Usage Admin (`roles/serviceusage.serviceUsageAdmin`); Consumer can't | The admin project |
| Read denials | Logs Viewer (`roles/logging.viewer`). Access Context Manager Admin and Organization Administrator don't include it | Each project in the perimeter |
| Read them from the log bucket (optional) | Logs View Accessor (`roles/logging.viewAccessor`) | The admin project |
| Collect denials (optional) | Logs Configuration Writer (`roles/logging.configWriter`) | The organization |
| Create the log bucket and alert (optional) | Logs Configuration Writer, Monitoring Editor, Project IAM Admin | The admin project |
| Create a serverless endpoint (option B) | Databricks account admin | The Databricks account |

Turn on the APIs in the admin project:

```bash
gcloud services enable accesscontextmanager.googleapis.com cloudresourcemanager.googleapis.com \
  logging.googleapis.com monitoring.googleapis.com --project=ADMIN_PROJECT_ID
```

Check whether you already have an access policy, and note its number:

```bash
gcloud access-context-manager policies list --organization=ORGANIZATION_NUMBER
```

If someone else in your company runs VPC Service Controls, talk to them now. Your projects may already be in a perimeter:

```bash
gcloud access-context-manager perimeters list --policy=POLICY_NUMBER \
  --format='table(name.basename(), status.resources.list())'
```

A perimeter can also hold a **folder**, and with it every project inside. The list shows only the folder, so look up each of your projects too:

```bash
for n in 111111111111 222222222222 333333333333; do
  echo "projects/$n"
  gcloud access-context-manager lookup-configured-perimeter --resource=projects/$n
done
```

`SERVICE_PERIMETER` is the enforced perimeter, `SERVICE_PERIMETER_DRY_RUN` the dry run's, and `RESTRICTED_RESOURCE` the project or folder that puts yours in it. If `gcloud` doesn't know the command, run `gcloud components update`.

If a perimeter already holds your projects, [add the rules to it](shared-perimeter.md) instead of creating a second one. Google refuses a second perimeter for a project that's listed by name. For a project that's in through a folder, it doesn't: [the project's own listing wins](https://docs.cloud.google.com/vpc-service-controls/docs/folder-membership), so enforcing this template would take the project out of the other team's perimeter.

Next: [Deploy](deploy.md)
