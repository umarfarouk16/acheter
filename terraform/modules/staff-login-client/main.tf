data "aws_cognito_user_pools" "staff" {
  name = var.user_pool_name
}

locals {
  user_pool_id = one(data.aws_cognito_user_pools.staff.ids)
}

resource "aws_cognito_user_pool_client" "staff" {
  name                                 = var.name
  user_pool_id                         = local.user_pool_id
  generate_secret                      = true
  prevent_user_existence_errors        = "ENABLED"
  explicit_auth_flows                  = ["ALLOW_REFRESH_TOKEN_AUTH"]
  supported_identity_providers         = ["COGNITO"]
  allowed_oauth_flows_user_pool_client = true
  allowed_oauth_flows                  = ["code"]
  allowed_oauth_scopes                 = ["openid", "email", "profile"]
  callback_urls                        = [for h in var.hostnames : "https://${h}/auth/callback"]
  logout_urls                          = [for h in var.hostnames : "https://${h}/"]
  access_token_validity                = 60
  id_token_validity                    = 60
  refresh_token_validity               = 1

  token_validity_units {
    access_token  = "minutes"
    id_token      = "minutes"
    refresh_token = "days"
  }
}

resource "aws_secretsmanager_secret" "client" {
  name                    = var.secret_name
  description             = "Cognito app client for staff logins"
  recovery_window_in_days = 0
}

resource "aws_secretsmanager_secret_version" "client" {
  secret_id = aws_secretsmanager_secret.client.id
  secret_string_wo = jsonencode({
    COGNITO_USER_POOL_ID  = local.user_pool_id
    COGNITO_CLIENT_ID     = aws_cognito_user_pool_client.staff.id
    COGNITO_CLIENT_SECRET = aws_cognito_user_pool_client.staff.client_secret
  })
  secret_string_wo_version = 1
}
