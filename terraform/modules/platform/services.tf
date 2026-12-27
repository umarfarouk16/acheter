locals {
  ca_bundle = "/etc/ssl/rds-global-bundle.pem" # inside the images

  # Reached by name through Service Connect, as in Docker Compose
  internal_url = { for s, port in local.ports : s => "http://acheter-${s}:${port}" }

  common_environment = {
    AWS_REGION   = local.region
    FLASK_ENV    = "production"
    RELEASE      = var.release
    MYSQL_HOST   = module.database.address
    MYSQL_PORT   = "3306"
    MYSQL_SSL_CA = local.ca_bundle
  }

  environment = {
    store = {
      TRUSTED_PROXIES         = "2" # CloudFront and the load balancer
      SQL_CONSOLE             = "off"
      RATELIMIT_STORAGE_URL   = module.cache.url
      S3_BUCKET               = local.files_bucket
      S3_PUBLIC_URL           = "https://${var.hostnames["store"]}"
      STATIC_URL_PATH         = "/static/${var.release}"
      ORDER_EMAIL_QUEUE_URL   = module.queue.url
      WAREHOUSE_SERVICE_URL   = local.internal_url["warehouse"]
      ORDERS_SERVICE_URL      = local.internal_url["orders"]
      PAYMENTS_SERVICE_URL    = local.internal_url["payments"]
      NOTIFICATION_PUBLIC_URL = "https://${var.hostnames["notify"]}"
      WAREHOUSE_PUBLIC_URL    = "https://${var.hostnames["warehouse"]}"
      ORDERS_PUBLIC_URL       = "https://${var.hostnames["orders"]}"
      PAYMENTS_PUBLIC_URL     = "https://${var.hostnames["payments"]}"
    }
    notify    = { ORDER_EMAIL_QUEUE_URL = module.queue.url }
    warehouse = { STORE_SERVICE_URL = local.internal_url["store"] }
    orders    = {}
    payments  = {}
  }

  # Secret name => variables taken from it. The shared admin password is only for
  # an environment without Cognito, which is the standby region.
  shared_secrets = {
    service-key  = ["SERVICE_API_KEY"]
    payments-key = ["PAYMENTS_API_KEY"]
    admin-login  = ["ADMIN_USERNAME", "ADMIN_PASSWORD"]
    store        = ["SECRET_KEY"]
  }

  uses = {
    store     = ["store", "service-key", "payments-key", "admin-login"]
    notify    = ["service-key", "admin-login"]
    warehouse = ["service-key", "admin-login"]
    orders    = ["service-key", "admin-login"]
    payments  = ["payments-key", "admin-login"]
  }

  smtp_keys  = ["SMTP_HOST", "SMTP_PORT", "SMTP_USER", "SMTP_PASSWORD", "FROM_EMAIL", "FROM_NAME", "ALWAYS_CC_EMAIL"]
  staff_keys = ["COGNITO_USER_POOL_ID", "COGNITO_CLIENT_ID", "COGNITO_CLIENT_SECRET"]

  service_secrets = {
    for s in keys(local.ports) : s => merge(
      merge([for name in local.uses[s] : { for key in local.shared_secrets[name] : key => { arn = module.secrets.arns[name], key = key } } if name != "admin-login" || var.staff_user_pool == null]...),
      {
        MYSQL_USER     = { arn = module.secrets.arns["db/${s}"], key = "username" }
        MYSQL_PASSWORD = { arn = module.secrets.arns["db/${s}"], key = "password" }
        MYSQL_DB       = { arn = module.secrets.arns["db/${s}"], key = "username" } # same name as the login
      },
      s == "store" ? { REDIS_PASSWORD = { arn = module.cache.secret_arn, key = "REDIS_PASSWORD" } } : {},
      s == "notify" ? { for key in local.smtp_keys : key => { arn = module.smtp.secret_arn, key = key } } : {},
      var.staff_user_pool == null ? {} : { for key in local.staff_keys : key => { arn = module.staff_client[0].secret_arn, key = key } },
    )
  }

  task_statements = {
    store = [
      { Effect = "Allow", Action = ["s3:PutObject"], Resource = ["arn:aws:s3:::${local.files_bucket}/uploads/*"] },
      { Effect = "Allow", Action = ["sqs:SendMessage", "sqs:GetQueueAttributes"], Resource = [module.queue.arn] },
    ]
    notify = [
      { Effect = "Allow", Action = ["sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:GetQueueAttributes"], Resource = [module.queue.arn] },
    ]
    warehouse = []
    orders    = []
    payments  = []
  }
}

# ── Release task: databases, tables, demo catalogue and static files ─────────
# Runs before the services change. If it fails, nothing else is released.

resource "aws_cloudwatch_log_group" "release" {
  count = local.is_standby ? 0 : 1

  name              = "/acheter/${var.environment}/release"
  retention_in_days = 14
}

resource "aws_iam_role" "release" {
  for_each = local.is_standby ? toset([]) : toset(["start", "run"])

  name                 = "${local.name}-release-${each.key}"
  permissions_boundary = local.boundary

  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "sts:AssumeRole", Principal = { Service = "ecs-tasks.amazonaws.com" } }]
  })
}

locals {
  release_secrets = local.is_standby ? {} : merge(
    { DB_ADMIN = module.database.admin_secret_arn },
    { for s in keys(local.ports) : "DB_${upper(s)}" => module.secrets.arns["db/${s}"] },
  )
}

resource "aws_iam_role_policy" "release" {
  for_each = local.is_standby ? {} : {
    start = [
      { Effect = "Allow", Action = ["ecr:GetAuthorizationToken"], Resource = ["*"] },
      { Effect = "Allow", Action = ["ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer", "ecr:BatchCheckLayerAvailability"], Resource = ["arn:aws:ecr:*:*:repository/acheter-store"] },
      { Effect = "Allow", Action = ["logs:CreateLogStream", "logs:PutLogEvents"], Resource = ["${aws_cloudwatch_log_group.release[0].arn}:*"] },
      { Effect = "Allow", Action = ["secretsmanager:GetSecretValue"], Resource = values(local.release_secrets) },
    ]
    run = [
      { Effect = "Allow", Action = ["s3:PutObject"], Resource = ["arn:aws:s3:::${local.files_bucket}/static/*"] },
    ]
  }

  name   = "release"
  role   = aws_iam_role.release[each.key].id
  policy = jsonencode({ Version = "2012-10-17", Statement = each.value })
}

resource "aws_ecs_task_definition" "release" {
  count = local.is_standby ? 0 : 1

  family                   = "${local.name}-release"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = 512
  memory                   = 1024
  execution_role_arn       = aws_iam_role.release["start"].arn
  task_role_arn            = aws_iam_role.release["run"].arn

  volume {
    name = "tmp"
  }

  container_definitions = jsonencode([{
    name                   = "release"
    image                  = local.images["store"]
    command                = ["python", "release.py"]
    essential              = true
    readonlyRootFilesystem = true
    environment = [for k, v in merge(local.common_environment, {
      S3_BUCKET = local.files_bucket
    }) : { name = k, value = v }]
    secrets     = [for k, arn in local.release_secrets : { name = k, valueFrom = arn }]
    mountPoints = [{ sourceVolume = "tmp", containerPath = "/tmp", readOnly = false }]
    logConfiguration = {
      logDriver = "awslogs"
      options = {
        awslogs-group         = aws_cloudwatch_log_group.release[0].name
        awslogs-region        = local.region
        awslogs-stream-prefix = "run"
      }
    }
  }])
}

# A provisioner, because Terraform has no resource that runs a task and waits
# for it. Needs the AWS CLI on the machine that runs Terraform.
resource "terraform_data" "release" {
  count = local.is_standby ? 0 : 1

  triggers_replace = [aws_ecs_task_definition.release[0].arn]

  provisioner "local-exec" {
    command = "${path.module}/../../../scripts/run-task.sh"

    environment = {
      REGION          = local.region
      CLUSTER         = module.cluster.arn
      TASK_DEFINITION = aws_ecs_task_definition.release[0].arn
      SUBNETS         = join(",", module.network.app_subnet_ids)
      SECURITY_GROUP  = module.network.security_group_ids["release"]
      LOG_GROUP       = aws_cloudwatch_log_group.release[0].name
    }
  }

  depends_on = [aws_iam_role_policy.release, module.storage]
}

# ── Services ─────────────────────────────────────────────────────────────────
# A task only sees the names that existed when it started, so the four services
# the store calls go first.
module "service" {
  source   = "../ecs-service"
  for_each = toset(["notify", "orders", "payments", "warehouse"])

  name                 = local.name
  service              = each.key
  image                = local.images[each.key]
  port                 = local.ports[each.key]
  min_tasks            = var.scale[each.key].min
  max_tasks            = var.scale[each.key].max
  environment          = merge(local.common_environment, local.environment[each.key])
  secrets              = local.service_secrets[each.key]
  task_statements      = local.task_statements[each.key]
  cluster_arn          = module.cluster.arn
  cluster_name         = module.cluster.name
  namespace_arn        = module.cluster.namespace_arn
  subnet_ids           = module.network.app_subnet_ids
  security_group_id    = module.network.security_group_ids[each.key]
  target_group_arn     = module.load_balancer.target_group_arns[each.key]
  scale_on_queue       = each.key == "notify"
  queue_name           = module.queue.name
  permissions_boundary = local.boundary

  depends_on = [terraform_data.release]
}

module "store" {
  source = "../ecs-service"

  name                 = local.name
  service              = "store"
  image                = local.images["store"]
  port                 = local.ports["store"]
  min_tasks            = var.scale["store"].min
  max_tasks            = var.scale["store"].max
  environment          = merge(local.common_environment, local.environment["store"])
  secrets              = local.service_secrets["store"]
  task_statements      = local.task_statements["store"]
  cluster_arn          = module.cluster.arn
  cluster_name         = module.cluster.name
  namespace_arn        = module.cluster.namespace_arn
  subnet_ids           = module.network.app_subnet_ids
  security_group_id    = module.network.security_group_ids["store"]
  target_group_arn     = module.load_balancer.target_group_arns["store"]
  permissions_boundary = local.boundary

  canary = var.canary_release ? {
    alarm_names           = module.load_balancer.rollback_alarm_names
    next_target_group_arn = module.load_balancer.target_group_arns["store-2"]
    production_rule_arn   = module.load_balancer.store_rule_arns.production
    test_rule_arn         = module.load_balancer.store_rule_arns.test
    test_function_arn     = module.release_test[0].function_arn
    test_hook_role_arn    = module.release_test[0].hook_role_arn
  } : null

  depends_on = [terraform_data.release, module.service]
}

# First launch only: warehouse started before the store's name existed, so it
# restarts once to learn it.
resource "terraform_data" "warehouse_learns_store" {
  count = local.is_standby ? 0 : 1

  triggers_replace = [module.store.service_arn]

  provisioner "local-exec" {
    command = "aws ecs update-service --region \"$REGION\" --cluster \"$CLUSTER\" --service warehouse --force-new-deployment --query service.serviceName --output text && aws ecs wait services-stable --region \"$REGION\" --cluster \"$CLUSTER\" --services warehouse"

    environment = {
      REGION  = local.region
      CLUSTER = module.cluster.name
    }
  }
}
