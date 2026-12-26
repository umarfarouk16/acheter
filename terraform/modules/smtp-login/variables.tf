variable "always_cc_email" {
  description = "Address copied on every order email. Empty means no copies."
  type        = string
  default     = ""
  sensitive   = true
}

variable "from_email" {
  description = "Sender address. Its domain must be verified in SES in this region."
  type        = string
}

variable "from_name" {
  description = "Sender name that customers see."
  type        = string
}

variable "name" {
  description = "Prefix for names, such as acheter-dev."
  type        = string
}

variable "permissions_boundary" {
  description = "ARN of the workload permission boundary."
  type        = string
}

variable "secret_name" {
  description = "Secrets Manager name for the SMTP settings."
  type        = string
}
