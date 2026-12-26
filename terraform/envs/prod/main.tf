# The full design: two zones, auto scaling and canary releases.

data "aws_acm_certificate" "main" {
  domain   = local.domain
  statuses = ["ISSUED"]
}

data "aws_sns_topic" "alerts" {
  name = "acheter-alerts"
}

locals {
  domain         = "cyberfk.live"
  standby_region = var.recovery ? "us-west-2" : null

  tags = {
    Project     = "acheter"
    Environment = "prod"
    ManagedBy   = "terraform"
  }

  hostnames = merge(
    { store = local.domain },
    { for s in ["notify", "warehouse", "orders", "payments"] : s => "${s}.${local.domain}" },
  )
}

module "platform" {
  source = "../../modules/platform"

  environment        = "prod"
  cidr               = "10.20.0.0/16"
  highly_available   = true
  canary_release     = true
  store_calls_notify = true

  scale = {
    store     = { min = 2, max = 4 }
    payments  = { min = 2, max = 3 }
    orders    = { min = 2, max = 3 }
    warehouse = { min = 2, max = 3 }
    notify    = { min = 2, max = 3 }
  }

  release                = var.release
  image_digests          = var.image_digests
  hostnames              = local.hostnames
  certificate_arn        = data.aws_acm_certificate.main.arn
  alert_topic_arn        = data.aws_sns_topic.alerts.arn
  staff_user_pool        = "acheter-staff"
  from_email             = "orders@${local.domain}"
  from_name              = "Acheter Electronics"
  always_cc_email        = var.always_cc_email
  secrets_replica_region = local.standby_region

  edge = {
    origin_token = module.edge.origin_token
    test_token   = module.edge.test_token
    secret_arn   = module.edge.secret_arn
    store_url    = module.edge.store_url
  }
}

module "edge" {
  source = "../../modules/edge"

  name                 = "acheter-prod"
  secret_name          = "acheter/prod/edge"
  zone_name            = local.domain
  certificate_arn      = data.aws_acm_certificate.main.arn
  store_hostname       = local.hostnames.store
  dashboard_hostnames  = [for s, h in local.hostnames : h if s != "store"]
  origin_hostname      = "origin.${local.domain}"
  load_balancer        = module.platform.load_balancer
  bucket               = module.platform.bucket
  staff_cidrs          = var.staff_cidrs
  public               = true
  block_common_attacks = var.block_common_attacks
  replica_region       = local.standby_region
  health_check_id      = one(module.failover_switch[*].health_check_id)
}

module "failover_switch" {
  source    = "../../modules/failover-switch"
  count     = var.recovery ? 1 : 0
  providers = { aws = aws.standby }

  name = "acheter-prod"
}
