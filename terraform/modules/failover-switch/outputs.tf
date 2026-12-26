output "health_check_id" {
  description = "Health check for the main region's DNS record."
  value       = aws_route53_health_check.switch.id
}
