output "name" {
  description = "Name of the ECS service."
  value       = aws_ecs_service.main.name
}

output "service_arn" {
  description = "ARN of the ECS service."
  value       = aws_ecs_service.main.arn
}
