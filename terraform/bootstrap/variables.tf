variable "alert_email" {
  description = "Address that receives the budget alerts."
  type        = string
  sensitive   = true
}

variable "budget_alerts_usd" {
  description = "Spending levels, before credits, that send an alert."
  type        = list(number)
  default     = [5, 10, 15]
}

variable "github_owner" {
  description = "GitHub account that owns the repository."
  type        = string
}

variable "github_owner_id" {
  description = "Numeric ID of that account: gh api repos/OWNER/REPO --jq .owner.id"
  type        = number
}

variable "github_repository" {
  description = "Repository name, without the owner."
  type        = string
}

variable "github_repository_id" {
  description = "Numeric ID of the repository: gh api repos/OWNER/REPO --jq .id"
  type        = number
}
