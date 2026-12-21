# Rules for gcloud

[`sample-ingress.yaml`](sample-ingress.yaml) and [`sample-egress.yaml`](sample-egress.yaml) show what [`scripts/render_gcloud.py`](../scripts/render_gcloud.py) writes for a us-central1 workspace with classic and serverless compute. The project numbers starting with repeated digits are placeholders; the others are Databricks'.

Don't edit the samples. Generate your own files, as described in [Deploy with gcloud](../docs/deploy.md#deploy-with-gcloud). This is the command behind the samples:

```bash
python scripts/render_gcloud.py \
  --region us-central1 \
  --compute-project 111111111111 --compute-project 222222222222 \
  --data-project 333333333333 \
  --serverless-folder all \
  --serverless-identity serviceAccount:db-uc-credential-example@uc-uscentral1.iam.gserviceaccount.com \
  --serverless-identity serviceAccount:db-1234567890123456@prod-gcp-us-central1.iam.gserviceaccount.com \
  --audit-log-project 333333333333
```
