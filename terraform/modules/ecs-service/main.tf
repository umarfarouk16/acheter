data "aws_region" "current" {}

locals {
  full_name = "${var.name}-${var.service}"
  container = "acheter-${var.service}"
}

resource "aws_cloudwatch_log_group" "main" {
  name              = "/acheter/${trimprefix(var.name, "acheter-")}/${var.service}"
  retention_in_days = 14
}

# ── Roles ────────────────────────────────────────────────────────────────────
# "start" pulls the image and reads secrets. "run" is what the app code has.
resource "aws_iam_role" "task" {
  for_each = toset(["start", "run"])

  name                 = "${local.full_name}-${each.key}"
  permissions_boundary = var.permissions_boundary

  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "sts:AssumeRole", Principal = { Service = "ecs-tasks.amazonaws.com" } }]
  })
}

resource "aws_iam_role_policy" "start" {
  name = "start-task"
  role = aws_iam_role.task["start"].id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = ["ecr:GetAuthorizationToken"], Resource = ["*"] },
      {
        Effect   = "Allow"
        Action   = ["ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer", "ecr:BatchCheckLayerAvailability"]
        Resource = ["arn:aws:ecr:*:*:repository/acheter-${var.service}"]
      },
      { Effect = "Allow", Action = ["logs:CreateLogStream", "logs:PutLogEvents"], Resource = ["${aws_cloudwatch_log_group.main.arn}:*"] },
      { Effect = "Allow", Action = ["secretsmanager:GetSecretValue"], Resource = distinct([for s in var.secrets : s.arn]) },
    ]
  })
}

resource "aws_iam_role_policy" "run" {
  count = length(var.task_statements) > 0 ? 1 : 0

  name   = "app"
  role   = aws_iam_role.task["run"].id
  policy = jsonencode({ Version = "2012-10-17", Statement = var.task_statements })
}

# ── Task ─────────────────────────────────────────────────────────────────────
resource "aws_ecs_task_definition" "main" {
  family                   = local.full_name
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = 512
  memory                   = 1024
  execution_role_arn       = aws_iam_role.task["start"].arn
  task_role_arn            = aws_iam_role.task["run"].arn

  runtime_platform {
    operating_system_family = "LINUX"
    cpu_architecture        = "X86_64"
  }

  volume {
    name = "data"
  }

  volume {
    name = "tmp"
  }

  container_definitions = jsonencode([{
    name                   = local.container
    image                  = var.image
    essential              = true
    readonlyRootFilesystem = true
    portMappings           = [{ name = var.service, containerPort = var.port, hostPort = var.port, protocol = "tcp", appProtocol = "http" }]
    environment            = [for k in sort(keys(var.environment)) : { name = k, value = var.environment[k] }]
    secrets                = [for k in sort(keys(var.secrets)) : { name = k, valueFrom = "${var.secrets[k].arn}:${var.secrets[k].key}::" }]
    linuxParameters        = { initProcessEnabled = true }
    mountPoints = [
      { sourceVolume = "data", containerPath = "/data", readOnly = false },
      { sourceVolume = "tmp", containerPath = "/tmp", readOnly = false },
    ]
    healthCheck = {
      command     = ["CMD", "python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:${var.port}/health', timeout=4)"]
      interval    = 15
      timeout     = 5
      retries     = 3
      startPeriod = 60
    }
    logConfiguration = {
      logDriver = "awslogs"
      options = {
        awslogs-group         = aws_cloudwatch_log_group.main.name
        awslogs-region        = data.aws_region.current.region
        awslogs-stream-prefix = "app"
      }
    }
  }])
}

# ── Canary: lets ECS move traffic between the two target groups ──────────────
resource "aws_iam_role" "traffic" {
  count = var.canary == null ? 0 : 1

  name                 = "${local.full_name}-traffic"
  permissions_boundary = var.permissions_boundary

  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "sts:AssumeRole", Principal = { Service = "ecs.amazonaws.com" } }]
  })
}

resource "aws_iam_role_policy" "traffic" {
  count = var.canary == null ? 0 : 1

  name = "move-traffic"
  role = aws_iam_role.traffic[0].id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = ["elasticloadbalancing:Describe*"], Resource = ["*"] },
      {
        Effect   = "Allow"
        Action   = ["elasticloadbalancing:RegisterTargets", "elasticloadbalancing:DeregisterTargets"]
        Resource = [var.target_group_arn, var.canary.next_target_group_arn]
      },
      {
        Effect   = "Allow"
        Action   = ["elasticloadbalancing:ModifyRule"]
        Resource = [var.canary.production_rule_arn, var.canary.test_rule_arn]
      },
    ]
  })
}

# ── Service ──────────────────────────────────────────────────────────────────
resource "aws_ecs_service" "main" {
  name                              = var.service
  cluster                           = var.cluster_arn
  task_definition                   = aws_ecs_task_definition.main.arn
  desired_count                     = var.min_tasks
  launch_type                       = "FARGATE"
  platform_version                  = "LATEST"
  health_check_grace_period_seconds = 60
  propagate_tags                    = "SERVICE"
  enable_ecs_managed_tags           = true

  # Terraform reports a failed or rolled-back release as an error
  wait_for_steady_state = true

  network_configuration {
    subnets          = var.subnet_ids
    security_groups  = [var.security_group_id]
    assign_public_ip = false
  }

  load_balancer {
    target_group_arn = var.target_group_arn
    container_name   = local.container
    container_port   = var.port

    dynamic "advanced_configuration" {
      for_each = var.canary == null ? [] : [var.canary]

      content {
        alternate_target_group_arn = advanced_configuration.value.next_target_group_arn
        production_listener_rule   = advanced_configuration.value.production_rule_arn
        test_listener_rule         = advanced_configuration.value.test_rule_arn
        role_arn                   = aws_iam_role.traffic[0].arn
      }
    }
  }

  service_connect_configuration {
    enabled   = true
    namespace = var.namespace_arn

    service {
      port_name      = var.service
      discovery_name = local.container

      client_alias {
        dns_name = local.container
        port     = var.port
      }
    }
  }

  deployment_configuration {
    strategy             = var.canary == null ? "ROLLING" : "CANARY"
    bake_time_in_minutes = var.canary == null ? null : 5

    dynamic "canary_configuration" {
      for_each = var.canary == null ? [] : [1]

      content {
        canary_percent              = 10
        canary_bake_time_in_minutes = 5
      }
    }

    dynamic "lifecycle_hook" {
      for_each = var.canary == null ? [] : [var.canary]

      content {
        lifecycle_stages = ["POST_TEST_TRAFFIC_SHIFT"]
        hook_target_arn  = lifecycle_hook.value.test_function_arn
        role_arn         = lifecycle_hook.value.test_hook_role_arn
      }
    }
  }

  # Works with rolling updates only. Canary releases roll back on alarms.
  dynamic "deployment_circuit_breaker" {
    for_each = var.canary == null ? [1] : []

    content {
      enable   = true
      rollback = true
    }
  }

  dynamic "alarms" {
    for_each = var.canary == null ? [] : [var.canary]

    content {
      alarm_names = alarms.value.alarm_names
      enable      = true
      rollback    = true
    }
  }

  timeouts {
    create = "30m"
    update = "45m"
    delete = "20m"
  }

  depends_on = [aws_iam_role_policy.start, aws_iam_role_policy.run, aws_iam_role_policy.traffic]

  lifecycle {
    ignore_changes = [desired_count] # auto scaling and failover change it
  }
}

# ── Auto scaling ─────────────────────────────────────────────────────────────
resource "aws_appautoscaling_target" "main" {
  count = var.max_tasks > 1 ? 1 : 0

  service_namespace  = "ecs"
  scalable_dimension = "ecs:service:DesiredCount"
  resource_id        = "service/${var.cluster_name}/${aws_ecs_service.main.name}"
  min_capacity       = var.min_tasks
  max_capacity       = var.max_tasks
}

resource "aws_appautoscaling_policy" "main" {
  count = var.max_tasks > 1 ? 1 : 0

  name               = var.scale_on_queue ? "waiting-messages" : "cpu"
  policy_type        = "TargetTrackingScaling"
  service_namespace  = aws_appautoscaling_target.main[0].service_namespace
  scalable_dimension = aws_appautoscaling_target.main[0].scalable_dimension
  resource_id        = aws_appautoscaling_target.main[0].resource_id

  target_tracking_scaling_policy_configuration {
    target_value       = var.scale_on_queue ? 10 : 60
    scale_out_cooldown = 60
    scale_in_cooldown  = 180

    dynamic "predefined_metric_specification" {
      for_each = var.scale_on_queue ? [] : [1]

      content {
        predefined_metric_type = "ECSServiceAverageCPUUtilization"
      }
    }

    dynamic "customized_metric_specification" {
      for_each = var.scale_on_queue ? [1] : []

      content {
        namespace   = "AWS/SQS"
        metric_name = "ApproximateNumberOfMessagesVisible"
        statistic   = "Average"

        dimensions {
          name  = "QueueName"
          value = var.queue_name
        }
      }
    }
  }
}
