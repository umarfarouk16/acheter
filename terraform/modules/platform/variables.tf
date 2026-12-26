variable "alert_topic_arn" {
  description = "SNS topic that emails the alarms."
  type        = string
}

variable "always_cc_email" {
  description = "Address copied on every order email. Empty means no copies."
  type        = string
  sensitive   = true
}

variable "canary_release" {
  description = "Release the store to 10% of visitors first."
  type        = bool
}

variable "certificate_arn" {
  description = "Certificate for the load balancer, in this region."
  type        = string
}

variable "cidr" {
  description = "Address range of the VPC."
  type        = string
}

variable "edge" {
  description = "Tokens and public address from the edge module."
  type        = object({ origin_token = string, test_token = string, secret_arn = string, store_url = string })
  sensitive   = true
}

variable "environment" {
  description = "dev, prod or prod-dr."
  type        = string

  validation {
    condition     = contains(["dev", "prod", "prod-dr"], var.environment)
    error_message = "environment must be dev, prod or prod-dr."
  }
}

variable "from_email" {
  description = "Sender address of order emails."
  type        = string
}

variable "from_name" {
  description = "Sender name of order emails."
  type        = string
}

variable "highly_available" {
  description = "Run NAT, database and Redis in two zones."
  type        = bool
}

variable "hostnames" {
  description = "Public address of each service."
  type        = map(string)
}

variable "image_digests" {
  description = "Digest of each service's image, such as sha256:..."
  type        = map(string)

  validation {
    condition     = alltrue([for d in values(var.image_digests) : can(regex("^sha256:[0-9a-f]{64}$", d))])
    error_message = "Every image must be named by its sha256 digest, never by a tag."
  }
}

variable "release" {
  description = "Commit that the images were built from."
  type        = string
}

variable "scale" {
  description = "Fewest and most copies of each service."
  type        = map(object({ min = number, max = number }))
}

variable "secrets_replica_region" {
  description = "Region that gets a copy of the secrets, or null."
  type        = string
  default     = null
}

variable "staff_user_pool" {
  description = "Name of the Cognito pool for staff, or null for none."
  type        = string
  default     = null
}

variable "standby" {
  description = "Standby region only: the main region's database, secrets and files."
  type = object({
    source_db_arn = string
    secret_path   = string
    files_bucket  = string
  })
  default = null
}

variable "store_calls_notify" {
  description = "true while the store still calls notify directly instead of using the queue."
  type        = bool
}
