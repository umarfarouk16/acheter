#!/usr/bin/env bash
# Moves the shop to the standby region, or sends customers back.
#
#   scripts/failover.sh start      promote the database, start services, switch customers
#   scripts/failover.sh switch-back   send customers to the main region again
#
# Plain AWS CLI, so it also works from your computer when GitHub is down.
# "start" cannot be undone for the database: the copy becomes its own database.
# Destroy and rebuild the standby afterwards.
set -euo pipefail
export AWS_PAGER=""
MAIN=us-east-1 STANDBY=us-west-2 NAME=acheter-prod
SERVICES=(notify orders payments warehouse store) # store last: it calls the others

switch() { # 1 = standby, 0 = main region
  local wanted=$1 state=OK
  [[ $wanted == 1 ]] && state=ALARM
  for _ in {1..20}; do
    aws cloudwatch put-metric-data --region $STANDBY --namespace Acheter/Failover \
      --metric-name UseStandby --dimensions Environment=$NAME --value "$wanted"
    [[ $(aws cloudwatch describe-alarms --region $STANDBY --alarm-names $NAME-failover-switch \
      --query 'MetricAlarms[0].StateValue' --output text) == "$state" ]] && return
    sleep 15
  done
  echo "the switch did not change to $state" >&2
  return 1
}

case ${1:-} in
  start)
    date -u +"%H:%M:%S started"
    lag=$(aws cloudwatch get-metric-statistics --region $STANDBY --namespace AWS/RDS --metric-name ReplicaLag \
      --dimensions Name=DBInstanceIdentifier,Value=$NAME-dr --statistics Maximum --period 60 \
      --start-time "$(python3 -c 'import datetime as d; print((d.datetime.now(d.timezone.utc)-d.timedelta(minutes=10)).isoformat())')" \
      --end-time "$(python3 -c 'import datetime as d; print(d.datetime.now(d.timezone.utc).isoformat())')" \
      --query 'max(Datapoints[].Maximum)' --output text || echo unknown)
    echo "standby database was at most ${lag} seconds behind in the last 10 minutes"

    echo "1. stopping the main region, so that only one database takes orders"
    for service in "${SERVICES[@]}"; do
      if ! { aws application-autoscaling register-scalable-target --region $MAIN --service-namespace ecs \
          --scalable-dimension ecs:service:DesiredCount --resource-id "service/$NAME/$service" --min-capacity 0 --max-capacity 0 \
        && aws ecs update-service --region $MAIN --cluster $NAME --service "$service" --desired-count 0; } > /dev/null 2>&1; then
        echo "   could not stop $service in $MAIN. Expected if the region is down."
      fi
    done

    echo "2. promoting the standby database"
    source=$(aws rds describe-db-instances --region $STANDBY --db-instance-identifier $NAME-dr \
      --query 'DBInstances[0].ReadReplicaSourceDBInstanceIdentifier' --output text)
    if [[ $source != None ]]; then
      aws rds promote-read-replica --region $STANDBY --db-instance-identifier $NAME-dr > /dev/null
      for _ in {1..80}; do
        read -r status source < <(aws rds describe-db-instances --region $STANDBY --db-instance-identifier $NAME-dr \
          --query 'DBInstances[0].[DBInstanceStatus,ReadReplicaSourceDBInstanceIdentifier]' --output text)
        [[ $status == available && $source == None ]] && break
        sleep 15
      done
      [[ $status == available && $source == None ]] || { echo "the database was not promoted in 20 minutes" >&2; exit 1; }
    fi
    date -u +"%H:%M:%S database ready"

    echo "3. starting the services"
    for service in "${SERVICES[@]}"; do
      aws application-autoscaling register-scalable-target --region $STANDBY --service-namespace ecs \
        --scalable-dimension ecs:service:DesiredCount --resource-id "service/$NAME-dr/$service" \
        --min-capacity 2 --max-capacity "$([[ $service == store ]] && echo 4 || echo 3)" > /dev/null
      aws ecs update-service --region $STANDBY --cluster $NAME-dr --service "$service" --desired-count 2 > /dev/null
    done
    aws ecs wait services-stable --region $STANDBY --cluster $NAME-dr --services "${SERVICES[@]}"
    date -u +"%H:%M:%S services ready"

    echo "4. switching customers to $STANDBY"
    switch 1
    date -u +"%H:%M:%S switched. DNS and CloudFront follow within a few minutes."
    ;;
  switch-back)
    running=$(aws ecs describe-services --region $MAIN --cluster $NAME --services store --query 'services[0].runningCount' --output text)
    [[ $running -ge 1 ]] || { echo "the store is not running in $MAIN, so customers stay where they are" >&2; exit 1; }
    switch 0
    echo "customers are going back to $MAIN. Orders taken in $STANDBY are not copied back."
    ;;
  *)
    echo "usage: $0 start|switch-back" >&2
    exit 1
    ;;
esac
