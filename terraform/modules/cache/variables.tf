variable "copies" {
  description = "1 for dev, 2 for a replica in another zone with automatic failover."
  type        = number
}

variable "name" {
  description = "Name of the cache."
  type        = string
}

variable "secret_name" {
  description = "Secrets Manager name for the password."
  type        = string
}

variable "security_group_id" {
  description = "Security group of the cache."
  type        = string
}

variable "subnet_ids" {
  description = "Isolated subnets."
  type        = list(string)
}
