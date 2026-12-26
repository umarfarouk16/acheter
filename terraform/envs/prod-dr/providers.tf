provider "aws" {
  region = "us-west-2"

  default_tags {
    tags = local.tags
  }
}

provider "aws" {
  alias  = "main"
  region = "us-east-1"

  default_tags {
    tags = local.tags
  }
}
