# Troubleshooting

## Is it the perimeter?

A refused request returns `403` with a message like this:

```text
Request is prohibited by organization's policy. vpcServiceControlsUniqueIdentifier: AbCdEf...
```

Some tools put their own words first. `gcloud storage` puts `does not have permission to access` before the perimeter's message. If you don't see `vpcServiceControlsUniqueIdentifier`, it's IAM or the network, not the perimeter. In Databricks the message can be inside a longer stack trace, so search the driver log or query error for it.

**Service needs restoring now?** [Roll back](deploy.md#roll-back), then investigate. The denials stay in the log. Rolling back takes the protection away from every caller, including one you may be investigating: if you suspect a stolen credential, disable it first, keep the rollback as short as you can, and note it in the incident record.

## Find the entry

With the ID from the message, from the `gcp-vpc-sc` folder:

```bash
gcloud logging read 'protoPayload.metadata.vpcServiceControlsUniqueId="AbCdEf..."' \
  --project=PROJECT_ID --freshness=1d --format=json | python scripts/summarize_violations.py
```

Use the project the request was for. For egress, also try the project it came from. Without the ID, [group everything](deploy.md#3-read-the-dry-run-log) from the last few hours.

If you're locked out of the project's logs, read them from the [log bucket outside the perimeter](operate.md#alerts), or use Google's [violation analyzer](https://cloud.google.com/vpc-service-controls/docs/violation-analyzer).

## Read the reason

These are the [reasons Google logs](https://cloud.google.com/vpc-service-controls/docs/troubleshooting):

| `violationReason` | Means | Usual fix |
|---|---|---|
| `NETWORK_NOT_IN_SAME_SERVICE_PERIMETER` | The caller's project or VPC is on the other side | Check `ingressViolations` or `egressViolations`. Ingress: add the source and identity. Egress: add the target project |
| `NO_MATCHING_ACCESS_LEVEL` | A caller from outside Google Cloud matches no access level or rule | Check the address in `callerIp` against your access level |
| `RESOURCES_NOT_IN_SAME_SERVICE_PERIMETER` | One request names projects on both sides, wherever the caller is | An **egress** rule. An ingress rule doesn't help |
| `SERVICE_NOT_ALLOWED_FROM_VPC` | `vpc_accessible_services` doesn't list the API | Add the API there |

In each violation, `source` is usually the caller's project or network, and `targetResource` is what it tried to reach. For `RESOURCES_NOT_IN_SAME_SERVICE_PERIMETER`, `source` is the resource inside the perimeter. Compare the source with the [regions table](regions.md): if it's a Databricks control plane project, a region is missing from `regions`. If the caller is a Databricks service account and the project isn't on the list, it's probably serverless compute.

## Symptoms

| What you see | Likely cause | Fix |
|---|---|---|
| Clusters don't start, or stop at creating VMs | Control plane or asset project not admitted | Check `regions`, and `classic_compute.enabled` |
| Clusters start, but can't read a table | The data project is outside, or in another perimeter | Add it to `data_project_numbers`, or see [two perimeters](use-cases.md#data-lake-in-its-own-perimeter) |
| Classic works, serverless fails | No serverless rule, or the credential isn't listed | [Which identities?](serverless.md#which-identities) |
| Serverless queries work, but an external location doesn't validate, or a volume upload fails | Those come from the control plane, not serverless | Check `regions`. If you wrote the rules by hand, [add the control plane projects](serverless.md#the-folder-isnt-the-whole-story) |
| One catalog fails on serverless, others work | A new storage credential | Add it to `storage_credential_service_accounts` |
| Small BI results work, large ones fail | Cloud Fetch | [Admit the client or turn it off](use-cases.md#bi-tools-and-cloud-fetch) |
| BigQuery **Test connection** passes, queries fail | The job's project is outside, or the serverless identity is missing | [BigQuery federation](use-cases.md#bigquery-federation) |
| Denials from `db-...@prod-gcp-...` that nobody started | Background maintenance on serverless | [Explained here](serverless.md#serverless-runs-even-if-you-only-use-classic) |
| Audit logs stop arriving | Delivery isn't admitted | [Audit log delivery](use-cases.md#audit-log-delivery) |
| Workspace creation fails, existing workspaces are fine | The us-central1 control plane isn't admitted | [Creating workspaces](use-cases.md#creating-workspaces-inside-the-perimeter) |
| The Cloud Storage page in the console doesn't load | You're outside the perimeter | [People and pipelines](use-cases.md#people-and-pipelines) |
| `terraform plan` fails to refresh, while `gcloud` on your laptop works | The pipeline's identity has no rule | [People and pipelines](use-cases.md#people-and-pipelines) |
| `RESOURCES_NOT_IN_SAME_SERVICE_PERIMETER` from a plain `gcloud` command | The quota project is outside. Setting `billing/quota_project` adds a second project to the request | Unset it for that command, or use a quota project inside |
| Attaching a VPC in the perimeter to a Network Connectivity Center hub outside it fails | One request names both projects | Egress rule for `compute.googleapis.com`, with the method the log names, to the hub's project |
| `The email address is invalid or non-existent` when you change the perimeter | A rule names a deleted account | [Take it out of the rules](deploy.md#if-the-perimeter-names-a-deleted-account) |
| Terraform says the plan has an invalid value | The module's checks | Read the message: it says which rule or project number is wrong |

## When the fix doesn't work

1. **Wait.** Changes take [up to 30 minutes](https://cloud.google.com/vpc-service-controls/docs/manage-service-perimeters).
2. **Check both sides.** A dry-run fix isn't enforced until you apply it with `enforce = true`.
3. **Check for another perimeter.** If the target is in someone else's perimeter, theirs must allow it too. `servicePerimeter` in the log entry names the one that refused.
4. **Read the next entry.** One operation can make several calls, and each denial shows only the first that failed.
5. **Check IAM.** When the perimeter stops refusing, a missing grant can show up behind it.

## Gaps in the log

- `gcloud logging read` covers one day unless you set `--freshness` or a timestamp.
- If you protect `logging.googleapis.com`, reading logs from outside is refused too, and adds its own denial to the log.
- Cloud Storage entries [don't always have the right method name](https://cloud.google.com/vpc-service-controls/docs/supported-products#table_storage). Filter on the service instead.
- In one live test, a refused request from a cluster to a project in **another organization** left no entry in our logs. In a later test, a cluster's refused listing of a public bucket in another organization was logged. Don't count on the log to show every blocked exfiltration attempt.
- The dry run may not log serverless requests at all. See [Test serverless rules enforced](serverless.md#test-serverless-rules-enforced).
- Requests to APIs that don't support VPC Service Controls are refused at the restricted VIP with a `403` and [no log entry](https://cloud.google.com/vpc-service-controls/docs/vpc-accessible-services).
