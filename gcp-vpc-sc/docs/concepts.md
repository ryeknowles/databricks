# Concepts

What a perimeter is, how Databricks crosses it, and what it can't do. Ten minutes, no prior knowledge of VPC Service Controls needed.

## The problem it solves

IAM answers one question: *who* is calling? If someone copies a service account key or a token, they are that identity, from anywhere.

VPC Service Controls adds a second question: *where* is the call coming from? You draw a perimeter around a set of projects. Calls to Google APIs between those projects work as before. Calls that cross the line, in either direction, are refused unless a rule allows them. IAM still applies, so a request needs both.

| Term | Meaning |
|---|---|
| **Service perimeter** | The line. It contains projects, and protects a list of Google APIs in them |
| **Restricted service** | An API the perimeter protects, such as `storage.googleapis.com`. Other APIs aren't affected |
| **Ingress rule** | Lets a caller outside reach something inside |
| **Egress rule** | Lets a caller inside reach something outside |
| **Access level** | A named condition on the caller, here a list of public IP ranges. Ingress rules use it to say "from our office" |
| **Access policy** | The container for perimeters and access levels. An organization has one at organization level, and can have more for specific folders or projects |
| **Dry run** | A second copy of the perimeter's configuration that only logs what it would refuse |

An ingress rule has three parts, and a request must match all of them:

- **Who**: named identities, or a type such as `ANY_IDENTITY`.
- **From where**: a project, a folder, a VPC network, an access level, or a Private Service Connect endpoint. If a rule lists several sources, any one is enough.
- **To what**: which projects, which APIs, and optionally which methods.

If any one rule matches, the request is allowed.

## How Databricks crosses the line

Databricks manages your workspace from its own Google Cloud projects. Those are outside your perimeter, always. This is every crossing a typical deployment makes:

```mermaid
flowchart TB
  subgraph dbx["Databricks' projects, outside"]
    cp["Control plane"]
    uc["Unity Catalog"]
    sl["Serverless compute"]
    al["Audit log delivery"]
    as["Asset project"]
  end
  subgraph you["Your perimeter"]
    vpc["Classic clusters in your VPC"]
    ws[("Workspace bucket")]
    lake[("Data lake")]
    logs[("Audit log bucket")]
  end
  cp -- "1: create VMs, use the workspace bucket" --> ws
  cp -- "2: check external locations, upload files" --> lake
  uc -- "2: Unity Catalog" --> lake
  sl -- "3: read and write data" --> lake
  sl -- "3: maintenance" --> ws
  al -- "4: deliver logs" --> logs
  vpc -- "5: get images and managed files" --> as
  vpc -- "inside, no rule" --> lake
```

| # | Direction | Who | Rule the module adds |
|---|---|---|---|
| 1 | In | Control plane and Unity Catalog, to your compute projects | `databricks-control-plane` |
| 2 | In | Control plane and Unity Catalog, to your data projects | `databricks-control-plane-data` |
| 3 | In | Serverless compute | `databricks-serverless-folder` or `databricks-serverless-psc-endpoint` |
| 4 | In | Audit log delivery | `databricks-audit-log-delivery` |
| 5 | Out | Classic compute | `databricks-managed-resources` |

Your own crossings come on top: administrators on laptops, CI/CD pipelines, BI tools, and data or encryption keys in projects you leave outside. Databricks' documentation doesn't cover these, and they're often what breaks first. [Plan](plan.md) deals with them before you enforce anything.

## Classic and serverless are opposites

| | Classic compute | Serverless compute |
|---|---|---|
| Runs in | Your VPC, in your project | Databricks' projects |
| Relative to your perimeter | Inside | Outside |
| To reach your data | Needs no rule, if the data is in the same perimeter | Needs an ingress rule |
| To reach Databricks | Needs an egress rule | Not your perimeter's concern |
| Can the perimeter stop it sending data elsewhere? | Yes, to Google APIs the perimeter protects | No. Use [serverless egress control](https://docs.databricks.com/gcp/en/security/network/serverless-network-security/network-policies) |

This is why a rule set written for clusters fails as soon as someone starts a serverless SQL warehouse.

## What a perimeter doesn't do

Pair the perimeter with the control in the last column.

| It doesn't | Because | Use |
|---|---|---|
| Stop a stolen **Databricks** login | The query runs on compute you've already admitted | [Inbound Private Service Connect](https://docs.databricks.com/gcp/en/security/network/front-end/front-end-private-connect), [IP access lists](https://docs.databricks.com/gcp/en/security/network/front-end/ip-access-list), SSO |
| Stop clusters reaching the internet | It only governs Google APIs | [VPC firewall rules](https://docs.databricks.com/gcp/en/security/network/classic/firewall) |
| Limit where serverless compute sends data | Serverless runs outside it | [Serverless egress control](https://docs.databricks.com/gcp/en/security/network/serverless-network-security/network-policies) |
| Protect data in Databricks [default storage](https://docs.databricks.com/gcp/en/storage/default-storage) | Those buckets aren't in your projects | Keep sensitive data in your own buckets |
| Replace IAM or Unity Catalog grants | It checks where a call comes from, not whether the caller should see the table | Least-privilege grants |
| Protect APIs you don't list | Only restricted services are checked | [Add services](operate.md#protect-another-api) over time, through a dry run |

## The serverless folder is shared

The folder you admit for serverless compute holds projects that [Databricks shares across its customers](https://docs.databricks.com/gcp/en/security/network/serverless-network-security/serverless-firewall-config). On its own, a rule for that folder says "any Databricks serverless workload", not "my workloads". IAM still decides who can read, but you've lost the second question for that path.

So the module refuses a folder rule without identities unless you explicitly set `allow_any_identity`, and then warns at every plan. Databricks' page offers **Any identity** for this rule, which is why the setting exists. Name your own service accounts, or use a [dedicated endpoint](serverless.md#option-b-a-dedicated-private-endpoint), or both.

## Dry run and enforced

A perimeter holds two configurations: what's enforced, and what's in dry run. This template always fills in the dry run. `enforce = true` copies the same rules to the enforced side.

- In dry run, a request that breaks a rule succeeds, and an audit log entry says it would have been refused.
- Dry run logs only [requests that the enforced configuration allows](https://cloud.google.com/vpc-service-controls/docs/dry-run-mode). So once you've enforced, use dry run to test making the perimeter *stricter*. It can't tell you that a new "allow" rule works.
- Access levels have no dry run. A change to an IP range goes straight to the enforced configuration.
- In a December 2026 test, the dry run didn't log requests from serverless SQL warehouses at all, though enforcing refused them at once. It did log classic clusters and people. An earlier test, in November 2026, did log serverless requests, so don't rely on it either way: [test serverless rules enforced](serverless.md#test-serverless-rules-enforced), on a test project.
- Changes can take [up to 30 minutes](https://cloud.google.com/vpc-service-controls/docs/manage-service-perimeters) to apply.

Next: [Plan](plan.md)
