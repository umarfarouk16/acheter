output "bucket" {
  description = "Bucket with uploads and static files. Null in the standby region."
  value = local.is_standby ? null : {
    name                 = module.storage[0].name
    arn                  = module.storage[0].arn
    regional_domain_name = module.storage[0].regional_domain_name
  }
}

output "database_arn" {
  description = "ARN of the database."
  value       = module.database.arn
}

output "load_balancer" {
  description = "AWS address and Route 53 zone of the load balancer."
  value       = { dns_name = module.load_balancer.dns_name, zone_id = module.load_balancer.zone_id }
}

output "release" {
  description = "Commit that is deployed."
  value       = var.release
  depends_on  = [module.store]
}
