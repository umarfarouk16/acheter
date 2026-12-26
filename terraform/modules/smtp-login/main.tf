data "aws_region" "current" {}

resource "aws_iam_user" "smtp" {
  #checkov:skip=CKV_AWS_273:SES accepts SMTP logins from IAM users only
  name                 = "${var.name}-smtp"
  permissions_boundary = var.permissions_boundary
  force_destroy        = true
}

resource "aws_iam_user_policy" "send" {
  #checkov:skip=CKV_AWS_40:One machine user with one permission, so a group adds nothing
  name = "send-order-emails"
  user = aws_iam_user.smtp.name

  # In SES test mode AWS also checks the recipient's identity, so the limit is
  # on the sender address and not on one identity.
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = "ses:SendRawEmail"
      Resource  = "*"
      Condition = { StringEquals = { "ses:FromAddress" = var.from_email } }
    }]
  })
}

# SMTP needs a long-lived key. It ends up in the state file, which is why access
# to the state bucket is restricted.
resource "aws_iam_access_key" "smtp" {
  user = aws_iam_user.smtp.name
}

resource "aws_secretsmanager_secret" "smtp" {
  name                    = var.secret_name
  description             = "SMTP settings for acheter-notify"
  recovery_window_in_days = 0
}

resource "aws_secretsmanager_secret_version" "smtp" {
  secret_id = aws_secretsmanager_secret.smtp.id
  secret_string_wo = jsonencode({
    SMTP_HOST       = "email-smtp.${data.aws_region.current.region}.amazonaws.com"
    SMTP_PORT       = "587"
    SMTP_USER       = aws_iam_access_key.smtp.id
    SMTP_PASSWORD   = aws_iam_access_key.smtp.ses_smtp_password_v4
    FROM_EMAIL      = var.from_email
    FROM_NAME       = var.from_name
    ALWAYS_CC_EMAIL = coalesce(var.always_cc_email, " ") # ECS needs a value; the app trims it
  })
  secret_string_wo_version = 1
}
