#!/usr/bin/env bash
# Runs a one-off ECS task and waits for it. Fails if the task fails.
# Called by Terraform (terraform/modules/platform/services.tf).
set -euo pipefail
: "${REGION:?}" "${CLUSTER:?}" "${TASK_DEFINITION:?}" "${SUBNETS:?}" "${SECURITY_GROUP:?}" "${LOG_GROUP:?}"
export AWS_DEFAULT_REGION=$REGION AWS_PAGER=""

task=$(aws ecs run-task --cluster "$CLUSTER" --task-definition "$TASK_DEFINITION" --launch-type FARGATE \
  --network-configuration "awsvpcConfiguration={subnets=[$SUBNETS],securityGroups=[$SECURITY_GROUP],assignPublicIp=DISABLED}" \
  --query 'tasks[0].taskArn' --output text)
if [[ -z $task || $task == None ]]; then
  echo "ECS did not start the task" >&2
  exit 1
fi
echo "started ${task##*/}"

aws ecs wait tasks-stopped --cluster "$CLUSTER" --tasks "$task"
read -r code reason < <(aws ecs describe-tasks --cluster "$CLUSTER" --tasks "$task" \
  --query 'tasks[0].[containers[0].exitCode, stoppedReason]' --output text)

aws logs get-log-events --log-group-name "$LOG_GROUP" --log-stream-name "run/release/${task##*/}" --limit 60 \
  --query 'events[].message' --output text | tr '\t' '\n' || true

if [[ $code != 0 ]]; then
  echo "release task failed: exit code $code, $reason" >&2
  exit 1
fi
