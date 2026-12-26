variable "route53_zone_name" {
  description = "Route 53 hosted zone that holds the verification records."
  type        = string
}

variable "ses_domain" {
  description = "Domain to verify in SES (e.g. cyberfk.live)."
  type        = string
}
