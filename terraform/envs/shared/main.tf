# Stays on between sessions and costs about $0.50 a month: domain, certificates,
# image registry, email domain, staff accounts and the alert addresses.
# Applied by hand, because every other environment depends on it.

data "aws_caller_identity" "current" {}

locals {
  domain   = "cyberfk.live"
  services = toset(["store", "notify", "warehouse", "orders", "payments"])

  tags = {
    Project     = "acheter"
    Environment = "shared"
    ManagedBy   = "terraform"
  }
}

# ── Domain and certificates ──────────────────────────────────────────────────
# Both were created by hand on 2026-12-24. The import blocks adopt them.
import {
  to = aws_route53_zone.main
  id = "Z02751993UO8Q4G57R8AB"
}

import {
  to = aws_acm_certificate.main
  id = "arn:aws:acm:us-east-1:${data.aws_caller_identity.current.account_id}:certificate/9d9613df-e239-492a-b85a-d06787c08c03"
}

resource "aws_route53_zone" "main" {
  #checkov:skip=CKV2_AWS_38:DNSSEC also needs a key at the registrar and a paid KMS key
  #checkov:skip=CKV2_AWS_39:DNS query logs cost extra and add little to a demo
  name    = local.domain
  comment = "Acheter shop"

  lifecycle {
    prevent_destroy = true # a new zone gets other nameservers and breaks the domain
  }
}

resource "aws_acm_certificate" "main" {
  domain_name               = local.domain
  subject_alternative_names = ["*.${local.domain}"]
  validation_method         = "DNS"

  lifecycle {
    create_before_destroy = true
    prevent_destroy       = true
  }
}

resource "aws_acm_certificate" "standby" {
  provider = aws.standby

  domain_name               = local.domain
  subject_alternative_names = ["*.${local.domain}"]
  validation_method         = "DNS"

  lifecycle {
    create_before_destroy = true
  }
}

# One record proves ownership for both names in both regions
resource "aws_route53_record" "certificate" {
  zone_id         = aws_route53_zone.main.zone_id
  name            = one(distinct([for o in aws_acm_certificate.main.domain_validation_options : o.resource_record_name]))
  type            = one(distinct([for o in aws_acm_certificate.main.domain_validation_options : o.resource_record_type]))
  records         = distinct([for o in aws_acm_certificate.main.domain_validation_options : o.resource_record_value])
  ttl             = 300
  allow_overwrite = true # it already exists
}

resource "aws_acm_certificate_validation" "standby" {
  provider = aws.standby

  certificate_arn         = aws_acm_certificate.standby.arn
  validation_record_fqdns = [aws_route53_record.certificate.fqdn]
}

# ── Images ───────────────────────────────────────────────────────────────────
resource "aws_ecr_repository" "service" {
  for_each = local.services

  name                 = "acheter-${each.key}"
  image_tag_mutability = "IMMUTABLE"

  image_scanning_configuration {
    scan_on_push = true
  }

  encryption_configuration {
    encryption_type = "AES256"
  }
}

resource "aws_ecr_lifecycle_policy" "service" {
  for_each = aws_ecr_repository.service

  repository = each.value.name
  policy = jsonencode({
    rules = [{
      rulePriority = 1
      description  = "Remove untagged images after 14 days. Deployed images always have a tag."
      selection    = { tagStatus = "untagged", countType = "sinceImagePushed", countUnit = "days", countNumber = 14 }
      action       = { type = "expire" }
    }]
  })
}

resource "aws_ecr_replication_configuration" "standby" {
  replication_configuration {
    rule {
      destination {
        region      = "us-west-2"
        registry_id = data.aws_caller_identity.current.account_id
      }

      repository_filter {
        filter      = "acheter-"
        filter_type = "PREFIX_MATCH"
      }
    }
  }
}

# ── Email domain, verified in both regions ───────────────────────────────────
module "email" {
  source = "../../modules/acheter-ses"

  ses_domain        = local.domain
  route53_zone_name = aws_route53_zone.main.name
}

module "email_standby" {
  source    = "../../modules/acheter-ses"
  providers = { aws = aws.standby }

  ses_domain        = local.domain
  route53_zone_name = aws_route53_zone.main.name
}

# ── Staff accounts ───────────────────────────────────────────────────────────
module "staff_login" {
  source = "../../modules/staff-login"

  name          = "acheter-staff"
  domain_prefix = "acheter-staff-cyberfk"
}

# ── Alert emails. Here, so that you confirm the address once ─────────────────
resource "aws_sns_topic" "alerts" {
  name = "acheter-alerts"
}

resource "aws_sns_topic_subscription" "alerts" {
  topic_arn = aws_sns_topic.alerts.arn
  protocol  = "email"
  endpoint  = var.alert_email
}

resource "aws_sns_topic" "alerts_standby" {
  provider = aws.standby
  name     = "acheter-alerts"
}

resource "aws_sns_topic_subscription" "alerts_standby" {
  provider = aws.standby

  topic_arn = aws_sns_topic.alerts_standby.arn
  protocol  = "email"
  endpoint  = var.alert_email
}
