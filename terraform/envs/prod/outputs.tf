output "release" {
  description = "Commit that is deployed."
  value       = module.platform.release
}

output "store_url" {
  description = "Public address of the shop."
  value       = module.edge.store_url
}
