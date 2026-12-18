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

Read the plan before you apply it. Look at `status` (it should start with `DRY RUN`), the project numbers, and the `ingress_policies` and `egress_policies` outputs.

```bash
terraform apply plan
```

## 3. Read the dry-run log

First, give it something to log. Run each of these that you use, because a rule you never exercised is a rule you haven't tested:

| Test | What it exercises |
|---|---|
| Start a classic cluster from stopped, and run `SELECT 1` | Control plane ingress, image egress |
| Run a job on a new job cluster | The same, as the job's identity |
| Read and write a Unity Catalog managed table from the cluster | Compute to data |
| Read and write the same table from a serverless SQL warehouse | Serverless ingress |
| Run a serverless notebook and a serverless job | Serverless ingress |
| `LIST 'gs://BUCKET/PATH'` on serverless | Serverless ingress, the simplest check |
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
gcloud logging read --project=ADMIN_PROJECT_ID --bucket=vpc-sc-denials --location=global \
  --view=_AllLogs --freshness=7d --format=json > denials.json
```

Without `--freshness`, the command covers only the last day.

The script groups the entries and says what each is likely to be:

```text
1 group of denials in 1 log entry, largest first.

1x  dry run  ingress  storage.googleapis.com  NETWORK_NOT_IN_SAME_SERVICE_PERIMETER
  caller:  db-uc-credential-x@uc-uscentral1.iam.gserviceaccount.com (storage credential)
  from:    projects/900000000001
  to:      projects/222222222222
  methods: google.storage.objects.get
  seen:    2026-01-01T00:00:00Z to 2026-01-01T00:00:00Z
  look at: Databricks, but not a control plane project, so probably serverless compute. Check serverless: source and service account.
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

- [ ] The log shows no unexplained denials across a full business cycle.
- [ ] Every test in step 3 ran after the last rule change.
- [ ] At least two administrators are covered by an access level, and have checked it from where they work.
- [ ] The pipeline that would run the rollback is covered by a rule, or runs from outside and never touches a project in the perimeter.
- [ ] The Terraform state is outside the perimeter.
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

This rollback hasn't been run against a real organization yet ([TESTING.md](../TESTING.md)). Check the result, and practice it in dev first: the enforced configuration should hold no projects.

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

## 6. Verify

Repeat the tests in step 3. Everything that worked in dry run should still work. Then check that the perimeter actually blocks something.

**From outside.** On a machine that no rule covers, signed in as someone with IAM access to the bucket:

```bash
gcloud storage ls gs://YOUR_DATA_BUCKET
```

Expect a `403` that says `Request is prohibited by organization's policy` with a `vpcServiceControlsUniqueIdentifier`. If it lists the files, check that the bucket's project is in the perimeter and `storage.googleapis.com` is restricted.

**From inside to outside.** In a notebook on a classic cluster, try to write to a bucket you own in a project outside the perimeter. Expect the same error.

**From serverless.** Run `LIST 'gs://YOUR_DATA_BUCKET/'` on a serverless warehouse. Expect it to work.

Then read [Operate](operate.md).

## Deploy with gcloud

The same steps without Terraform. Generate the rule files:

```bash
python scripts/render_gcloud.py \
  --region us-central1 \
  --compute-project 111111111111 --compute-project 222222222222 \
  --data-project 333333333333 \
  --serverless-folder all \
  --serverless-identity serviceAccount:CREDENTIAL@uc-uscentral1.iam.gserviceaccount.com \
  --serverless-identity serviceAccount:db-WORKSPACE_ID@prod-gcp-us-central1.iam.gserviceaccount.com
```

It writes `out/ingress.yaml` and `out/egress.yaml`, and prints the commands to create the perimeter in dry run, update it and enforce it. Add `--help` for all options. [`gcloud/`](../gcloud) has a sample of the output.

The script covers Databricks' crossings. Add your own people, pipelines and egress to the files by hand. For an administrator coming from an access level named `office`:

```yaml
- title: "platform-admins-from-office"
  ingressFrom:
    identities:
    - "group:platform-admins@example.com"
    sources:
    - accessLevel: "accessPolicies/POLICY_NUMBER/accessLevels/office"
  ingressTo:
    resources:
    - "*"
    operations:
    - serviceName: "*"
```

`dry-run enforce` replaces the enforced configuration with the dry-run one, and leaves the perimeter without a separate dry run. To roll back, use the `--clear-resources` command above, then the `dry-run update` that follows it.

## Add the rules to a perimeter you already have

A project can be in only one regular perimeter. If yours are already in one, for example one your security team or a partner built, add Databricks' rules to that perimeter with its owner instead of creating a second one.

**If the owner manages it with Terraform**, don't change it with `gcloud`: their next apply would undo it. Give them the rules to add to their own configuration instead, either the YAML files below or the module's `ingress_policies` and `egress_policies` outputs. The module in this repository always creates its own perimeter, and its outputs only include services in its own `restricted_services`.

**Otherwise**, export the perimeter and keep the file. Then give it to the renderer:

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
- warns about projects the rules name that aren't listed in the perimeter's resources,
- prints a `dry-run update` with the perimeter's etag, so that the update fails if someone changed the perimeter after your export,
- writes `before-ingress.yaml` and `before-egress.yaml`, the enforced rules from your export, and prints the command that puts them back.

**Replacing older rules.** Look for rules that already admit Databricks another way, such as a regional serverless project number from an older guide. While they're in the dry run, they hide whether the new rules work on their own. To test that, remove them from the files and update the dry run, while the enforced configuration keeps them: anything that still depends on them shows up in the dry-run log. A dry run can't show that a new rule lets in something the enforced configuration [refuses today](concepts.md#dry-run-and-enforced). Test that in a dev perimeter, or after you enforce.

**Enforcing.** `dry-run enforce` copies the whole dry-run configuration, including anything else that's staged there. Once a separate dry run exists, the owner's later changes to the enforced configuration don't reach it, and enforcing would undo them: `gcloud access-context-manager perimeters dry-run describe` shows them as removals. Agree the timing with the owner, and read that output first.

**Undoing.** Don't use the `--clear-resources` [rollback](#roll-back) on a shared perimeter: it takes the owner's projects out too. Put back the enforced rules from your export with the `perimeters update` command the renderer prints. It also undoes anything changed in the rules after the export.

## Remove it

Set `enforce = false` and apply first, so that a mistake in the next step doesn't matter. Then:

```bash
terraform destroy -target=module.perimeter -target=module.alerts
```

The targets matter if the template created your access policy. The policy can hold other teams' perimeters too, so the template refuses to delete it.
