output "secret_arn" {
  description = "Secret with COGNITO_USER_POOL_ID, COGNITO_CLIENT_ID and COGNITO_CLIENT_SECRET."
  value       = aws_secretsmanager_secret_version.client.secret_id
}
