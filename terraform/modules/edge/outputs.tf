output "origin_token" {
  description = "Header value the load balancer checks."
  value       = random_password.token["ORIGIN_TOKEN"].result
  sensitive   = true
}

output "secret_arn" {
  description = "Secret with ORIGIN_TOKEN and TEST_TOKEN."
  value       = aws_secretsmanager_secret_version.tokens.secret_id
}

# Only known once the address answers, so release tests wait for it
output "store_url" {
  description = "Public address of the shop."
  value       = "https://${aws_route53_record.public[var.store_hostname].fqdn}"
  depends_on  = [aws_route53_record.origin, aws_s3_bucket_policy.files]
}

output "test_token" {
  description = "Header value that release tests send."
  value       = random_password.token["TEST_TOKEN"].result
  sensitive   = true
}
