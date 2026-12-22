# Add the rules to a perimeter you already have

A project can be in only one regular perimeter. If yours are already in one, by name or [through a folder](plan.md#3-get-access), for example one your security team or a partner built, add Databricks' rules to that perimeter with its owner instead of creating a second one.

There are two ways to do it: Terraform, with one resource per rule, or `gcloud`, with merged rule files.

**If the owner manages the perimeter itself with Terraform**, agree the approach with them first. Their next apply removes rules that aren't in their configuration, unless their `google_access_context_manager_service_perimeter` ignores changes to the rule lists. Either they add the rules to their own configuration (the module's `ingress_policies` and `egress_policies` outputs, or the YAML files below), or they ignore those lists and you use the Terraform route.

## With Terraform

Set `existing_perimeter` to the perimeter's short name, and `access_policy_id` to its policy. The module then creates no perimeter. It adds each of its rules to the owner's perimeter as its own resource, and leaves the owner's rules, projects and protected services alone:

```hcl
access_policy_id   = "123456789"
existing_perimeter = "shared_data"

# The services that perimeter protects. Rules only name these.
restricted_services = ["storage.googleapis.com", "bigquery.googleapis.com"]

compute_project_numbers = ["111111111111"] # already members of that perimeter
data_project_numbers    = ["333333333333"]
```

These go next to the rest of your settings, such as `organization_id`, `admin_project_id` and `regions`. `restricted_services` is required here: the module can't read it from the owner's perimeter.

The perimeter needs its own dry run first. If `gcloud access-context-manager perimeters describe` doesn't show `useExplicitDryRunSpec: true`, the first apply fails with `has 'use_explicit_dry_run_spec' set to false but has 'spec' field populated`. Create one by adding a project that's already a member. Nothing enforced changes, but the perimeter then has a separate dry run, which an owner who manages it with Terraform has to keep in their configuration:

```bash
gcloud access-context-manager perimeters dry-run update PERIMETER_NAME \
  --policy=POLICY_NUMBER --add-resources=projects/111111111111
```

The dry run then starts as a copy of the enforced configuration. `enforce = false` adds the rules to the dry run only. `enforce = true` adds the same rules to the enforced configuration too, and setting it back to `false` removes them from there again. `staged.remove_rules` takes a rule out of the dry run while it stays enforced. The owner manages projects and protected services, so `staged` can't add those, and `vpc_accessible_services` must stay unset.

Use version 8.0 or later of the Google provider here. With 7.41, the oldest this module allows, editing a rule deletes it from the dry run and adds it again, so the dry run can log denials in between. Version 8.0 updates it in place.

Apply from one place at a time. Some in-place rule updates rewrite the perimeter's whole rule list without an etag: in the provider's source, those of enforced egress rules up to at least version 8.12, and of enforced ingress rules before 8.3. A change that someone else makes to the same perimeter at that moment can then be lost. Run the applies for the access policy through one pipeline, and check the perimeter afterwards with `gcloud access-context-manager perimeters describe`.

## With gcloud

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
- lists what enforcing would change, from your export: projects, protected services, VPC accessible services, access levels and rules, with what the perimeter would lose first,
- writes `before-ingress.yaml` and `before-egress.yaml`, the enforced rules from your export, and prints the command that puts them back, together with the enforced projects, restricted services and access levels.

[Check the files](deploy.md#check-the-files) next. If the check fails on a rule that the owner already has and means to keep, accept it with `--allow-open`.

Add `--annotate` for [annotated files](deploy.md#annotated-files). The owner's rules stay as exported, and Databricks' operations on APIs the perimeter doesn't protect are written as entries to switch on later instead of being left out.

**Replacing older rules.** Look for rules that already admit Databricks another way, such as a regional serverless project number from an older guide. Prove that the new rules work without them in an [enforced test perimeter](serverless.md#test-serverless-rules-enforced) first. The dry run may not be enough, because it [may not log serverless requests](serverless.md#test-serverless-rules-enforced). Then remove the old rules from the files, update the dry run, and enforce.

**Enforcing.** `dry-run enforce` copies the whole dry-run configuration, including anything else that's staged there. Once a separate dry run exists, the owner's later changes to the enforced configuration don't reach it, and enforcing would undo them: `gcloud access-context-manager perimeters dry-run describe` shows them as removals. The renderer lists them too, as of your export. Agree the timing with the owner, and read the `describe` output first.

**Undoing.** Don't use the `--clear-resources` [rollback](deploy.md#roll-back) on a shared perimeter: it takes the owner's projects out too. Put back the enforced configuration from your export with the `perimeters update` command the renderer prints: the rules in `before-ingress.yaml` and `before-egress.yaml`, and the enforced projects, restricted services and access levels, which `dry-run enforce` copies from the dry run too. It also undoes anything changed in them after the export. It doesn't put back VPC accessible services: the renderer says when the dry run's differ from the enforced ones, and `perimeters update --set-vpc-accessible-services` puts them back. The help for `--set-resources` describes projects; if the perimeter also holds folders or networks, the renderer says so, and if gcloud refuses them, put the projects back with `--add-resources` and `--remove-resources` instead.
