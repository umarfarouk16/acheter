output "arn_suffix" {
  description = "Load balancer name used in metrics."
  value       = aws_lb.main.arn_suffix
}

output "dns_name" {
  description = "AWS address of the load balancer."
  value       = aws_lb.main.dns_name
}

output "rollback_alarm_names" {
  description = "Alarms that roll a store release back."
  value       = [for a in aws_cloudwatch_metric_alarm.rollback : a.alarm_name]
}

output "store_rule_arns" {
  description = "Rules that ECS changes during a canary release."
  value = {
    production = aws_lb_listener_rule.store.arn
    test       = aws_lb_listener_rule.store_test.arn
  }
}

# ECS refuses a target group that no rule uses yet, hence depends_on
output "target_group_arns" {
  description = "Target group of each service, and store-2 for canary releases."
  value       = { for name, g in aws_lb_target_group.main : name => g.arn }
  depends_on  = [aws_lb_listener_rule.store, aws_lb_listener_rule.dashboard]
}

output "target_group_suffixes" {
  description = "Target group names used in metrics."
  value       = { for name, g in aws_lb_target_group.main : name => g.arn_suffix }
}

output "zone_id" {
  description = "Route 53 zone ID of the load balancer."
  value       = aws_lb.main.zone_id
}
