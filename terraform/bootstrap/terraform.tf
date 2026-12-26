terraform {
  required_version = ">= 1.14"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.75"
    }
  }

  # The first run keeps its state on your computer, because the bucket does not
  # exist yet. docs/deploy.md shows how to move it into the bucket afterwards.
}

provider "aws" {
  region = "us-east-1"

  default_tags {
    tags = {
      Project     = "acheter"
      Environment = "bootstrap"
      ManagedBy   = "terraform"
    }
  }
}
