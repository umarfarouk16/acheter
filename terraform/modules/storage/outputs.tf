output "arn" {
  description = "ARN of the bucket."
  value       = aws_s3_bucket.files.arn
}

output "name" {
  description = "Name of the bucket."
  value       = aws_s3_bucket.files.id
}

output "regional_domain_name" {
  description = "Address CloudFront uses."
  value       = aws_s3_bucket.files.bucket_regional_domain_name
}
