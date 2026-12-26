output "arns" {
  description = "ARN of each secret. Only known once the secret has a value."
  value = merge(
    { for name, version in aws_secretsmanager_secret_version.main : name => version.secret_id },
    { for name, secret in data.aws_secretsmanager_secret.copy : name => secret.arn },
  )
}
