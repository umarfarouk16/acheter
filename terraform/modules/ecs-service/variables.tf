variable "canary" {
  description = "Canary release settings, or null for a rolling update."
  type = object({
    alarm_names           = list(string)
    next_target_group_arn = string
    production_rule_arn   = string
    test_rule_arn         = string
    test_function_arn     = string
    test_hook_role_arn    = string
  })
  default = null
}

variable "cluster_arn" {
  description = "ARN of the ECS cluster."
  type        = string
}

variable "cluster_name" {
  description = "Name of the ECS cluster."
  type        = string
}

variable "environment" {
  description = "Plain settings for the container."
  type        = map(string)
}

variable "image" {
  description = "Image with its digest."
  type        = string
}

variable "max_tasks" {
  description = "Most copies that auto scaling may run. 1 turns scaling off."
  type        = number
}

variable "min_tasks" {
  description = "Fewest copies to run. 0 keeps the service ready but stopped."
  type        = number
}

variable "name" {
  description = "Prefix for names, such as acheter-dev."
  type        = string
}

variable "namespace_arn" {
  description = "ARN of the Service Connect namespace."
  type        = string
}

variable "permissions_boundary" {
  description = "ARN of the workload permission boundary."
  type        = string
}

variable "port" {
  description = "Port the service listens on."
  type        = number
}

variable "queue_name" {
  description = "Scale on the messages waiting in this queue. Empty scales on CPU."
  type        = string
  default     = ""
}

variable "scale_on_queue" {
  description = "Use queue_name instead of CPU."
  type        = bool
  default     = false
}

variable "secrets" {
  description = "Environment variable name => secret ARN and the key inside it."
  type        = map(object({ arn = string, key = string }))
}

variable "security_group_id" {
  description = "Security group of the tasks."
  type        = string
}

variable "service" {
  description = "Short name, such as store."
  type        = string
}

variable "subnet_ids" {
  description = "Private subnets."
  type        = list(string)
}

variable "target_group_arn" {
  description = "Load balancer target group."
  type        = string
}

variable "task_statements" {
  description = "What the running code may do on AWS, as IAM statements."
  type        = list(object({ Effect = string, Action = list(string), Resource = list(string) }))
  default     = []
}
