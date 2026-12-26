output "secret_arn" {
  description = "Secret with the SMTP settings."
  value       = aws_secretsmanager_secret_version.smtp.secret_id
}
