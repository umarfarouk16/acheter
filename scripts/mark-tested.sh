#!/usr/bin/env bash
# Adds the tag dev-passed-COMMIT to the exact images that passed in dev.
#   scripts/mark-tested.sh IMAGES_FILE
set -euo pipefail
release=$(jq -er .release "$1")
tag="dev-passed-$release"
for service in $(jq -r '.image_digests | keys[]' "$1"); do
  digest=$(jq -er --arg s "$service" '.image_digests[$s]' "$1")
  if aws ecr describe-images --repository-name "acheter-$service" --image-ids "imageTag=$tag" > /dev/null 2>&1; then
    echo "acheter-$service already marked"
    continue
  fi
  aws ecr batch-get-image --repository-name "acheter-$service" --image-ids "imageDigest=$digest" --output json > image.json
  jq -j '.images[0].imageManifest' image.json > manifest.json
  aws ecr put-image --repository-name "acheter-$service" --image-tag "$tag" --image-manifest file://manifest.json \
    --image-manifest-media-type "$(jq -r '.images[0].imageManifestMediaType' image.json)" --image-digest "$digest" > /dev/null
  echo "acheter-$service marked $tag"
done
rm -f image.json manifest.json
