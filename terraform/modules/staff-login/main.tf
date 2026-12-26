# One account per staff member, with an authenticator app. Admins create the
# accounts; nobody can sign up.
resource "aws_cognito_user_pool" "staff" {
  name                     = var.name
  user_pool_tier           = "ESSENTIALS"
  deletion_protection      = "ACTIVE"
  mfa_configuration        = "ON"
  username_attributes      = ["email"]
  auto_verified_attributes = ["email"]

  software_token_mfa_configuration {
    enabled = true
  }

  admin_create_user_config {
    allow_admin_create_user_only = true
  }

  password_policy {
    minimum_length                   = 12
    require_lowercase                = true
    require_numbers                  = true
    require_symbols                  = true
    require_uppercase                = true
    temporary_password_validity_days = 3
  }

  account_recovery_setting {
    recovery_mechanism {
      name     = "verified_email"
      priority = 1
    }
  }
}

resource "aws_cognito_user_group" "role" {
  for_each = {
    admin     = "Everything, including products and staff access"
    warehouse = "Change stock and shipping status"
    support   = "View orders, customers and emails"
    viewer    = "View dashboards, without customer details"
  }

  name         = each.key
  description  = each.value
  user_pool_id = aws_cognito_user_pool.staff.id
}

resource "aws_cognito_user_pool_domain" "staff" {
  domain       = var.domain_prefix
  user_pool_id = aws_cognito_user_pool.staff.id
}
