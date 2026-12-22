# Operate

Keeping the perimeter correct after launch. Most problems later come from change: a new project, a new credential, a new address, or a new number on Databricks' page.

## What to do when

| When you | Do this |
|---|---|
| Create a workspace | [Admit us-central1 while you create it](use-cases.md#creating-workspaces-inside-the-perimeter), then add its service account and region |
| Create a storage credential | Add it to `serverless.storage_credential_service_accounts` before anyone uses it |
| Delete a storage credential, a workspace, or any user, group or service account the rules name | Take it out of the rules and apply **first**, then delete it. A rule that names a deleted account [can block every change to the perimeter](deploy.md#if-the-perimeter-names-a-deleted-account), including a rollback. Databricks owns the accounts of its credentials and workspaces, so assume they're deleted too |
| Add a data project | [Stage it](#add-a-project) |
| Move a project in or out of a folder that's in the perimeter | Treat it as a perimeter change: [the move adds or removes the protection](use-cases.md#whole-folders), without an alert |
| Open an office, or change VPN provider | Add the new address to the access level first, remove the old one after the move |
| Turn on a Databricks feature | Try it in a dev perimeter, and read the log |
| Get a `request refused` alert | [Read the reason](troubleshooting.md#read-the-reason), and decide whether the caller should have access |
| Get a `perimeter changed` alert | Match it to a change you expected. If nobody can explain it, [look into it](#when-a-change-surprises-you) |

## Make a change safely

Two kinds of change, tested differently:

| Change | Risk | How to test |
|---|---|---|
| **Looser**: a new rule, identity or source | Opens more than you meant | Review. Dry run can't show that it works, because it only logs what the enforced rules allow |
| **Stricter**: a new project or API, or a rule removed | Blocks something in use | `staged`, which changes only the dry run. For serverless rules, use an [enforced test](serverless.md#test-serverless-rules-enforced): the dry run may not log them |

### Add a project

```hcl
staged = {
  data_project_numbers = ["444444444444"]
}
```

Apply, exercise it, and read the dry-run log. When it's clean, move the number to `data_project_numbers`, empty `staged`, and apply again.

You can add rules for the project at the same time. While it's only staged, they reach only the dry run.

A project created in, or moved into, a [folder that's in the perimeter](use-cases.md#whole-folders) skips all this: it's a member at once. To try such a project first, create it in another folder, stage it, and move it in when the log is clean.

### Protect another API

```hcl
staged = {
  restricted_services = ["pubsub.googleapis.com", "secretmanager.googleapis.com"]
}
```

Good candidates are APIs that hold data or secrets in these projects. To see what's turned on:

```bash
gcloud services list --enabled --project=PROJECT_ID --format='value(config.name)'
```

### Remove a rule

```hcl
staged = {
  remove_rules = ["analysts-from-corporate-vpc"]
}
```

### Name the callers of a broad rule

Some rules start broad because you can't know the callers in advance: `ANY_IDENTITY` for [keys](use-cases.md#customer-managed-keys-in-another-project) and [Cloud Fetch](use-cases.md#bi-tools-and-cloud-fetch), or a pipeline with every API. The dry run can tell you who they are while the broad rule keeps everything working:

1. Take the broad rule out of the dry run only, and apply. Nothing is blocked:

   ```hcl
   staged = {
     remove_rules = ["customer-managed-keys"]
   }
   ```

2. Use what the rule is for: start a cluster and write a table, open a result of more than 1 MB in the BI tool, or run the pipeline. Then [read the dry-run log](deploy.md#3-read-the-dry-run-log). Each denial names a caller, the API and the method.

   **If nothing shows up, stop and keep the broad rule.** It means the dry run can't tell you, not that nobody needs the rule. The same goes for callers whose name Google redacted.
3. Add a second rule with those callers and the same projects and APIs, leave `staged` as it is, and apply:

   ```hcl
   "customer-managed-keys-named" = {
     identities      = ["principalSet://cloudresourcemanager.googleapis.com/projects/222222222222/type/ServiceAgent"]
     project_numbers = ["555555555555"]
     services        = { "cloudkms.googleapis.com" = ["*"] }
   }
   ```

4. Do the same things again. A change can take up to 30 minutes to work, so if the callers still show up right after you apply, wait and repeat. When they no longer show up in the log, and nothing new has for a few days, delete the broad rule, empty `staged`, and apply.

If you have a dev perimeter, enforce the change there first.

## Alerts

Set `alert_emails` in the template. It creates:

- an organization log sink that copies every denial, enforced and dry run, from every project, and every change to a perimeter, access level or access policy,
- a log bucket in the admin project, outside the perimeter, that keeps them for 90 days,
- an alert for enforced denials, `VPC-SC: request refused`, with one incident per project, caller, API and reason,
- an alert for changes, `VPC-SC: perimeter changed`, with one incident per caller, call and target.

It covers **every** perimeter in the organization, not only this one. To limit the denials, use the [`violation-alerts`](../modules/violation-alerts) module directly with `parent = "folders/FOLDER_NUMBER"`. That gives up the change alert, because Google logs those changes in the organization, not in a folder.

The change alert also fires for your own applies, dry run included, and for attempts that failed. That's deliberate: an email you can match to a change shows that the alert works. To stop the emails for a pipeline that applies the perimeter, list its service account in `alert_ignored_principals`. Its changes still reach the log bucket, but a stolen key for that account could then change the perimeter without an email, so keep the list short. More changes by the same caller to the same target join an incident that's still open, so read the log for the full list:

```bash
gcloud logging read 'logName:"cloudaudit.googleapis.com%2Factivity" AND protoPayload.serviceName="accesscontextmanager.googleapis.com"' \
  --project=ADMIN_PROJECT_ID --bucket=vpc-sc-denials --location=global --view=_AllLogs --freshness=7d \
  --format='table(timestamp,protoPayload.authenticationInfo.principalEmail,protoPayload.methodName,protoPayload.resourceName,protoPayload.status.message)'
```

A message in the last column means that the attempt failed. For a new perimeter or access level, the target is the policy: the entry's `protoPayload.request` has its name.

### When a change surprises you

1. Run `terraform plan`. It shows how the perimeter now differs from your configuration, and applying puts it back.
2. Find the caller in the log, and ask them. If they didn't do it, treat the account as compromised.
3. Check who can change perimeters: `gcloud access-context-manager policies get-iam-policy POLICY_NUMBER`, and the organization's own grants of Access Context Manager roles.

The alert doesn't see those organization grants, or changes to the alert itself. Anyone who administers the admin project or the organization's log sinks can turn it off, so keep both groups small.

The bucket matters more than the email. People who are locked out of a project can't read its logs.

The first apply can fail at the alert policy while Google makes the new metric usable, which can take up to 10 minutes. Apply again after that.

## Keep the Databricks numbers current

Databricks can add or change project numbers. A missing number shows up as denials from an unknown project, usually for only some operations.

```bash
python scripts/update_regions.py --check   # compare with Databricks' page
python scripts/update_regions.py           # update regions.json and docs/regions.md
```

A [workflow](../../.github/workflows/vpc-sc-regions.yml) in this repository runs the check every Monday. If you copy the module into your own repository, copy the workflow too, and change its `gcp-vpc-sc/scripts/update_regions.py` path to where the script is; or pin a version of this one and update it on purpose. `--check` exits 1 when the page changed, 2 when its layout changed so it can't be read, and 3 when it couldn't be fetched.

GitHub [turns off scheduled workflows](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/disable-and-enable-workflows) in a public repository after 60 days without activity in it. Don't take silence for a pass: run the check yourself each quarter.

An update can add a source to your ingress rules. Read the diff, as you would for any rule.

## Every quarter

- [ ] Check that every account the rules name still exists. Remove any that don't: they [can block the rollback](deploy.md#if-the-perimeter-names-a-deleted-account).
- [ ] Run `python scripts/update_regions.py --check`, and check that the weekly workflow is still on.
- [ ] Check that `workspace_creation` and `staged` are off.
- [ ] Replace `from_anywhere` with an access level where the caller now has a fixed address.
- [ ] Repeat the [outside test](deploy.md#6-verify), to prove that the perimeter still blocks.
- [ ] Practice the rollback in dev, with the people who would do it.

## Limits

You're unlikely to reach these with one Databricks perimeter. The attribute limit applies to the dry run and the enforced configuration separately; the access policy limits count both. From [Google's quotas](https://docs.cloud.google.com/vpc-service-controls/quotas):

| Limit | Value |
|---|---|
| Attributes in the ingress and egress rules of one configuration: every identity, source, project and method | 6,000 |
| Private Service Connect endpoints in one perimeter's rules | 500 |
| Projects protected in one access policy | 40,000 |
| Title of a rule ([API reference](https://cloud.google.com/access-context-manager/docs/reference/rest/v1/accessPolicies.servicePerimeters#ingresspolicy)) | 100 characters, unique in the perimeter |
| All rule titles in an access policy, together | 240,000 characters |
