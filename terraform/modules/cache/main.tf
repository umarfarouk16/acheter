resource "aws_elasticache_subnet_group" "main" {
  name       = var.name
  subnet_ids = var.subnet_ids
}

ephemeral "random_password" "main" {
  length  = 40
  special = false
}

resource "aws_elasticache_replication_group" "main" {
  #checkov:skip=CKV_AWS_31:Encryption and a password are on. Checkov does not know auth_token_wo yet
  #checkov:skip=CKV2_AWS_50:Dev runs one copy to save credit. Prod runs two with automatic failover
  replication_group_id = var.name
  description          = "Rate limits and product cache"
  engine               = "valkey"
  engine_version       = "8.2"
  node_type            = "cache.t4g.micro"
  num_cache_clusters   = var.copies
  parameter_group_name = "default.valkey8" # by name, because the deploy role may use only the default groups

  automatic_failover_enabled = var.copies > 1
  multi_az_enabled           = var.copies > 1

  subnet_group_name  = aws_elasticache_subnet_group.main.name
  security_group_ids = [var.security_group_id]

  at_rest_encryption_enabled = true
  transit_encryption_enabled = true
  auth_token_wo              = ephemeral.random_password.main.result
  auth_token_wo_version      = 1

  snapshot_retention_limit = 0 # nothing in here has to survive
  apply_immediately        = true
}

# Written after the cache exists, so both always hold the same password
resource "aws_secretsmanager_secret" "main" {
  name                    = var.secret_name
  description             = "Redis password for the store"
  recovery_window_in_days = 0
}

resource "aws_secretsmanager_secret_version" "main" {
  secret_id                = aws_secretsmanager_secret.main.id
  secret_string_wo         = jsonencode({ REDIS_PASSWORD = ephemeral.random_password.main.result })
  secret_string_wo_version = 1

  depends_on = [aws_elasticache_replication_group.main]
}
