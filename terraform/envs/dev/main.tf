# One copy of everything, for proving that a version works. Staff only.

data "aws_acm_certificate" "main" {
  domain   = local.domain
  statuses = ["ISSUED"]
}

data "aws_sns_topic" "alerts" {
  name = "acheter-alerts"
}

locals {
  domain = "cyberfk.live"

  tags = {
    Project     = "acheter"
    Environment = "dev"
    ManagedBy   = "terraform"
  }

  # warehouse-dev, not warehouse.dev, so that the certificate covers it
  hostnames = merge(
    { store = "dev.${local.domain}" },
    { for s in ["notify", "warehouse", "orders", "payments"] : s => "${s}-dev.${local.domain}" },
  )
}

module "platform" {
  source = "../../modules/platform"

  environment        = "dev"
  cidr               = "10.10.0.0/16"
  highly_available   = false
  canary_release     = false
  store_calls_notify = true
  scale              = { for s in keys(local.hostnames) : s => { min = 1, max = 1 } }

  release         = var.release
  image_digests   = var.image_digests
  hostnames       = local.hostnames
  certificate_arn = data.aws_acm_certificate.main.arn
  alert_topic_arn = data.aws_sns_topic.alerts.arn
  staff_user_pool = "acheter-staff"
  from_email      = "orders-dev@${local.domain}"
  from_name       = "Acheter Electronics (Dev)"
  always_cc_email = var.always_cc_email

  edge = {
    origin_token = module.edge.origin_token
    test_token   = module.edge.test_token
    secret_arn   = module.edge.secret_arn
    store_url    = module.edge.store_url
  }
}

module "edge" {
  source = "../../modules/edge"

  name                 = "acheter-dev"
  secret_name          = "acheter/dev/edge"
  zone_name            = local.domain
  certificate_arn      = data.aws_acm_certificate.main.arn
  store_hostname       = local.hostnames.store
  dashboard_hostnames  = [for s, h in local.hostnames : h if s != "store"]
  origin_hostname      = "origin-dev.${local.domain}"
  load_balancer        = module.platform.load_balancer
  bucket               = module.platform.bucket
  staff_cidrs          = var.staff_cidrs
  public               = false
  block_common_attacks = false
}
