# Operate

Keeping the perimeter correct after launch. Most problems later come from change: a new project, a new credential, a new address, or a new number on Databricks' page.

## What to do when

| When you | Do this |
|---|---|
| Create a workspace | [Admit us-central1 while you create it](use-cases.md#creating-workspaces-inside-the-perimeter), then add its service account and region |
| Create a storage credential | Add it to `serverless.storage_credential_service_accounts` before anyone uses it |
| Add a data project | [Stage it](#add-a-project) |
| Open an office, or change VPN provider | Add the new address to the access level first, remove the old one after the move |
| Turn on a Databricks feature | Try it in a dev perimeter, and read the log |
| Get an alert | [Read the reason](troubleshooting.md#read-the-reason), and decide whether the caller should have access |

## Make a change safely

Two kinds of change, tested differently:

| Change | Risk | How to test |
|---|---|---|
| **Looser**: a new rule, identity or source | Opens more than you meant | Review. Dry run can't show that it works, because it only logs what the enforced rules allow |
| **Stricter**: a new project or API, or a rule removed | Blocks something in use | `staged`, which changes only the dry run. For serverless rules, use an [enforced test](serverless.md#test-serverless-rules-enforced): in a December 2026 test, the dry run didn't log serverless requests |

### Add a project

```hcl
staged = {
  data_project_numbers = ["444444444444"]
}
```

Apply, exercise it, and read the dry-run log. When it's clean, move the number to `data_project_numbers`, empty `staged`, and apply again.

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

## Alerts

Set `alert_emails` in the template. It creates:

- an organization log sink that copies every denial, enforced and dry run, from every project,
- a log bucket in the admin project, outside the perimeter, that keeps them for 90 days,
- an alert for enforced denials, with one incident per project, caller, API and reason.

It covers **every** perimeter in the organization, not only this one. To limit it, use the [`violation-alerts`](../modules/violation-alerts) module directly with `parent = "folders/FOLDER_NUMBER"`.

The bucket matters more than the email. People who are locked out of a project can't read its logs.

The first apply can fail at the alert policy while Google makes the new metric usable, which can take up to 10 minutes. Apply again after that.

## Keep the Databricks numbers current

Databricks can add or change project numbers. A missing number shows up as denials from an unknown project, usually for only some operations.

```bash
python scripts/update_regions.py --check   # compare with Databricks' page
python scripts/update_regions.py           # update regions.json and docs/regions.md
```

A [workflow](../../.github/workflows/vpc-sc-regions.yml) in this repository runs the check every Monday. If you copy the module into your own repository, copy the workflow too, or pin a version of this one and update it on purpose.

An update can add a source to your ingress rules. Read the diff, as you would for any rule.

## Every quarter

- [ ] Remove identities and storage credentials that no longer exist.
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
| Title of a rule | 100 characters, unique in the perimeter |
