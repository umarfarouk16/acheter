output "ses_domain" {
  description = "Verified SES domain."
  value       = aws_ses_domain_identity_verification.this.domain
}
