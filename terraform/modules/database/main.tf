locals {
  replica = var.source_db_arn != null
  env     = trimprefix(var.name, "acheter-")
}

resource "aws_db_subnet_group" "main" {
  name       = var.name
  subnet_ids = var.subnet_ids
}

resource "aws_db_parameter_group" "main" {
  name   = var.name
  family = "mysql8.4"

  # Refuse connections that are not encrypted
  parameter {
    name  = "require_secure_transport"
    value = "1"
  }

  parameter {
    name  = "slow_query_log"
    value = "1"
  }

  parameter {
    name  = "long_query_time"
    value = "1"
  }

  parameter {
    name  = "log_output"
    value = "FILE"
  }
}

# RDS would create these itself, but keep them forever
resource "aws_cloudwatch_log_group" "mysql" {
  #checkov:skip=CKV_AWS_338:Demo logs are kept for 14 days
  for_each = toset(["error", "slowquery"])

  name              = "/aws/rds/instance/${var.name}/${each.key}"
  retention_in_days = 14
}

# The replica is encrypted with the standby region's own RDS key
data "aws_kms_key" "rds" {
  count = local.replica ? 1 : 0

  key_id = "alias/aws/rds"
}

ephemeral "random_password" "admin" {
  length  = 40
  special = false
}

resource "aws_db_instance" "main" {
  #checkov:skip=CKV_AWS_293:The nightly destroy must be able to delete it
  #checkov:skip=CKV_AWS_157:Dev runs one copy to save credit. Prod sets multi_az
  #checkov:skip=CKV_AWS_118:Enhanced monitoring costs extra. The free metrics cover the alarms
  #checkov:skip=CKV_AWS_353:RDS does not offer Performance Insights for MySQL on db.t4g.micro
  #checkov:skip=CKV_AWS_161:Services sign in with passwords from Secrets Manager
  #checkov:skip=CKV2_AWS_60:There are no snapshots to copy tags to
  identifier     = var.name
  instance_class = var.instance_class

  engine              = local.replica ? null : "mysql"
  engine_version      = local.replica ? null : "8.4"
  replicate_source_db = var.source_db_arn
  username            = local.replica ? null : "acheter_admin"
  password_wo         = local.replica ? null : ephemeral.random_password.admin.result
  password_wo_version = local.replica ? null : 1

  allocated_storage = local.replica ? null : 20
  storage_type      = "gp3"
  storage_encrypted = true
  kms_key_id        = local.replica ? data.aws_kms_key.rds[0].arn : null

  db_subnet_group_name   = aws_db_subnet_group.main.name
  vpc_security_group_ids = [var.security_group_id]
  parameter_group_name   = aws_db_parameter_group.main.name
  publicly_accessible    = false
  multi_az               = var.multi_az

  backup_retention_period         = var.backup_retention_days
  enabled_cloudwatch_logs_exports = ["error", "slowquery"]
  auto_minor_version_upgrade      = true
  apply_immediately               = true

  # Built for a session and destroyed the same day
  deletion_protection      = false
  skip_final_snapshot      = true
  delete_automated_backups = true

  depends_on = [aws_cloudwatch_log_group.mysql]

  lifecycle {
    # After a failover the promoted replica must not be turned back into a copy
    ignore_changes = [replicate_source_db]
  }
}

# Written after the database exists, so both always hold the same password
resource "aws_secretsmanager_secret" "admin" {
  count = local.replica ? 0 : 1

  name                    = var.secret_name
  description             = "Database administrator, used only by the release task"
  recovery_window_in_days = 0
}

resource "aws_secretsmanager_secret_version" "admin" {
  count = local.replica ? 0 : 1

  secret_id = aws_secretsmanager_secret.admin[0].id
  secret_string_wo = jsonencode({
    username = aws_db_instance.main.username
    password = ephemeral.random_password.admin.result
  })
  secret_string_wo_version = 1
}
