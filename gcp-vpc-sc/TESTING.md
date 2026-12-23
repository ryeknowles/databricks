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
| Who uses customer-managed keys in another project | With the `ANY_IDENTITY` rule out of the dry run, a job on a new cluster, which also wrote to BigQuery, logged three callers, all Google's service agents for the workspace's project: Cloud Storage, Compute Engine (disks) and BigQuery (its dataset had a key too). No Databricks account called |
| Naming those service agents as one set | In the dry run, the entries stopped about a minute after the change. Nothing more was logged for reads of encrypted files or a second run of the same job, whose disks were encrypted with the key. An uncached read of an encrypted BigQuery table over an hour later logged nothing either. Then enforced, with the `ANY_IDENTITY` rule deleted: a new cluster started with its disks encrypted with the key, its job wrote to BigQuery, and encrypted files and a BigQuery table could still be read more than 30 minutes after the change. Nothing was refused |
| Denials in a log bucket outside the perimeter, and the alert | Work |

That perimeter used **one** control plane rule that covered every project, every API and the audit log delivery projects, as in Databricks' example.

## Tested live with this module (2026-12-18)

On 2026-12-18, the template and module were applied to a test organization. The workspace and data projects sat in an Assured Workloads folder with the free US Data Boundary. Classic compute ran in a new us-east4 workspace. Serverless compute ran in that workspace and in existing us-east4 and us-central1 workspaces. Two more perimeters were created with `gcloud`: one for the `gcloud` path, and one that stood in for a perimeter another team owns.

| What | Result |
|---|---|
| Template applied in dry run, then enforced, then rolled back with `enforce = false` | As planned. After the rollback the enforced configuration was empty and the dry run kept every rule. The alert policy needed a second apply, because the new metric wasn't usable yet |
| A classic workspace created in a project already in the dry-run perimeter, inside the Assured Workloads folder | Created. The projects allowed Databricks' customer ID for domain restricted sharing |
| Classic cluster started from terminated, enforced | Running in about 6 minutes |
| Classic compute reading and writing tables in another project of the same perimeter, enforced | Works with no extra rule |
| Classic compute listing a public bucket in another organization, enforced | Refused, and the denial was logged |
| Serverless compute with no serverless rule, enforced | Refused at once: storage credentials from the region's serverless projects, and the workspace service account at its workspace bucket |
| Serverless with `folder_scope = "all"` and named storage credentials and workspace service account, enforced | Reads from us-central1 and us-east4 serverless SQL warehouses work, within 2 minutes of the change |
| Serverless with `folder_scope = "regional"`, enforced | Reads from us-central1 and us-east4 serverless SQL warehouses work, with no denials over 10 minutes |
| **The dry run and serverless compute** | **Not logged.** No dry-run entries for requests from serverless SQL warehouses, in three setups: only a dry run; enforced with the folder rule staged out; another team's enforced perimeter whose dry run had no serverless rule. The same requests were refused once enforced. An earlier test, in November 2026, did log them. See [Test serverless rules enforced](docs/serverless.md#test-serverless-rules-enforced) |
| The dry run and classic compute | Logged an egress to another organization, and a group of log writes by the VMs during the workspace's first cluster start (`NO_MATCHING_ACCESS_LEVEL`, address `private`). None occurred when the cluster restarted under enforcement |
| A caller from outside with no rule, enforced | Refused 16 seconds after the Terraform apply (an identity without IAM access), and 2 to 4 minutes after `dry-run enforce` on a `gcloud` perimeter (the project's owner) |
| A laptop on a VPN that runs on Google Cloud | The denial log showed the VPN service's Google Cloud project as the source, as well as a public address. Google redacted the caller's email |
| Deploy with `gcloud`: rendered create and update, `dry-run enforce`, then `--clear-resources` and the restore | As documented. After `dry-run enforce`, the perimeter had no separate dry run |
| `render_gcloud.py --merge-with` on another team's perimeter | Kept the owner's rules, refused a stale etag, enforced, and the printed undo restored the owner's rules. The etag belongs to the whole access policy |
| Terraform `existing_perimeter` on that perimeter | Added and removed only its own rules. The perimeter needed its own dry run first |

## Not tested live

| What | Based on |
|---|---|
| Splitting the control plane rule into compute and data, with only Cloud Storage and BigQuery for data | Our narrowing of [Databricks' example](https://docs.databricks.com/gcp/en/security/network/classic/private-service-connect#configure-vpc-service-controls-optional). [How to widen it](docs/classic.md#if-you-need-to-widen-it) |
| A separate rule for audit log delivery, limited to its service account | Our narrowing. The account is from [Databricks' setup guide](https://docs.databricks.com/gcp/en/admin/account-settings/audit-log-delivery) |
| Dropping Compute Engine for serverless-only workspaces | Our narrowing |
| Dedicated endpoints for serverless | [Databricks' documentation](https://docs.databricks.com/gcp/en/security/network/serverless-network-security/pl-google-apis) and the Terraform provider's |
| Regions other than us-central1 and us-east4 | Databricks' list of project numbers |
| Two perimeters, Cloud Fetch, audit log delivery, sharing | Documentation |
| Rolling back a perimeter whose rules name a deleted account | [Google's documentation](https://docs.cloud.google.com/vpc-service-controls/docs/supported-identities). The API call has the update mask that `gcloud --clear-resources` sends. The live API accepted a read with the same address and Preview parameter |
| Folders as members of the perimeter, and projects that are in one through a folder | [Google's documentation](https://docs.cloud.google.com/vpc-service-controls/docs/folder-membership). The Google provider's documentation lists folders too; older versions don't mention them, but none checks the format |
| Naming the account that signs Cloud Fetch's URLs | [Google's statement](https://cloud.google.com/vpc-service-controls/docs/supported-products#table_storage) that the signer's credentials are what's checked. Databricks doesn't document which account signs |
| BigQuery jobs with two perimeters, including the example's `bigquery_jobs` | Google's rule on job projects, and Databricks' pages on where jobs run |
| The example pipeline rule's list of APIs and bucket methods | The calls in the Google provider's source for buckets, and Google's [list of methods](https://docs.cloud.google.com/vpc-service-controls/docs/supported-method-restrictions). The pipeline tested above was admitted to every API |
| The email for perimeter changes | The filter was checked against a real organization's log: it matched all 108 changes and failed attempts of two months, once each. In that log each change wrote one entry marked first and last, and each failed attempt one with no operation. The alert has the same parts as the denial alert, which was tested |
| `classic_compute.workspace_creation` | Documentation. The test above created a workspace with the us-central1 projects already admitted |
| Regional serverless folders in regions other than us-central1 and us-east4 | Databricks' [folder table](https://docs.databricks.com/gcp/en/resources/ip-domain-region) |
| Premium Assured Workloads data boundaries, such as IL4 or FedRAMP High | Google's documentation |
| VPC accessible services with Databricks | Google's documentation |
| `container.googleapis.com` and `artifactregistry.googleapis.com/DockerRead`, which `--annotate` writes to switch on later | The example rules on Databricks' [inbound Private Service Connect page](https://docs.databricks.com/gcp/en/security/network/front-end/front-end-private-connect#configure-vpc-service-controls-optional). gcloud's parser reads them; neither was applied to a perimeter |
| The system tables egress rule that `--annotate` writes to switch on later | Databricks' [project numbers](https://docs.databricks.com/gcp/en/resources/ip-domain-region). In the live test above, classic compute needed no rule for system tables |
| The BigQuery entries that `--annotate` writes to switch on later, including naming the connection's service account in the serverless rule | Databricks' [BigQuery federation page](https://docs.databricks.com/gcp/en/query-federation/bigquery#required-endpoints-and-connectivity-checks): the connector gets its tokens from the compute plane. The page also lists `bigquerystorage.googleapis.com`, which no rule here names. Google [protects it along with BigQuery](https://cloud.google.com/vpc-service-controls/docs/supported-products#table_bigquery), but a rule names services one by one, so a federated query may need it in a rule; untested |

If you test one of these, please open an issue with what you saw. Remove project numbers, emails and workspace IDs first.

## Automated checks

`scripts/check.sh` runs when a push to `main` or a pull request changes this folder or its workflow, once with the newest Google provider and once with the oldest the modules allow. The script tests also run on Windows, with the Google Cloud SDK. None of this uses credentials or creates anything.

- The module's rules for each setting, and the mistakes it must reject.
- The alerts collect and count the right log entries, for an organization and for a folder, and don't count the changes of `ignored_principals`, which still reach the log bucket.
- The serverless endpoint module creates or reuses a network connectivity configuration, and asks for the APIs it's given.
- With nothing staged, the enforced configuration equals the dry run. A rule for a project that's only staged stays in the dry run.
- The template plans with the example values and with each use-case file.
- The `gcloud` renderer and the Terraform module produce the same rules.
- Merged into an existing perimeter, the renderer keeps the owner's rules and replaces only its own, and lists what enforcing would change.
- Annotated files hold the same rules as plain ones once the comments are out, every Databricks number in them has a comment, and switching every entry on gives the full set of rules.
- If the Google Cloud SDK is installed, gcloud's own parser reads the annotated files for four kinds of setup, as written and with every entry switched on, with no fields the API doesn't define. A Python module placed next to the files, such as a `json.py`, isn't loaded by the parser. Without the SDK this check is skipped on your machine; in CI a skipped check fails the run (`VPC_SC_STRICT_TESTS=1`), and so does a skipped PyYAML check.
- The rule checker refuses a rule open to everyone unless it's accepted by title, finds project numbers however they're quoted, and leaves a reader's own comments alone.
- The files in `gcloud/` match what the renderer writes for the commands in its README.
- The denial summary names the right cause for each kind of denial, keeps perimeters apart, and rejects an empty export.
- Links between the documents work.

Every Monday, a workflow compares the project numbers and folder IDs with Databricks' page. It fails if the page lists a kind of project it doesn't know.
