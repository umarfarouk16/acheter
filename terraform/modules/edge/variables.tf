variable "block_common_attacks" {
  description = "false only counts matches of AWS's common rule set, to check it against real checkouts first."
  type        = bool
}

variable "bucket" {
  description = "Bucket with uploads, CSS and JS."
  type        = object({ name = string, arn = string, regional_domain_name = string })
}

variable "certificate_arn" {
  description = "Certificate in us-east-1, which CloudFront requires."
  type        = string
}

variable "dashboard_hostnames" {
  description = "Addresses of the staff dashboards."
  type        = list(string)
}

variable "health_check_id" {
  description = "Health check that moves customers to the standby region, or null."
  type        = string
  default     = null
}

variable "load_balancer" {
  description = "AWS address and Route 53 zone of the load balancer."
  type        = object({ dns_name = string, zone_id = string })
}

variable "name" {
  description = "Prefix for names, such as acheter-dev."
  type        = string
}

variable "origin_hostname" {
  description = "Address CloudFront uses to find the load balancer."
  type        = string
}

variable "public" {
  description = "true opens the shop to everyone. false opens it to staff addresses only."
  type        = bool
}

variable "replica_region" {
  description = "Region that gets a copy of the tokens, or null."
  type        = string
  default     = null
}

variable "secret_name" {
  description = "Secrets Manager name for the two tokens."
  type        = string
}

variable "staff_cidrs" {
  description = "Addresses that may open the dashboards and admin pages, such as 203.0.113.7/32."
  type        = list(string)
  sensitive   = true

  validation {
    condition     = length(var.staff_cidrs) > 0 && alltrue([for c in var.staff_cidrs : can(cidrnetmask(c)) && tonumber(split("/", c)[1]) >= 16])
    error_message = "Give at least one IPv4 range of /16 or smaller, such as 203.0.113.7/32."
  }
}

variable "store_hostname" {
  description = "Address of the shop."
  type        = string
}

variable "zone_name" {
  description = "Route 53 hosted zone."
  type        = string
}
