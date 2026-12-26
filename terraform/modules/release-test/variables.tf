variable "edge_secret_arn" {
  description = "Secret that holds TEST_TOKEN."
  type        = string
}

variable "name" {
  description = "Prefix for names, such as acheter-prod."
  type        = string
}

variable "permissions_boundary" {
  description = "ARN of the workload permission boundary."
  type        = string
}

variable "store_url" {
  description = "Public address of the shop, starting with https://."
  type        = string
}
