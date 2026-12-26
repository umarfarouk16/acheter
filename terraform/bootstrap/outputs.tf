output "role_arns" {
  description = "Roles for the GitHub variables that scripts/github-setup.sh creates."
  value       = { for name, role in aws_iam_role.github : name => role.arn }
}

output "state_bucket" {
  description = "Bucket for the TF_STATE_BUCKET GitHub variable."
  value       = aws_s3_bucket.state.id
}
