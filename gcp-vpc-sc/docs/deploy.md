# Deploy

Six steps, from an empty organization to an enforced perimeter. Nothing is blocked until step 5, and step 5 has a one-line undo.

```mermaid
flowchart LR
  A["1: Configure"] --> B["2: Apply<br/>in dry run"] --> C["3: Read<br/>the log"] --> D{"Clean?"}
  D -- "no" --> E["4: Fix rules"] --> C
  D -- "yes, and tested" --> F["5: Enforce"] --> G["6: Verify"]
  F -. "undo" .-> B
```

Allow at least a week between steps 2 and 5, and longer if you have monthly jobs. Enforce dev before production.

## 1. Configure

Finish the [worksheet](plan.md#2-fill-in-the-worksheet) first.

```bash
cd template
cp terraform.tfvars.example terraform.tfvars
```

Replace every value in `terraform.tfvars`, then add the blocks from [`use-cases/`](../template/use-cases) that apply to you. The files are complete blocks to paste, not files to layer: Terraform refuses a variables file that sets the same variable twice, so merge a block into the one you have.

Uncomment the `backend` in [`main.tf`](../template/main.tf) to keep the state in a bucket outside the perimeter.

## 2. Apply in dry run

With `enforce = false`:

```bash
gcloud auth application-default login
terraform init
terraform plan -out=plan
```

Read the plan before you apply it. Look at `status` (it should start with `DRY RUN`), the project numbers, and the `ingress_policies` and `egress_policies` outputs. When [`staged`](operate.md#make-a-change-safely) changes a rule, `staged_ingress_policies` and `staged_egress_policies` show what the dry run will use.

The saved plan holds your project numbers and identities, and so do the `denials.json` and `perimeter.json` files in later steps. This repository's `.gitignore` leaves them out. If you copied the template elsewhere, copy those lines too.

```bash
terraform apply plan
```

With `alert_emails` set, the first apply can stop at the alert policy with `Cannot find metric(s)`: Google takes up to 10 minutes to make a new log-based metric usable. Wait, then plan and apply again.

## 3. Read the dry-run log

First, give it something to log. Run each of these that you use, because a rule you never exercised is a rule you haven't tested:

| Test | What it exercises |
|---|---|
| Start a classic cluster from stopped, and run `SELECT 1` | Control plane ingress, image egress |
| Run a job on a new job cluster | The same, as the job's identity |
| Read and write a Unity Catalog managed table from the cluster | Compute to data |
| Read and write the same table from a serverless SQL warehouse | Serverless ingress. The dry run may not show it: [test it enforced](serverless.md#test-serverless-rules-enforced) |
| Run a serverless notebook and a serverless job | The same |
| Validate an external location, and upload a file to a volume | Control plane to data |
| Query each federated source | BigQuery rules |
| Open a large result in each BI tool | Cloud Fetch |
| Run the CI/CD pipeline, including `terraform plan` | Your identity rule |
| Open the buckets in the Google Cloud console, from the office | Your access level |
| Leave it through a weekend and a month end | Scheduled jobs, and Databricks' own maintenance |

Wait up to 30 minutes after each change to the rules. Then collect the denials:

```bash
gcloud logging read \
  'protoPayload.metadata."@type"="type.googleapis.com/google.cloud.audit.VpcServiceControlAuditMetadata"' \
  --project=PROJECT_ID --freshness=7d --format=json > denials.json

python ../scripts/summarize_violations.py denials.json
```

Run it for each project in the perimeter. Or, if you set `alert_emails`, read them all at once from the log bucket:

```bash
gcloud logging read \
  'protoPayload.metadata."@type"="type.googleapis.com/google.cloud.audit.VpcServiceControlAuditMetadata"' \
  --project=ADMIN_PROJECT_ID --bucket=vpc-sc-denials --location=global \
  --view=_AllLogs --freshness=7d --format=json > denials.json
```

Without `--freshness`, the command covers only the last day.

In testing, entries appeared one to two minutes after the request. During a new workspace's first cluster start, expect a group of `logging.googleapis.com` entries from `databricks-compute@PROJECT.iam.gserviceaccount.com` with the address `private` and `NO_MATCHING_ACCESS_LEVEL`. In the test here, none occurred when the cluster restarted under enforcement, and it started.

The script groups the entries and says what each is likely to be. An empty file is an error, not a clean result: `gcloud` writes `[]` when it finds nothing. With `--fail-if-any`, it exits 1 when there are denials, for use as a gate before enforcing. `[]` passes that gate, so do the check below first.

**Don't trust an empty result until you've checked that you can read the log.** In a December 2026 test, an account without permission to read an organization's logs got `[]`, with no error. Ask for something that must be there, with the same `--project`:

```bash
gcloud logging read 'logName:"cloudaudit.googleapis.com%2Factivity"' --project=PROJECT_ID --freshness=30d --limit=1
```

If that's empty too, in a project that someone changed in the last month, you probably lack the [role to read logs](plan.md#3-get-access). A role you were just given can take a few minutes to work, and the result stays empty until then. For the log bucket, add its `--bucket`, `--location` and `--view`, and leave out the filter.

```text
1 group of denials in 1 log entry, largest first.

1x  ENFORCED  ingress  storage.googleapis.com  NETWORK_NOT_IN_SAME_SERVICE_PERIMETER
  perimeter: databricks (policy 123456789)
  caller:    db-uc-credential-x@uc-uscentral1.iam.gserviceaccount.com (storage credential)
  from:      projects/900000000001
  to:        projects/222222222222
  methods:   google.storage.objects.get
  seen:      2026-01-01T00:00:00Z to 2026-01-01T00:00:00Z
  look at:   Databricks, but not a control plane project, so probably serverless compute. Check serverless: source and service account.
```

## 4. Fix what it shows

For each group, decide whether the caller **should** have access. Don't add a rule just to empty the log: an unexpected caller may be what the perimeter is for.

| If it's | Then |
|---|---|
| Databricks, and you use the feature | Set the variable the script names, or with gcloud the flag it names. If it names none, check `regions` and `serverless` |
| Your own person, pipeline or tool | Add an `ingress_rules` entry, as narrow as you can |
| Something inside that needs a project outside | Add an `egress_rules` entry, or move that project in |
| Nobody can explain it | Leave it, and find out before you enforce |

Apply, wait, and go back to step 3.

**You're ready to enforce when:**

- [ ] The log shows no unexplained denials across a full business cycle, read by someone who [can see its entries](#3-read-the-dry-run-log).
- [ ] Every test in step 3 ran after the last rule change.
- [ ] The serverless rule passed an [enforced test](serverless.md#test-serverless-rules-enforced): the dry run may not show serverless gaps.
- [ ] At least two administrators are covered by an access level, and have checked it from where they work.
- [ ] The pipeline that would run the rollback is covered by a rule, or runs from outside and never touches a project in the perimeter.
- [ ] The Terraform state is outside the perimeter.
- [ ] The people who would roll back in production have done it once in a dev perimeter.
- [ ] Every account the rules name still exists. A deleted one [can block the rollback](#if-the-perimeter-names-a-deleted-account).
- [ ] Someone is watching the alert, and the on-call team knows the date.

## 5. Enforce

Pick a quiet time with the workspace admins present.

```hcl
enforce = true
```

```bash
terraform plan -out=plan   # only the status block should be added
terraform apply plan
```

### Roll back

```hcl
enforce = false
```

Plan and apply again. The perimeter goes back to dry run with all its rules. Access Context Manager isn't in Google's [list of services a perimeter can protect](https://cloud.google.com/vpc-service-controls/docs/supported-products), so you can do this from anywhere you can sign in, even when you're locked out of the projects.

This rollback was tested once, in a test organization ([TESTING.md](../TESTING.md)). Check the result, and practice it in dev first: the enforced configuration should hold no projects.

```bash
gcloud access-context-manager perimeters describe databricks --policy=POLICY_NUMBER \
  --format='value(status.resources)'   # empty after a rollback
```

If Terraform isn't available, take the projects out of the enforced configuration directly, then bring Terraform back in line later:

```bash
gcloud access-context-manager perimeters update databricks --policy=POLICY_NUMBER --clear-resources
```

This empties only the enforced configuration, and takes every project out of it, so don't use it on a perimeter you share with another team ([undo there instead](shared-perimeter.md#with-gcloud)). A perimeter that Terraform manages keeps its dry run. One that you enforced with `gcloud ... dry-run enforce` has no separate dry run any more, so after this command nothing is logged either. Put every project of the perimeter back into its dry run:

```bash
gcloud access-context-manager perimeters dry-run update databricks --policy=POLICY_NUMBER \
  --add-resources=projects/111111111111,projects/222222222222,projects/333333333333
```

Either way, allow up to 30 minutes for it to apply.

### If the perimeter names a deleted account

Both rollbacks can fail with `The email address is invalid or non-existent`. Google refuses changes to a perimeter whose rules name a deleted user, group or service account, and says that [neither `gcloud` nor the console can manage it](https://docs.cloud.google.com/vpc-service-controls/docs/supported-identities). These two ways out come from Google's documentation and weren't tested live.

**With Terraform**, take the account out of `terraform.tfvars`, set `enforce = false`, and plan and apply again. If the plan fails while it reads the perimeter, add `-refresh=false`. If the error stays, look for the account in the policy's other perimeters: Google says to remove it from all of them.

**If you need the service back first**, make the same change as `--clear-resources` through the API, with a parameter (in Preview) that accepts deleted accounts. The same warning applies: not on a shared perimeter.

```bash
curl -X PATCH \
  -H "Authorization: Bearer $(gcloud auth print-access-token)" \
  -H "Content-Type: application/json" \
  -d '{"status": {"resources": []}}' \
  "https://accesscontextmanager.googleapis.com/v1/accessPolicies/POLICY_NUMBER/servicePerimeters/databricks?updateMask=status.resources&deletedPrincipalSyntax=DELETED_PRINCIPAL_SYNTAX_SUPPORT_ENABLED"
```

To avoid this, [take an account out of the rules before you delete it](operate.md#what-to-do-when).

## 6. Verify

Repeat the tests in step 3. Everything that worked in dry run should still work. Then check that the perimeter actually blocks something.

**From outside.** On a machine that no rule covers, signed in as someone with IAM access to the bucket:

```bash
gcloud storage ls gs://YOUR_DATA_BUCKET
```

Expect a `403` that says `Request is prohibited by organization's policy` with a `vpcServiceControlsUniqueIdentifier`. If it lists the files, check that the bucket's project is in the perimeter and `storage.googleapis.com` is restricted.

**From inside to outside.** In a notebook on a classic cluster, try to write to a bucket you own in a project outside the perimeter. Expect the same error.

**From serverless.** Run `LIST 'gs://YOUR_DATA_BUCKET/'` on a serverless warehouse. Expect it to work.

**The alerts.** If you set `alert_emails`, step 5 should have sent a `VPC-SC: perimeter changed` email, and the test from outside a `VPC-SC: request refused` one. If either is missing, find out why before you rely on them.

Then read [Operate](operate.md).

## Deploy with gcloud

The same steps without Terraform:

1. Fill in the [worksheet](plan.md#2-fill-in-the-worksheet) and get the [access](plan.md#3-get-access) it lists.
2. Generate the rule files, as below, and add your own rules to them. Generating again overwrites the files, so keep your own rules in a file of their own too.
3. [Check the files](#check-the-files).
4. Run the printed `dry-run create`. Nothing is blocked.
5. [Read the dry-run log](#3-read-the-dry-run-log) and [fix what it shows](#4-fix-what-it-shows): edit the files, or change the flags and generate them again and add your own rules back. Check them again, and run the printed `dry-run update`. A rule missing from a file is removed by that update.
6. Once the log is clean, run the printed `dry-run enforce`, then [verify](#6-verify). [Roll back](#roll-back) and [remove](#remove-it) have gcloud commands too.

For a perimeter someone else owns, see [Existing perimeter](shared-perimeter.md#with-gcloud) instead.

Generate the rule files:

```bash
python scripts/render_gcloud.py \
  --region us-central1 \
  --compute-project 111111111111 --compute-project 222222222222 \
  --data-project 333333333333 \
  --serverless-folder all \
  --serverless-identity serviceAccount:CREDENTIAL@uc-uscentral1.iam.gserviceaccount.com \
  --serverless-identity serviceAccount:db-WORKSPACE_ID@prod-gcp-us-central1.iam.gserviceaccount.com
```

Replace each example with the whole address of your storage credential's and your workspace's service account, copied from Databricks: the part after `@` depends on the region. The script warns about a value that looks like a placeholder, but writes it.

It writes `out/ingress.yaml` and `out/egress.yaml`, and prints the commands to create the perimeter in dry run, update it and enforce it. The commands are for bash; in PowerShell, end each continued line with a backtick instead of a backslash. Add `--help` for all options. `--compute-folder` and `--data-folder` put [whole folders](use-cases.md#whole-folders) in the perimeter. [`gcloud/`](../gcloud) has a sample of the output.

The script covers Databricks' crossings. Add your own people, pipelines and egress to the files by hand. For administrators coming from an access level named `office`, to the projects and APIs they manage:

```yaml
- title: "platform-admins-from-office"
  ingressFrom:
    identities:
    - "group:platform-admins@example.com"
    sources:
    - accessLevel: "accessPolicies/POLICY_NUMBER/accessLevels/office"
  ingressTo:
    resources:
    - "projects/111111111111"
    - "projects/333333333333"
    operations:
    - serviceName: "storage.googleapis.com"
      methodSelectors:
      - method: "*"
    - serviceName: "compute.googleapis.com"
      methodSelectors:
      - method: "*"
```

`resources: "*"` with `serviceName: "*"` would admit them to every project and API in the perimeter. Name what they need, including each restricted API they use from the office, such as `logging.googleapis.com` to read the denial log.

`dry-run enforce` replaces the enforced configuration with the dry-run one, and leaves the perimeter without a separate dry run. To roll back, use the `--clear-resources` command above, then the `dry-run update` that follows it.

### Check the files

Before you run any printed command:

```bash
python scripts/check_rules.py out/ingress.yaml out/egress.yaml
```

For the example above, once its placeholders are replaced, a clean run looks like this:

```text
      out/ingress.yaml: 5 Databricks project numbers and folder IDs, each in regions.json
      out/ingress.yaml: not Databricks' numbers, check they're yours: projects/111111111111, projects/222222222222, projects/333333333333
      out/egress.yaml: 4 Databricks project numbers and folder IDs, each in regions.json
ok    out/ingress.yaml: gcloud reads 3 rules: databricks-control-plane, databricks-control-plane-data, databricks-serverless-folder
ok    out/egress.yaml: gcloud reads 1 rule: databricks-managed-resources
All checks passed.
```

Each `FAIL` line says what to fix; fix them and run it again. It exits 1 if any check failed.

It reads each file with gcloud's own parser, as written and with every entry switched on. That runs offline, with no sign-in. It fails on fields the API doesn't define: gcloud refuses one at the top of a rule, but accepts one inside it, such as a misspelled `methodSelectors`. It also fails on a placeholder that `--annotate` writes or these docs use, such as `AUDIT_LOG_BUCKET_PROJECT_NUMBER` or `CREDENTIAL`, left in a line that isn't commented out; your own placeholders aren't checked. It lists project numbers that aren't Databricks', for you to confirm they're yours. Your own `# ` comments are fine: only list items right under a `## ` note count as entries to switch on.

It also fails on a rule that's open in a way the Terraform module refuses: ingress for any identity from anywhere, or egress to every project. If the perimeter's owner already has such a rule and means it, accept it by title with `--allow-open TITLE`. Other rules can still be too broad, so read each one: a rule that admits named accounts from anywhere passes.

`--live` also compares the project numbers and folder IDs with Databricks' page. It needs the Google Cloud SDK; `--no-gcloud` skips the parser, and with it the checks for unknown fields and open rules.

### Annotated files

For files a security team reviews and applies later, add `--annotate`. Every Databricks project number, folder and service account, and every project you pass or `--label`, gets an inline comment saying what it is, and every rule a note saying what it's for. Entries the flags didn't choose are written commented out, under a note that says when to switch them on:

- operations on APIs the perimeter doesn't restrict yet, to go in with the change that restricts the API. A rule with no API restricted yet is written commented out as a whole, without the optional entries below: rerun the script once the APIs are restricted,
- the us-central1 projects for creating a workspace, a BigQuery entry for Lakehouse Federation if the perimeter restricts BigQuery and `--bigquery-federation` is off, an audit log delivery rule with a placeholder project, and a system tables egress rule, which `--system-tables-egress` writes switched on,
- entries from the example rules on Databricks' [inbound Private Service Connect page](https://docs.databricks.com/gcp/en/security/network/front-end/front-end-private-connect#configure-vpc-service-controls-optional) that the [classic page's example](https://docs.databricks.com/gcp/en/security/network/classic/private-service-connect#configure-vpc-service-controls-optional) and the module don't have: `artifactregistry.googleapis.com/DockerRead` in the egress rule, and `container.googleapis.com` if the perimeter restricts it.

Two more options:

- `--restricted-service` names the APIs a perimeter restricts today, if you can't export it; repeat it for each. The printed create commands then restrict only those. If `storage.googleapis.com` isn't one of them, the script warns and leaves out the Cloud Storage rules, or with `--annotate` writes them to switch on later: the perimeter then doesn't protect the Cloud Storage buckets in its projects, such as the workspace bucket and Unity Catalog data stored there, and the Terraform module refuses that setting.
- `--label` sets the comment for one of your projects or accounts. It needs `--annotate`.

For example:

```bash
python scripts/render_gcloud.py \
  --region us-central1 \
  --compute-project 111111111111 \
  --serverless-folder all \
  --serverless-identity serviceAccount:CREDENTIAL@uc-uscentral1.iam.gserviceaccount.com \
  --restricted-service storage.googleapis.com --restricted-service bigquery.googleapis.com \
  --annotate --label 111111111111="production workspace project"
```

Lines that start with `# ` are entries to switch on: delete the `# ` after the indent on each of their lines. If the file has no active rule, it also holds a `[]` line: delete that too, as its note says, or gcloud can't read the file. Lines that start with `## ` explain. With the comments taken out, the files hold the same rules as without `--annotate`. It works with `--merge-with` too, and leaves the owner's rules as exported. [`gcloud/`](../gcloud) has a sample.

[Check the files](#check-the-files) before they go anywhere.

## Add the rules to a perimeter you already have

A project can be in only one regular perimeter. If yours are already in one, add Databricks' rules to that perimeter with its owner instead of creating a second one: see [Existing perimeter](shared-perimeter.md), with Terraform or with gcloud.

## Remove it

Set `enforce = false` and apply first, so that a mistake in the next step doesn't matter. Then:

```bash
terraform destroy -target=module.perimeter -target=module.alerts
```

The targets matter if the template created your access policy. The policy can hold other teams' perimeters too, so the template refuses to delete it.

Destroying `module.alerts` deletes the log bucket, with the denials and perimeter changes it holds, and the sink that fills it. Google deletes the bucket for good after 7 days; until then `gcloud logging buckets undelete` restores it. Export what you want to keep first, with the read commands in [Operate](operate.md#alerts) and a `--freshness` longer than their 7 days for older entries. With `existing_perimeter`, the destroy removes only the module's rules and the access levels it created; the owner's perimeter stays.

With gcloud, delete a perimeter you created:

```bash
gcloud access-context-manager perimeters delete databricks --policy=POLICY_NUMBER
```

In a perimeter someone else owns, don't delete it. If you enforced Databricks' rules, [put back the enforced configuration](shared-perimeter.md#with-gcloud) from your export. Either way, remove Databricks' rules from its dry run with the owner.
