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

Replace every value in `terraform.tfvars`, then add the blocks from [`use-cases/`](../template/use-cases) that apply to you. The files are complete blocks to paste, not files to layer: a second `serverless = {...}` replaces the first.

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

The script groups the entries and says what each is likely to be. An empty file is an error, not a clean result: `gcloud` writes `[]` when it finds nothing.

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
| Databricks, and you use the feature | Set the module variable the script names |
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

This empties only the enforced configuration, and takes every project out of it, so don't use it on a perimeter you share with another team ([undo there instead](#add-the-rules-to-a-perimeter-you-already-have)). A perimeter that Terraform manages keeps its dry run. One that you enforced with `gcloud ... dry-run enforce` has no separate dry run any more, so after this command nothing is logged either. Put the projects back into its dry run:

```bash
gcloud access-context-manager perimeters dry-run update databricks --policy=POLICY_NUMBER \
  --add-resources=projects/111111111111,projects/222222222222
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

For a perimeter someone else owns, see [With gcloud](#with-gcloud) below instead.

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

It writes `out/ingress.yaml` and `out/egress.yaml`, and prints the commands to create the perimeter in dry run, update it and enforce it. Add `--help` for all options. [`gcloud/`](../gcloud) has a sample of the output.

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

It reads each file with gcloud's own parser, as written and with every entry switched on. That runs offline, with no sign-in. It fails on fields the API doesn't define: gcloud refuses one at the top of a rule, but accepts one inside it, such as a misspelled `methodSelectors`. It also fails on a placeholder that `--annotate` writes or these docs use, such as `AUDIT_LOG_BUCKET_PROJECT_NUMBER` or `CREDENTIAL`, left in a line that isn't commented out; your own placeholders aren't checked. It lists project numbers that aren't Databricks', for you to confirm they're yours. `--live` also compares the project numbers and folder IDs with Databricks' page. It needs the Google Cloud SDK; `--no-gcloud` skips the parser.

### Annotated files

For files a security team reviews and applies later, add `--annotate`. Every Databricks project number, folder and service account, and every project you pass or `--label`, gets an inline comment saying what it is, and every rule a note saying what it's for. Entries the flags didn't choose are written commented out, under a note that says when to switch them on:

- operations on APIs the perimeter doesn't restrict yet, to go in with the change that restricts the API. A rule with no API restricted yet is written commented out as a whole, without the optional entries below: rerun the script once the APIs are restricted,
- the us-central1 projects for creating a workspace, a BigQuery entry for Lakehouse Federation if the perimeter restricts BigQuery and `--bigquery-federation` is off, an audit log delivery rule with a placeholder project, and a system tables egress rule, which `--system-tables-egress` writes switched on,
- entries from the example rules on Databricks' [inbound Private Service Connect page](https://docs.databricks.com/gcp/en/security/network/front-end/front-end-private-connect#configure-vpc-service-controls-optional) that the [classic page's example](https://docs.databricks.com/gcp/en/security/network/classic/private-service-connect#configure-vpc-service-controls-optional) and the module don't have: `artifactregistry.googleapis.com/DockerRead` in the egress rule, and `container.googleapis.com` if the perimeter restricts it.

If you can't export the perimeter, `--restricted-service` names the APIs it restricts today; repeat it for each. The printed create commands then restrict only those. If `storage.googleapis.com` isn't one of them, the script warns and leaves out the Cloud Storage rules, or with `--annotate` writes them to switch on later: the perimeter then doesn't protect the Cloud Storage buckets in its projects, such as the workspace bucket and Unity Catalog data stored there, and the Terraform module refuses that setting. `--label` sets the comment for one of your projects or accounts:

```bash
python scripts/render_gcloud.py \
  --region us-central1 \
  --compute-project 111111111111 \
  --serverless-folder all \
  --serverless-identity serviceAccount:CREDENTIAL@uc-uscentral1.iam.gserviceaccount.com \
  --restricted-service storage.googleapis.com --restricted-service bigquery.googleapis.com \
  --annotate --label 111111111111="production workspace project"
```

Lines that start with `# ` are entries to switch on: delete the `# ` after the indent on each of their lines. Lines that start with `## ` explain. With the comments taken out, the files hold the same rules as without `--annotate`. It works with `--merge-with` too, and leaves the owner's rules as exported. [`gcloud/`](../gcloud) has a sample.

[Check the files](#check-the-files) before they go anywhere.

## Add the rules to a perimeter you already have

A project can be in only one regular perimeter. If yours are already in one, by name or [through a folder](plan.md#3-get-access), for example one your security team or a partner built, add Databricks' rules to that perimeter with its owner instead of creating a second one.

There are two ways to do it: Terraform, with one resource per rule, or `gcloud`, with merged rule files.

**If the owner manages the perimeter itself with Terraform**, agree the approach with them first. Their next apply removes rules that aren't in their configuration, unless their `google_access_context_manager_service_perimeter` ignores changes to the rule lists. Either they add the rules to their own configuration (the module's `ingress_policies` and `egress_policies` outputs, or the YAML files below), or they ignore those lists and you use the Terraform route.

### With Terraform

Set `existing_perimeter` to the perimeter's short name, and `access_policy_id` to its policy. The module then creates no perimeter. It adds each of its rules to the owner's perimeter as its own resource, and leaves the owner's rules, projects and protected services alone:

```hcl
access_policy_id   = "123456789"
existing_perimeter = "shared_data"

# The services that perimeter protects. Rules only name these.
restricted_services = ["storage.googleapis.com", "bigquery.googleapis.com"]

compute_project_numbers = ["111111111111"] # already members of that perimeter
data_project_numbers    = ["333333333333"]
```

The perimeter needs its own dry run first. If `gcloud access-context-manager perimeters describe` doesn't show `useExplicitDryRunSpec: true`, the first apply fails with `has 'use_explicit_dry_run_spec' set to false but has 'spec' field populated`. Create one by adding a project that's already a member. Nothing enforced changes, but the perimeter then has a separate dry run, which an owner who manages it with Terraform has to keep in their configuration:

```bash
gcloud access-context-manager perimeters dry-run update PERIMETER_NAME \
  --policy=POLICY_NUMBER --add-resources=projects/111111111111
```

The dry run then starts as a copy of the enforced configuration. `enforce = false` adds the rules to the dry run only. `enforce = true` adds the same rules to the enforced configuration too, and setting it back to `false` removes them from there again. `staged.remove_rules` takes a rule out of the dry run while it stays enforced. The owner manages projects and protected services, so `staged` can't add those, and `vpc_accessible_services` must stay unset.

Use version 8.0 or later of the Google provider here. With 7.41, the oldest this module allows, editing a rule deletes it from the dry run and adds it again, so the dry run can log denials in between. Version 8.0 updates it in place.

Apply from one place at a time. Some in-place rule updates rewrite the perimeter's whole rule list without an etag: in the provider's source, those of enforced egress rules up to at least version 8.12, and of enforced ingress rules before 8.3. A change that someone else makes to the same perimeter at that moment can then be lost. Run the applies for the access policy through one pipeline, and check the perimeter afterwards with `gcloud access-context-manager perimeters describe`.

### With gcloud

Export the perimeter and keep the file. Then give it to the renderer:

```bash
gcloud access-context-manager perimeters describe PERIMETER_NAME \
  --policy=POLICY_NUMBER --format=json > perimeter.json

python scripts/render_gcloud.py \
  --region us-central1 \
  --compute-project 111111111111 --data-project 333333333333 \
  --serverless-folder all \
  --serverless-identity serviceAccount:CREDENTIAL@uc-uscentral1.iam.gserviceaccount.com \
  --merge-with perimeter.json
```

The files then hold the perimeter's own rules, in their order, followed by Databricks' rules. They must: `--set-ingress-policies` and `--set-egress-policies` replace the whole list, so a file with only Databricks' rules would delete the owner's. The renderer also:

- starts from the perimeter's dry-run configuration if it has one, and from its enforced configuration if not,
- replaces a rule with the same title as one of Databricks', so a second run updates its rules, and warns about older `databricks-` rules it didn't replace,
- leaves out operations on APIs the perimeter doesn't protect, as the module does,
- warns about projects the rules name that aren't listed in the perimeter's resources, and says how to check them if the perimeter holds folders,
- prints a `dry-run update` with the etag from your export, so that the update fails if anything changed in between. The etag belongs to the whole access policy, so a change to any perimeter in it counts. Export again and rerun,
- writes `before-ingress.yaml` and `before-egress.yaml`, the enforced rules from your export, and prints the command that puts them back, together with the enforced projects, restricted services and access levels.

Add `--annotate` for [annotated files](#annotated-files). The owner's rules stay as exported, and Databricks' operations on APIs the perimeter doesn't protect are written as entries to switch on later instead of being left out.

**Replacing older rules.** Look for rules that already admit Databricks another way, such as a regional serverless project number from an older guide. Prove that the new rules work without them in an [enforced test perimeter](serverless.md#test-serverless-rules-enforced) first. The dry run may not be enough: in a December 2026 test, a dry run with neither rule logged none of the serverless requests that its enforced side let in. Then remove the old rules from the files, update the dry run, and enforce.

**Enforcing.** `dry-run enforce` copies the whole dry-run configuration, including anything else that's staged there. Once a separate dry run exists, the owner's later changes to the enforced configuration don't reach it, and enforcing would undo them: `gcloud access-context-manager perimeters dry-run describe` shows them as removals. Agree the timing with the owner, and read that output first.

**Undoing.** Don't use the `--clear-resources` [rollback](#roll-back) on a shared perimeter: it takes the owner's projects out too. Put back the enforced configuration from your export with the `perimeters update` command the renderer prints: the rules in `before-ingress.yaml` and `before-egress.yaml`, and the enforced projects, restricted services and access levels, which `dry-run enforce` copies from the dry run too. It also undoes anything changed in them after the export. It doesn't put back VPC accessible services: the renderer says when the dry run's differ from the enforced ones, and `perimeters update --set-vpc-accessible-services` puts them back. The help for `--set-resources` describes projects; if the perimeter also holds folders or networks, the renderer says so, and if gcloud refuses them, put the projects back with `--add-resources` and `--remove-resources` instead.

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

In a perimeter someone else owns, don't delete it. If you enforced Databricks' rules, [put back the enforced configuration](#with-gcloud) from your export. Either way, remove Databricks' rules from its dry run with the owner.
