# CloudFront and DNS. This module must run in us-east-1.

data "aws_route53_zone" "main" {
  name = var.zone_name
}

data "aws_cloudfront_cache_policy" "static" {
  name = "Managed-CachingOptimized"
}

data "aws_cloudfront_cache_policy" "none" {
  name = "Managed-CachingDisabled"
}

data "aws_cloudfront_origin_request_policy" "everything" {
  name = "Managed-AllViewer"
}

data "aws_cloudfront_response_headers_policy" "security" {
  name = "Managed-SecurityHeadersPolicy"
}

# ORIGIN_TOKEN proves that a request came through our CloudFront.
# TEST_TOKEN lets release tests past the staff-only rules.
# CloudFront and the firewall need the plain values, so both are in the state.
resource "random_password" "token" {
  for_each = toset(["ORIGIN_TOKEN", "TEST_TOKEN"])

  length  = 48
  special = false
}

resource "aws_secretsmanager_secret" "tokens" {
  name                           = var.secret_name
  description                    = "Header values for CloudFront and release tests"
  recovery_window_in_days        = 0
  force_overwrite_replica_secret = true

  dynamic "replica" {
    for_each = var.replica_region == null ? [] : [var.replica_region]

    content {
      region = replica.value
    }
  }
}

resource "aws_secretsmanager_secret_version" "tokens" {
  secret_id                = aws_secretsmanager_secret.tokens.id
  secret_string_wo         = jsonencode({ for k, p in random_password.token : k => p.result })
  secret_string_wo_version = 1
}

# ── CloudFront ───────────────────────────────────────────────────────────────
resource "aws_cloudfront_origin_access_control" "files" {
  name                              = var.name
  origin_access_control_origin_type = "s3"
  signing_behavior                  = "always"
  signing_protocol                  = "sigv4"
}

resource "aws_cloudfront_distribution" "main" {
  #checkov:skip=CKV_AWS_86:The firewall already logs every request
  #checkov:skip=CKV_AWS_305:The shop answers / itself
  #checkov:skip=CKV_AWS_310:Failover uses Route 53, because CloudFront never retries a checkout (POST)
  #checkov:skip=CKV_AWS_374:Customers can be in any country
  #checkov:skip=CKV2_AWS_47:The app is Python, so the Log4j rules would add cost for nothing
  comment         = var.name
  enabled         = true
  is_ipv6_enabled = false # staff rules match IPv4 addresses
  http_version    = "http2and3"
  price_class     = "PriceClass_100"
  aliases         = concat([var.store_hostname], var.dashboard_hostnames)
  web_acl_id      = aws_wafv2_web_acl.main.arn

  origin {
    origin_id   = "load-balancer"
    domain_name = var.origin_hostname

    custom_header {
      name  = "X-Origin-Token"
      value = random_password.token["ORIGIN_TOKEN"].result
    }

    custom_origin_config {
      http_port              = 80
      https_port             = 443
      origin_protocol_policy = "https-only"
      origin_ssl_protocols   = ["TLSv1.2"]
    }
  }

  origin {
    origin_id                = "files"
    domain_name              = var.bucket.regional_domain_name
    origin_access_control_id = aws_cloudfront_origin_access_control.files.id
  }

  # Pages, cart, checkout and admin are never cached. Caching them could show
  # one customer's page to another.
  default_cache_behavior {
    target_origin_id           = "load-balancer"
    viewer_protocol_policy     = "redirect-to-https"
    allowed_methods            = ["GET", "HEAD", "OPTIONS", "PUT", "POST", "PATCH", "DELETE"]
    cached_methods             = ["GET", "HEAD"]
    compress                   = true
    cache_policy_id            = data.aws_cloudfront_cache_policy.none.id
    origin_request_policy_id   = data.aws_cloudfront_origin_request_policy.everything.id
    response_headers_policy_id = data.aws_cloudfront_response_headers_policy.security.id
  }

  dynamic "ordered_cache_behavior" {
    for_each = ["/static/*", "/uploads/*"]

    content {
      path_pattern               = ordered_cache_behavior.value
      target_origin_id           = "files"
      viewer_protocol_policy     = "redirect-to-https"
      allowed_methods            = ["GET", "HEAD"]
      cached_methods             = ["GET", "HEAD"]
      compress                   = true
      cache_policy_id            = data.aws_cloudfront_cache_policy.static.id
      response_headers_policy_id = data.aws_cloudfront_response_headers_policy.security.id
    }
  }

  viewer_certificate {
    acm_certificate_arn      = var.certificate_arn
    minimum_protocol_version = "TLSv1.2_2021"
    ssl_support_method       = "sni-only"
  }

  restrictions {
    geo_restriction {
      restriction_type = "none"
    }
  }
}

resource "aws_s3_bucket_policy" "files" {
  bucket = var.bucket.name

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid       = "OnlyOurCloudFront"
        Effect    = "Allow"
        Principal = { Service = "cloudfront.amazonaws.com" }
        Action    = "s3:GetObject"
        Resource  = "${var.bucket.arn}/*"
        Condition = { StringEquals = { "AWS:SourceArn" = aws_cloudfront_distribution.main.arn } }
      },
      {
        Sid       = "HttpsOnly"
        Effect    = "Deny"
        Principal = "*"
        Action    = "s3:*"
        Resource  = [var.bucket.arn, "${var.bucket.arn}/*"]
        Condition = { Bool = { "aws:SecureTransport" = "false" } }
      },
    ]
  })
}

# ── DNS ──────────────────────────────────────────────────────────────────────
resource "aws_route53_record" "public" {
  for_each = toset(concat([var.store_hostname], var.dashboard_hostnames))

  zone_id = data.aws_route53_zone.main.zone_id
  name    = each.key
  type    = "A"

  alias {
    name                   = aws_cloudfront_distribution.main.domain_name
    zone_id                = aws_cloudfront_distribution.main.hosted_zone_id
    evaluate_target_health = false
  }
}

# The standby region adds a SECONDARY record with the same name
resource "aws_route53_record" "origin" {
  zone_id         = data.aws_route53_zone.main.zone_id
  name            = var.origin_hostname
  type            = "A"
  set_identifier  = "main"
  health_check_id = var.health_check_id

  failover_routing_policy {
    type = "PRIMARY"
  }

  alias {
    name                   = var.load_balancer.dns_name
    zone_id                = var.load_balancer.zone_id
    evaluate_target_health = var.health_check_id == null # a primary record needs one of the two
  }
}
