#!/usr/bin/env bash
# Finds the five images built from a commit, checks who built them, and writes
# their digests for Terraform.
#
#   scripts/resolve-images.sh COMMIT OUTPUT_FILE [--tested]
#
# --tested accepts only images that passed a test purchase in dev.
set -euo pipefail
release=$1 output=$2 prefix=""
[[ ${3:-} == --tested ]] && prefix="dev-passed-"
: "${GITHUB_REPOSITORY:?}" "${AWS_REGION:?}"
[[ $release =~ ^[0-9a-f]{40}$ ]] || { echo "give the full 40-character commit" >&2; exit 1; }

registry="$(aws sts get-caller-identity --query Account --output text).dkr.ecr.$AWS_REGION.amazonaws.com"
digests="{}"
for service in store notify warehouse orders payments; do
  if ! digest=$(aws ecr describe-images --repository-name "acheter-$service" --image-ids "imageTag=$prefix$release" \
    --query 'imageDetails[0].imageDigest' --output text 2>/dev/null); then
    [[ -n $prefix ]] && echo "acheter-$service: $release has not passed in dev. Run the dev workflow first." >&2 \
      || echo "acheter-$service: no image for $release. Did the images workflow finish?" >&2
    exit 1
  fi
  # Refuses images that this repository's images workflow did not build from main
  gh attestation verify "oci://$registry/acheter-$service@$digest" --repo "$GITHUB_REPOSITORY" \
    --signer-workflow "$GITHUB_REPOSITORY/.github/workflows/images.yml" --source-ref refs/heads/main \
    --source-digest "$release" > /dev/null
  echo "acheter-$service ${digest:0:19} signature ok"
  digests=$(jq -c --arg s "$service" --arg d "$digest" '. + {($s): $d}' <<< "$digests")
done
jq -n --arg release "$release" --argjson d "$digests" '{release: $release, image_digests: $d}' > "$output"
