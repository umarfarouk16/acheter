locals {
  dashboards = { for name, s in var.services : name => s if name != "store" }
  priorities = { for i, name in sort(keys(local.dashboards)) : name => 100 + i }

  # The store has a second group for canary releases. ECS moves traffic between
  # the two, and either can be the live one.
  target_groups = merge(
    { for name, s in var.services : name => s.port },
    { store-2 = var.services["store"].port },
  )
}

resource "aws_lb" "main" {
  #checkov:skip=CKV_AWS_150:The nightly destroy must be able to delete it
  #checkov:skip=CKV_AWS_91:The firewall already logs requests, and access logs need another bucket
  #checkov:skip=CKV2_AWS_28:The firewall is attached to CloudFront, the only way in
  name                       = var.name
  load_balancer_type         = "application"
  security_groups            = [var.security_group_id]
  subnets                    = var.subnet_ids
  drop_invalid_header_fields = true
}

resource "aws_lb_target_group" "main" {
  #checkov:skip=CKV_AWS_378:HTTP inside the private network. Section 6 of the plan explains why
  for_each = local.target_groups

  name                 = "${var.name}-${each.key}"
  vpc_id               = var.vpc_id
  target_type          = "ip"
  protocol             = "HTTP"
  port                 = each.value
  deregistration_delay = 30

  health_check {
    path                = "/health"
    matcher             = "200"
    interval            = 15
    timeout             = 5
    healthy_threshold   = 2
    unhealthy_threshold = 3
  }
}

# Anything without our CloudFront header is refused
resource "aws_lb_listener" "https" {
  load_balancer_arn = aws_lb.main.arn
  port              = 443
  protocol          = "HTTPS"
  ssl_policy        = "ELBSecurityPolicy-TLS13-1-2-2021-06"
  certificate_arn   = var.certificate_arn

  default_action {
    type = "fixed-response"

    fixed_response {
      content_type = "text/plain"
      message_body = "Forbidden"
      status_code  = "403"
    }
  }
}

# Calls between services use the private network, and the SQL console stays off
resource "aws_lb_listener_rule" "never_public" {
  listener_arn = aws_lb_listener.https.arn
  priority     = 1

  condition {
    path_pattern {
      values = ["/internal/*", "/sql", "/sql/*", "/api/sql", "/api/sql/*"]
    }
  }

  action {
    type = "fixed-response"

    fixed_response {
      content_type = "text/plain"
      message_body = "Not found"
      status_code  = "404"
    }
  }

  tags = { Name = "never-public" }
}

# Reaches the new version during a release, before any customer does
resource "aws_lb_listener_rule" "store_test" {
  listener_arn = aws_lb_listener.https.arn
  priority     = 10

  condition {
    host_header {
      values = [var.services["store"].hostname]
    }
  }

  condition {
    http_header {
      http_header_name = "X-Origin-Token"
      values           = [var.origin_token]
    }
  }

  condition {
    http_header {
      http_header_name = "X-Acheter-Test"
      values           = [var.test_token]
    }
  }

  condition {
    http_header {
      http_header_name = "X-Acheter-Version"
      values           = ["next"]
    }
  }

  action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.main["store"].arn
  }

  tags = { Name = "store-test" }

  lifecycle {
    ignore_changes = [action] # ECS moves traffic during releases
  }
}

resource "aws_lb_listener_rule" "store" {
  listener_arn = aws_lb_listener.https.arn
  priority     = 20

  condition {
    host_header {
      values = [var.services["store"].hostname]
    }
  }

  condition {
    http_header {
      http_header_name = "X-Origin-Token"
      values           = [var.origin_token]
    }
  }

  action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.main["store"].arn
  }

  tags = { Name = "store" }

  lifecycle {
    ignore_changes = [action] # ECS moves traffic during releases
  }
}

resource "aws_lb_listener_rule" "dashboard" {
  for_each = local.dashboards

  listener_arn = aws_lb_listener.https.arn
  priority     = local.priorities[each.key]

  condition {
    host_header {
      values = [each.value.hostname]
    }
  }

  condition {
    http_header {
      http_header_name = "X-Origin-Token"
      values           = [var.origin_token]
    }
  }

  action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.main[each.key].arn
  }

  tags = { Name = each.key }
}

# ── Alarms that roll a canary release back ───────────────────────────────────
locals {
  rollback_alarms = {
    errors = {
      description = "The store returned at least 5 server errors in a minute"
      metric      = "HTTPCode_Target_5XX_Count"
      stat        = "Sum"
      expression  = "FILL(a,0)+FILL(b,0)"
      threshold   = 5
      periods     = 1
    }
    slow = {
      description = "The slowest 5% of store pages took over 2 seconds for 3 minutes"
      metric      = "TargetResponseTime"
      stat        = "p95"
      expression  = "MAX([FILL(a,0),FILL(b,0)])"
      threshold   = 2
      periods     = 3
    }
    unhealthy = {
      description = "A store task failed its health check for 3 minutes"
      metric      = "UnHealthyHostCount"
      stat        = "Maximum"
      expression  = "FILL(a,0)+FILL(b,0)"
      threshold   = 1
      periods     = 3
    }
  }
}

resource "aws_cloudwatch_metric_alarm" "rollback" {
  #checkov:skip=CKV_AWS_319:ECS watches these alarms, so they need no actions of their own
  for_each = local.rollback_alarms

  alarm_name          = "${var.name}-store-${each.key}"
  alarm_description   = each.value.description
  comparison_operator = "GreaterThanOrEqualToThreshold"
  threshold           = each.value.threshold
  evaluation_periods  = each.value.periods
  treat_missing_data  = "notBreaching"

  metric_query {
    id          = "total"
    expression  = each.value.expression
    label       = each.key
    return_data = true
  }

  dynamic "metric_query" {
    for_each = { a = "store", b = "store-2" }

    content {
      id = metric_query.key

      metric {
        namespace   = "AWS/ApplicationELB"
        metric_name = each.value.metric
        period      = 60
        stat        = each.value.stat
        dimensions = {
          LoadBalancer = aws_lb.main.arn_suffix
          TargetGroup  = aws_lb_target_group.main[metric_query.value].arn_suffix
        }
      }
    }
  }
}
