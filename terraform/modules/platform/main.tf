# One complete copy of the shop in one region. dev, prod and the standby region
# all use this module with different settings.

data "aws_caller_identity" "current" {}
data "aws_region" "current" {}

locals {
  account_id  = data.aws_caller_identity.current.account_id
  region      = data.aws_region.current.region
  name        = "acheter-${var.environment}"
  secret_path = "acheter/${var.environment}"
  is_standby  = var.standby != null
  boundary    = "arn:aws:iam::${local.account_id}:policy/acheter-workload-boundary"

  ports = {
    store     = 5111
    notify    = 5001
    warehouse = 5002
    orders    = 5003
    payments  = 5004
  }

  images = {
    for s in keys(local.ports) :
    s => "${local.account_id}.dkr.ecr.${local.region}.amazonaws.com/acheter-${s}@${var.image_digests[s]}"
  }

  files_bucket = local.is_standby ? var.standby.files_bucket : module.storage[0].name
}

module "network" {
  source = "../network"

  name                 = local.name
  cidr                 = var.cidr
  nat_gateway_count    = var.highly_available ? 2 : 1
  service_ports        = local.ports
  store_calls_notify   = var.store_calls_notify
  permissions_boundary = local.boundary
}

module "load_balancer" {
  source = "../load-balancer"

  name              = local.name
  vpc_id            = module.network.vpc_id
  subnet_ids        = module.network.public_subnet_ids
  security_group_id = module.network.security_group_ids["load_balancer"]
  certificate_arn   = var.certificate_arn
  origin_token      = var.edge.origin_token
  test_token        = var.edge.test_token
  services          = { for s, port in local.ports : s => { port = port, hostname = var.hostnames[s] } }
}

module "cluster" {
  source = "../ecs-cluster"

  name = local.name
}

module "secrets" {
  source = "../secrets"

  path           = local.is_standby ? var.standby.secret_path : local.secret_path
  existing       = local.is_standby
  replica_region = var.secrets_replica_region
  services       = keys(local.ports)
}

module "smtp" {
  source = "../smtp-login"

  name                 = local.name
  secret_name          = "${local.secret_path}/smtp"
  from_email           = var.from_email
  from_name            = var.from_name
  always_cc_email      = var.always_cc_email
  permissions_boundary = local.boundary
}

module "staff_client" {
  source = "../staff-login-client"
  count  = var.staff_user_pool == null ? 0 : 1

  name           = local.name
  user_pool_name = var.staff_user_pool
  hostnames      = values(var.hostnames)
  secret_name    = "${local.secret_path}/staff-login"
}

module "database" {
  source = "../database"

  name              = local.name
  secret_name       = "${local.secret_path}/db/admin"
  subnet_ids        = module.network.data_subnet_ids
  security_group_id = module.network.security_group_ids["database"]
  multi_az          = var.highly_available && !local.is_standby
  source_db_arn     = local.is_standby ? var.standby.source_db_arn : null
}

module "cache" {
  source = "../cache"

  name              = local.name
  secret_name       = "${local.secret_path}/redis"
  subnet_ids        = module.network.data_subnet_ids
  security_group_id = module.network.security_group_ids["cache"]
  copies            = var.highly_available && !local.is_standby ? 2 : 1
}

module "queue" {
  source = "../queue"

  name = "${local.name}-emails"
}

module "storage" {
  source = "../storage"
  count  = local.is_standby ? 0 : 1

  bucket_name = "${local.name}-files-${local.account_id}"
}

module "release_test" {
  source = "../release-test"
  count  = var.canary_release ? 1 : 0

  name                 = local.name
  edge_secret_arn      = nonsensitive(var.edge.secret_arn)
  store_url            = nonsensitive(var.edge.store_url)
  permissions_boundary = local.boundary
}

module "monitoring" {
  source = "../monitoring"

  name              = local.name
  alert_topic_arn   = var.alert_topic_arn
  load_balancer     = module.load_balancer.arn_suffix
  target_groups     = module.load_balancer.target_group_suffixes
  database_id       = module.database.identifier
  cache_id          = local.name
  email_queue       = module.queue.name
  dead_letter_queue = module.queue.dead_letter_name
  is_replica        = local.is_standby
  min_tasks         = { for s, n in var.scale : s => n.min if n.min > 0 }
}
