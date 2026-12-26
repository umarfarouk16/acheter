output "app_subnet_ids" {
  description = "Private subnets for containers. Only known once their internet route exists."
  value       = [for k, s in aws_subnet.app : s.id]
  depends_on  = [aws_route.nat, aws_route_table_association.app]
}

output "data_subnet_ids" {
  description = "Isolated subnets for the database and Redis."
  value       = [for k, s in aws_subnet.data : s.id]
}

output "public_subnet_ids" {
  description = "Public subnets for the load balancer."
  value       = [for k, s in aws_subnet.public : s.id]
  depends_on  = [aws_route.internet, aws_route_table_association.public]
}

output "security_group_ids" {
  description = "Security group of each part."
  value = merge(
    { for s, g in aws_security_group.service : s => g.id },
    {
      load_balancer = aws_security_group.load_balancer.id
      release       = aws_security_group.release.id
      database      = aws_security_group.database.id
      cache         = aws_security_group.cache.id
    },
  )

  # Tasks fail to start if the rules are missing
  depends_on = [
    aws_vpc_security_group_egress_rule.https, aws_vpc_security_group_egress_rule.database, aws_vpc_security_group_ingress_rule.database,
    aws_vpc_security_group_egress_rule.call, aws_vpc_security_group_ingress_rule.call, aws_vpc_security_group_egress_rule.cache,
    aws_vpc_security_group_ingress_rule.cache, aws_vpc_security_group_egress_rule.load_balancer, aws_vpc_security_group_ingress_rule.from_load_balancer,
  ]
}

output "vpc_id" {
  description = "ID of the VPC."
  value       = aws_vpc.main.id
}
