output "nameservers" {
  description = "Nameservers that Namecheap must point to."
  value       = aws_route53_zone.main.name_servers
}

output "staff_user_pool_id" {
  description = "Cognito pool for staff accounts."
  value       = module.staff_login.user_pool_id
}
