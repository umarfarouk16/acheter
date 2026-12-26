data "aws_region" "current" {}

locals {
  simple_alarms = merge(
    {
      emails-failed = {
        description = "An order email failed five times. Look at the queue ${var.dead_letter_queue}"
        namespace   = "AWS/SQS", metric = "ApproximateNumberOfMessagesVisible", dimensions = { QueueName = var.dead_letter_queue }
        statistic   = "Maximum", comparison = "GreaterThanThreshold", threshold = 0, periods = 1
      }
      emails-late = {
        description = "An order email has waited more than 2 minutes"
        namespace   = "AWS/SQS", metric = "ApproximateAgeOfOldestMessage", dimensions = { QueueName = var.email_queue }
        statistic   = "Maximum", comparison = "GreaterThanThreshold", threshold = 120, periods = 2
      }
      database-storage = {
        description = "The database has less than 2 GB left"
        namespace   = "AWS/RDS", metric = "FreeStorageSpace", dimensions = { DBInstanceIdentifier = var.database_id }
        statistic   = "Minimum", comparison = "LessThanThreshold", threshold = 2000000000, periods = 1
      }
      database-connections = {
        description = "The database is close to its connection limit, about 60 on this size"
        namespace   = "AWS/RDS", metric = "DatabaseConnections", dimensions = { DBInstanceIdentifier = var.database_id }
        statistic   = "Maximum", comparison = "GreaterThanThreshold", threshold = 45, periods = 2
      }
      database-cpu = {
        description = "The database has been busy for 5 minutes"
        namespace   = "AWS/RDS", metric = "CPUUtilization", dimensions = { DBInstanceIdentifier = var.database_id }
        statistic   = "Average", comparison = "GreaterThanThreshold", threshold = 85, periods = 5
      }
    },
    var.is_replica ? {
      replica-lag = {
        description = "The standby database is more than 5 minutes behind, which misses the recovery target"
        namespace   = "AWS/RDS", metric = "ReplicaLag", dimensions = { DBInstanceIdentifier = var.database_id }
        statistic   = "Maximum", comparison = "GreaterThanThreshold", threshold = 300, periods = 3
      }
    } : {},
  )

  # The store's tasks sit in either of its two groups
  groups = { for s in keys(var.min_tasks) : s => s == "store" ? { a = "store", b = "store-2" } : { a = s } }
}

resource "aws_cloudwatch_metric_alarm" "simple" {
  for_each = local.simple_alarms

  alarm_name          = "${var.name}-${each.key}"
  alarm_description   = each.value.description
  namespace           = each.value.namespace
  metric_name         = each.value.metric
  dimensions          = each.value.dimensions
  statistic           = each.value.statistic
  comparison_operator = each.value.comparison
  threshold           = each.value.threshold
  period              = 60
  evaluation_periods  = each.value.periods
  treat_missing_data  = "notBreaching"
  alarm_actions       = [var.alert_topic_arn]
  ok_actions          = [var.alert_topic_arn]
}

resource "aws_cloudwatch_metric_alarm" "too_few_tasks" {
  for_each = var.min_tasks

  alarm_name          = "${var.name}-${each.key}-too-few-tasks"
  alarm_description   = "${each.key} has fewer than ${each.value} healthy copies"
  comparison_operator = "LessThanThreshold"
  threshold           = each.value
  evaluation_periods  = 3
  treat_missing_data  = "notBreaching"
  alarm_actions       = [var.alert_topic_arn]
  ok_actions          = [var.alert_topic_arn]

  metric_query {
    id          = "total"
    expression  = join("+", [for id in keys(local.groups[each.key]) : "FILL(${id},0)"])
    label       = "healthy ${each.key} tasks"
    return_data = true
  }

  dynamic "metric_query" {
    for_each = local.groups[each.key]

    content {
      id = metric_query.key

      metric {
        namespace   = "AWS/ApplicationELB"
        metric_name = "HealthyHostCount"
        period      = 60
        stat        = "Minimum"
        dimensions = {
          LoadBalancer = var.load_balancer
          TargetGroup  = var.target_groups[metric_query.value]
        }
      }
    }
  }
}

# ── Dashboard ────────────────────────────────────────────────────────────────
locals {
  services = sort(keys(var.target_groups))

  widgets = [
    {
      title = "Requests per minute", stat = "Sum"
      metrics = [for s in local.services :
      ["AWS/ApplicationELB", "RequestCount", "TargetGroup", var.target_groups[s], "LoadBalancer", var.load_balancer, { label = s }]]
    },
    {
      title = "Server errors", stat = "Sum"
      metrics = [for s in local.services :
      ["AWS/ApplicationELB", "HTTPCode_Target_5XX_Count", "TargetGroup", var.target_groups[s], "LoadBalancer", var.load_balancer, { label = s }]]
    },
    {
      title = "Response time, slowest 5% (seconds)", stat = "p95"
      metrics = [for s in local.services :
      ["AWS/ApplicationELB", "TargetResponseTime", "TargetGroup", var.target_groups[s], "LoadBalancer", var.load_balancer, { label = s }]]
    },
    {
      title = "Healthy copies", stat = "Minimum"
      metrics = [for s in local.services :
      ["AWS/ApplicationELB", "HealthyHostCount", "TargetGroup", var.target_groups[s], "LoadBalancer", var.load_balancer, { label = s }]]
    },
    {
      title = "Service CPU (%)", stat = "Average"
      metrics = [for s in local.services :
      ["AWS/ECS", "CPUUtilization", "ServiceName", s, "ClusterName", var.name, { label = s }] if s != "store-2"]
    },
    {
      title = "Emails waiting and failed", stat = "Maximum"
      metrics = [
        ["AWS/SQS", "ApproximateNumberOfMessagesVisible", "QueueName", var.email_queue, { label = "waiting" }],
        ["AWS/SQS", "ApproximateNumberOfMessagesVisible", "QueueName", var.dead_letter_queue, { label = "failed" }],
      ]
    },
    {
      title = "Database", stat = "Average"
      metrics = [
        ["AWS/RDS", "CPUUtilization", "DBInstanceIdentifier", var.database_id, { label = "CPU %" }],
        ["AWS/RDS", "DatabaseConnections", "DBInstanceIdentifier", var.database_id, { label = "connections" }],
      ]
    },
    {
      title = "Redis CPU (%)", stat = "Average"
      metrics = [
        ["AWS/ElastiCache", "EngineCPUUtilization", "CacheClusterId", "${var.cache_id}-001", { label = "copy 1" }],
        ["AWS/ElastiCache", "EngineCPUUtilization", "CacheClusterId", "${var.cache_id}-002", { label = "copy 2" }],
      ]
    },
  ]
}

resource "aws_cloudwatch_dashboard" "main" {
  dashboard_name = var.name

  dashboard_body = jsonencode({
    widgets = [for i, w in local.widgets : {
      type   = "metric"
      x      = (i % 2) * 12
      y      = floor(i / 2) * 6
      width  = 12
      height = 6
      properties = {
        title   = w.title
        stat    = w.stat
        period  = 60
        region  = data.aws_region.current.region
        metrics = w.metrics
        view    = "timeSeries"
      }
    }]
  })
}
