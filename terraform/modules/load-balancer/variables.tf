variable "certificate_arn" {
  description = "Certificate for the HTTPS listener, in this region."
  type        = string
}

variable "name" {
  description = "Name of the load balancer."
  type        = string
}

variable "origin_token" {
  description = "Secret header value that only our CloudFront distribution sends."
  type        = string
  sensitive   = true
}

variable "security_group_id" {
  description = "Security group of the load balancer."
  type        = string
}

variable "services" {
  description = "Port and public address of each service. Must include store."
  type        = map(object({ port = number, hostname = string }))
}

variable "subnet_ids" {
  description = "Public subnets in two zones."
  type        = list(string)
}

variable "test_token" {
  description = "Secret header value that release tests send."
  type        = string
  sensitive   = true
}

variable "vpc_id" {
  description = "ID of the VPC."
  type        = string
}
