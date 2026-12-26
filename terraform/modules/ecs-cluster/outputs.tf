output "arn" {
  description = "ARN of the cluster."
  value       = aws_ecs_cluster.main.arn
  depends_on  = [aws_ecs_cluster_capacity_providers.main]
}

output "name" {
  description = "Name of the cluster."
  value       = aws_ecs_cluster.main.name
}

output "namespace_arn" {
  description = "ARN of the Service Connect namespace."
  value       = aws_service_discovery_http_namespace.main.arn
}
