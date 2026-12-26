resource "aws_service_discovery_http_namespace" "main" {
  name        = var.name
  description = "Names that the microservices use to reach each other"
}

resource "aws_ecs_cluster" "main" {
  #checkov:skip=CKV_AWS_65:Container Insights bills per metric. The dashboard uses the free ECS and load balancer metrics
  name = var.name

  service_connect_defaults {
    namespace = aws_service_discovery_http_namespace.main.arn
  }
}

resource "aws_ecs_cluster_capacity_providers" "main" {
  cluster_name       = aws_ecs_cluster.main.name
  capacity_providers = ["FARGATE"]
}
