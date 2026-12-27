#!/usr/bin/env bash
# Prepares the GitHub repository: environments, approval, secrets and
# the rule that checks must pass. Run once, after terraform/bootstrap.
#
#   scripts/github-setup.sh OWNER/REPO
set -euo pipefail
repo=$1
root=$(cd "$(dirname "$0")/.." && pwd)
me=$(gh api user --jq .id)

echo "environments"
for env in dev prod destroy; do
  reviewers='[]'
  [[ $env == prod ]] && reviewers="[{\"type\":\"User\",\"id\":$me}]"
  gh api -X PUT "repos/$repo/environments/$env" --input - > /dev/null <<< \
    "{\"reviewers\":$reviewers,\"deployment_branch_policy\":{\"protected_branches\":false,\"custom_branch_policies\":true}}"
  # Without this, any branch could use the environment and its AWS role
  gh api "repos/$repo/environments/$env/deployment-branch-policies" --jq '.branch_policies[].name' | grep -x main > /dev/null \
    || gh api -X POST "repos/$repo/environments/$env/deployment-branch-policies" -f name=main > /dev/null
done

echo "secrets"
# The role and bucket names contain the AWS account number. As secrets, the public logs hide them.
outputs=$(terraform -chdir="$root/terraform/bootstrap" output -json)
gh secret set TF_STATE_BUCKET --repo "$repo" --body "$(jq -r .state_bucket.value <<< "$outputs")"
for role in plan images dev prod destroy; do
  gh secret set "AWS_ROLE_$(tr '[:lower:]' '[:upper:]' <<< "$role")" --repo "$repo" --body "$(jq -r ".role_arns.value.$role" <<< "$outputs")"
done
read -rp "Your public IPv4 address (dashboards open only from here): " ip
gh secret set STAFF_CIDRS --repo "$repo" --body "[\"$ip/32\"]"

echo "branch rule"
if ! gh api "repos/$repo/rulesets" --jq '.[].name' | grep -x main > /dev/null; then
  gh api -X POST "repos/$repo/rulesets" --input - > /dev/null <<'JSON'
{
  "name": "main",
  "target": "branch",
  "enforcement": "active",
  "conditions": {"ref_name": {"include": ["~DEFAULT_BRANCH"], "exclude": []}},
  "rules": [
    {"type": "deletion"},
    {"type": "non_fast_forward"},
    {"type": "pull_request", "parameters": {"required_approving_review_count": 0, "dismiss_stale_reviews_on_push": false,
      "require_code_owner_review": false, "require_last_push_approval": false, "required_review_thread_resolution": false}},
    {"type": "required_status_checks", "parameters": {"strict_required_status_checks_policy": true,
      "required_status_checks": [{"context": "all checks passed"}]}}
  ]
}
JSON
fi
echo "done"
