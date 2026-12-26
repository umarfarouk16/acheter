# The standby in us-west-2. The database copies itself from the main region, and
# the services stay at zero until scripts/failover.sh starts them.
# Needs prod to be running with recovery turned on.

data "aws_acm_certificate" "main" {
  domain   = local.domain
  statuses = ["ISSUED"]
}

data "aws_sns_topic" "alerts" {
  name = "acheter-alerts"
}

data "aws_route53_zone" "main" {
  name = local.domain
}

data "aws_caller_identity" "current" {}

data "aws_db_instance" "main" {
  provider = aws.main

  db_instance_identifier = "acheter-prod"
}

# The copy of the main region's CloudFront tokens
data "aws_secretsmanager_secret" "edge" {
  name = "acheter/prod/edge"
}

data "aws_secretsmanager_secret_version" "edge" {
  secret_id = data.aws_secretsmanager_secret.edge.id
}

locals {
  domain = "cyberfk.live"
  tokens = jsondecode(data.aws_secretsmanager_secret_version.edge.secret_string)

  tags = {
    Project     = "acheter"
    Environment = "prod-dr"
    ManagedBy   = "terraform"
  }

  hostnames = merge(
    { store = local.domain },
    { for s in ["notify", "warehouse", "orders", "payments"] : s => "${s}.${local.domain}" },
  )
}

module "platform" {
  source = "../../modules/platform"

  environment        = "prod-dr"
  cidr               = "10.30.0.0/16"
  highly_available   = false
  canary_release     = false
  store_calls_notify = true
  scale              = { for s in keys(local.hostnames) : s => { min = 0, max = s == "store" ? 4 : 3 } }

  release         = var.release
  image_digests   = var.image_digests
  hostnames       = local.hostnames
  certificate_arn = data.aws_acm_certificate.main.arn
  alert_topic_arn = data.aws_sns_topic.alerts.arn
  from_email      = "orders@${local.domain}"
  from_name       = "Acheter Electronics"
  always_cc_email = var.always_cc_email

  standby = {
    source_db_arn = data.aws_db_instance.main.db_instance_arn
    secret_path   = "acheter/prod"
    files_bucket  = "acheter-prod-files-${data.aws_caller_identity.current.account_id}"
  }

  edge = {
    origin_token = local.tokens["ORIGIN_TOKEN"]
    test_token   = local.tokens["TEST_TOKEN"]
    secret_arn   = data.aws_secretsmanager_secret.edge.arn
    store_url    = "https://${local.domain}"
  }
}

# Used only while the failover switch is on
resource "aws_route53_record" "origin" {
  zone_id        = data.aws_route53_zone.main.zone_id
  name           = "origin.${local.domain}"
  type           = "A"
  set_identifier = "standby"

  failover_routing_policy {
    type = "SECONDARY"
  }

  alias {
    name                   = module.platform.load_balancer.dns_name
    zone_id                = module.platform.load_balancer.zone_id
    evaluate_target_health = false
  }
}
