#!/usr/bin/env bash
# Deploy to Google Cloud Run from source (Cloud Build builds the Dockerfile).
# Prerequisites: gcloud CLI, a Google Cloud project with billing enabled, and `gcloud auth login`.
set -euo pipefail
PROJECT="${PROJECT:?set PROJECT to your Google Cloud project id}"
REGION="${REGION:-us-central1}"
ALLOWED_REPOS="${ALLOWED_REPOS:-https://github.com/networkx/networkx}"

gcloud services enable run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com --project "$PROJECT"
# One networkx analysis peaked at ~285 MB RSS locally; 2 GiB covers two cached analyses plus a cold one.
gcloud run deploy wake-service \
  --project "$PROJECT" --region "$REGION" --source . \
  --memory 2Gi --cpu 2 --timeout 300 --concurrency 4 --max-instances 2 \
  --set-env-vars "ALLOWED_REPOS=${ALLOWED_REPOS},CACHE_SIZE=2" \
  --allow-unauthenticated
