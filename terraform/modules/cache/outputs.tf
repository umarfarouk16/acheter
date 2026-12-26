output "secret_arn" {
  description = "Secret with REDIS_PASSWORD."
  value       = aws_secretsmanager_secret_version.main.secret_id
}

output "url" {
  description = "Address of the cache, without the password."
  value       = "rediss://${aws_elasticache_replication_group.main.primary_endpoint_address}:6379/0"
}
