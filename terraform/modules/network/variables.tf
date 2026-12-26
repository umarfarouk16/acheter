variable "cidr" {
  description = "Address range of the VPC. Must be a /16."
  type        = string
}

variable "name" {
  description = "Prefix for names, such as acheter-dev."
  type        = string
}

variable "nat_gateway_count" {
  description = "1 saves money, 2 keeps working when a zone fails."
  type        = number

  validation {
    condition     = contains([1, 2], var.nat_gateway_count)
    error_message = "Use 1 or 2 NAT gateways."
  }
}

variable "permissions_boundary" {
  description = "ARN of the workload permission boundary."
  type        = string
}

variable "service_ports" {
  description = "Port of each service."
  type        = map(number)
}

variable "store_calls_notify" {
  description = "Let the store call notify directly, until order emails go through SQS."
  type        = bool
}
