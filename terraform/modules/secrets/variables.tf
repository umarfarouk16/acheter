variable "existing" {
  description = "Standby region: use the copies made by the main region instead of creating secrets."
  type        = bool
  default     = false
}

variable "generation" {
  description = "Raise by one to replace every generated password. Then run a release, so that the database and services pick them up."
  type        = number
  default     = 1
}

variable "path" {
  description = "Start of every secret name, such as acheter/dev."
  type        = string
}

variable "replica_region" {
  description = "Region that gets a copy of every secret, or null."
  type        = string
  default     = null
}

variable "services" {
  description = "Services that need a database login."
  type        = set(string)
}
