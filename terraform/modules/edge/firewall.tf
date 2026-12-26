# Rules run in order. Two of them only add a label, and the staff-only rule
# blocks everything that has neither label.

locals {
  staff_label    = "acheter:staff"
  customer_label = "acheter:customer-page"

  # What customers may open. Everything else needs a staff address.
  public_paths = {
    "/store"             = "STARTS_WITH"
    "/static/"           = "STARTS_WITH"
    "/uploads/products/" = "STARTS_WITH"
    "/shop"              = "EXACTLY"
    "/cart"              = "EXACTLY"
    "/checkout"          = "EXACTLY"
    "/favicon.ico"       = "EXACTLY"
  }
}

resource "aws_wafv2_ip_set" "staff" {
  name               = "${var.name}-staff"
  description        = "Addresses that may open dashboards and admin pages"
  scope              = "CLOUDFRONT"
  ip_address_version = "IPV4"
  addresses          = var.staff_cidrs
}

resource "aws_wafv2_web_acl" "main" {
  #checkov:skip=CKV_AWS_192:The app is Python, so the Log4j rules would add cost for nothing
  name        = var.name
  description = "Firewall for CloudFront"
  scope       = "CLOUDFRONT"

  default_action {
    allow {}
  }

  rule {
    name     = "label-staff"
    priority = 0

    action {
      count {}
    }

    rule_label {
      name = local.staff_label
    }

    statement {
      or_statement {
        statement {
          ip_set_reference_statement {
            arn = aws_wafv2_ip_set.staff.arn
          }
        }

        statement {
          byte_match_statement {
            search_string         = random_password.token["TEST_TOKEN"].result
            positional_constraint = "EXACTLY"

            field_to_match {
              single_header {
                name = "x-acheter-test"
              }
            }

            text_transformation {
              priority = 0
              type     = "NONE"
            }
          }
        }
      }
    }

    visibility_config {
      cloudwatch_metrics_enabled = true
      metric_name                = "label-staff"
      sampled_requests_enabled   = true
    }
  }

  # Slows down floods and password guessing: 1,000 requests in 5 minutes
  rule {
    name     = "limit-per-address"
    priority = 1

    action {
      block {}
    }

    statement {
      rate_based_statement {
        limit              = 1000
        aggregate_key_type = "IP"

        scope_down_statement {
          not_statement {
            statement {
              label_match_statement {
                scope = "LABEL"
                key   = local.staff_label
              }
            }
          }
        }
      }
    }

    visibility_config {
      cloudwatch_metrics_enabled = true
      metric_name                = "limit-per-address"
      sampled_requests_enabled   = true
    }
  }

  # "/" is the admin dashboard, so customers go to the shop instead
  dynamic "rule" {
    for_each = var.public ? [1] : []

    content {
      name     = "home-to-shop"
      priority = 2

      action {
        block {
          custom_response {
            response_code = 302

            response_header {
              name  = "Location"
              value = "https://${var.store_hostname}/store"
            }
          }
        }
      }

      statement {
        and_statement {
          statement {
            not_statement {
              statement {
                label_match_statement {
                  scope = "LABEL"
                  key   = local.staff_label
                }
              }
            }
          }

          statement {
            byte_match_statement {
              search_string         = "/"
              positional_constraint = "EXACTLY"

              field_to_match {
                uri_path {}
              }

              text_transformation {
                priority = 0
                type     = "NONE"
              }
            }
          }

          statement {
            byte_match_statement {
              search_string         = var.store_hostname
              positional_constraint = "EXACTLY"

              field_to_match {
                single_header {
                  name = "host"
                }
              }

              text_transformation {
                priority = 0
                type     = "LOWERCASE"
              }
            }
          }
        }
      }

      visibility_config {
        cloudwatch_metrics_enabled = true
        metric_name                = "home-to-shop"
        sampled_requests_enabled   = true
      }
    }
  }

  # Customer pages on the shop's address. dev has none, so nothing there is public.
  dynamic "rule" {
    for_each = var.public ? [1] : []

    content {
      name     = "label-customer-pages"
      priority = 3

      action {
        count {}
      }

      rule_label {
        name = local.customer_label
      }

      statement {
        and_statement {
          statement {
            byte_match_statement {
              search_string         = var.store_hostname
              positional_constraint = "EXACTLY"

              field_to_match {
                single_header {
                  name = "host"
                }
              }

              text_transformation {
                priority = 0
                type     = "LOWERCASE"
              }
            }
          }

          statement {
            or_statement {
              dynamic "statement" {
                for_each = local.public_paths

                content {
                  byte_match_statement {
                    search_string         = statement.key
                    positional_constraint = statement.value

                    field_to_match {
                      uri_path {}
                    }

                    text_transformation {
                      priority = 0
                      type     = "URL_DECODE"
                    }

                    text_transformation {
                      priority = 1
                      type     = "NORMALIZE_PATH"
                    }
                  }
                }
              }
            }
          }
        }
      }

      visibility_config {
        cloudwatch_metrics_enabled = true
        metric_name                = "label-customer-pages"
        sampled_requests_enabled   = true
      }
    }
  }

  rule {
    name     = "staff-only"
    priority = 4

    action {
      block {}
    }

    statement {
      and_statement {
        statement {
          not_statement {
            statement {
              label_match_statement {
                scope = "LABEL"
                key   = local.staff_label
              }
            }
          }
        }

        statement {
          not_statement {
            statement {
              label_match_statement {
                scope = "LABEL"
                key   = local.customer_label
              }
            }
          }
        }
      }
    }

    visibility_config {
      cloudwatch_metrics_enabled = true
      metric_name                = "staff-only"
      sampled_requests_enabled   = true
    }
  }

  rule {
    name     = "common-attacks"
    priority = 5

    override_action {
      dynamic "none" {
        for_each = var.block_common_attacks ? [1] : []
        content {}
      }

      dynamic "count" {
        for_each = var.block_common_attacks ? [] : [1]
        content {}
      }
    }

    statement {
      managed_rule_group_statement {
        vendor_name = "AWS"
        name        = "AWSManagedRulesCommonRuleSet"
      }
    }

    visibility_config {
      cloudwatch_metrics_enabled = true
      metric_name                = "common-attacks"
      sampled_requests_enabled   = true
    }
  }

  visibility_config {
    cloudwatch_metrics_enabled = true
    metric_name                = var.name
    sampled_requests_enabled   = true
  }
}

# The name must start with aws-waf-logs-
resource "aws_cloudwatch_log_group" "firewall" {
  name              = "aws-waf-logs-${var.name}"
  retention_in_days = 14
}

resource "aws_wafv2_web_acl_logging_configuration" "main" {
  resource_arn            = aws_wafv2_web_acl.main.arn
  log_destination_configs = [aws_cloudwatch_log_group.firewall.arn]

  # Keep sessions, passwords and the test token out of the log
  dynamic "redacted_fields" {
    for_each = ["authorization", "cookie", "x-acheter-test"]

    content {
      single_header {
        name = redacted_fields.value
      }
    }
  }
}
