provider "aws" {
  region = "us-east-1"

  default_tags {
    tags = local.tags
  }
}

provider "aws" {
  alias  = "standby"
  region = "us-west-2"

  default_tags {
    tags = local.tags
  }
}
