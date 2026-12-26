variable "always_cc_email" {
  description = "Address copied on every order email. Empty means no copies."
  type        = string
  default     = ""
  sensitive   = true
}

variable "block_common_attacks" {
  description = "Turn on after a session in which the count-only rule matched no real checkout or upload."
  type        = bool
  default     = false
}

variable "image_digests" {
  description = "Digest of each image. scripts/resolve-images.sh writes this."
  type        = map(string)
}

variable "recovery" {
  description = "Prepare for the standby region: copy the secrets there and add the failover switch."
  type        = bool
  default     = false
}

variable "release" {
  description = "Commit that the images were built from."
  type        = string

  validation {
    condition     = can(regex("^[0-9a-f]{40}$", var.release))
    error_message = "release must be a full 40-character commit SHA."
  }
}

variable "staff_cidrs" {
  description = "Addresses that may open the dashboards and admin pages. Kept in a GitHub secret, because the repository is public."
  type        = list(string)
  sensitive   = true
}
