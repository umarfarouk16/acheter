variable "hostnames" {
  description = "Addresses of the store and the dashboards."
  type        = list(string)
}

variable "name" {
  description = "Prefix for names, such as acheter-dev."
  type        = string
}

variable "secret_name" {
  description = "Secrets Manager name for the client ID and secret."
  type        = string
}

variable "user_pool_name" {
  description = "Name of the staff user pool, created in envs/shared."
  type        = string
}
