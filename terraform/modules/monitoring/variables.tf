variable "alert_topic_arn" {
  description = "SNS topic that emails the alarms."
  type        = string
}

variable "cache_id" {
  description = "ElastiCache replication group."
  type        = string
}

variable "database_id" {
  description = "RDS instance."
  type        = string
}

variable "dead_letter_queue" {
  description = "Queue of emails that failed five times."
  type        = string
}

variable "email_queue" {
  description = "Queue of order emails."
  type        = string
}

variable "is_replica" {
  description = "Watch how far this database is behind its source."
  type        = bool
}

variable "load_balancer" {
  description = "Load balancer name used in metrics."
  type        = string
}

variable "min_tasks" {
  description = "Fewest healthy copies each service should have. Empty turns these alarms off."
  type        = map(number)
}

variable "name" {
  description = "Prefix for names, such as acheter-prod."
  type        = string
}

variable "target_groups" {
  description = "Target group name in metrics, for each service and store-2."
  type        = map(string)
}
