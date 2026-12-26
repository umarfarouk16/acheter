variable "backup_retention_days" {
  description = "Days to keep backups. At least 1 is needed for a replica."
  type        = number
  default     = 1
}

variable "instance_class" {
  description = "Instance size. The Free plan allows db.t3.micro and db.t4g.micro."
  type        = string
  default     = "db.t4g.micro"
}

variable "multi_az" {
  description = "Keep a standby in a second zone."
  type        = bool
}

variable "name" {
  description = "Name of the instance."
  type        = string
}

variable "secret_name" {
  description = "Secrets Manager name for the administrator login. Not used for a replica."
  type        = string
}

variable "security_group_id" {
  description = "Security group of the database."
  type        = string
}

variable "source_db_arn" {
  description = "ARN of the database to copy from another region, or null for a new one."
  type        = string
  default     = null
}

variable "subnet_ids" {
  description = "Isolated subnets."
  type        = list(string)
}
