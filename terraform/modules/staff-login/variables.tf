variable "domain_prefix" {
  description = "Prefix of the Cognito sign-in address. Must be unique in the region."
  type        = string
}

variable "name" {
  description = "Name of the user pool."
  type        = string
}
