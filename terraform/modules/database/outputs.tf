output "address" {
  description = "Host name of the database."
  value       = aws_db_instance.main.address
}

output "admin_secret_arn" {
  description = "Administrator login, or null for a replica."
  value       = one(aws_secretsmanager_secret_version.admin[*].secret_id)
}

output "arn" {
  description = "ARN of the database."
  value       = aws_db_instance.main.arn
}

output "identifier" {
  description = "Name of the instance."
  value       = aws_db_instance.main.identifier
}
