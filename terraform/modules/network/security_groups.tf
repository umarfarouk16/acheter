# Only the paths the shop needs. Anything not listed here is refused.

data "aws_ec2_managed_prefix_list" "cloudfront" {
  name = "com.amazonaws.global.cloudfront.origin-facing"
}

locals {
  services = toset(keys(var.service_ports))

  # caller => service
  calls = merge(
    {
      store_payments  = { from = "store", to = "payments" }
      store_orders    = { from = "store", to = "orders" }
      store_warehouse = { from = "store", to = "warehouse" }
      warehouse_store = { from = "warehouse", to = "store" }
    },
    var.store_calls_notify ? { store_notify = { from = "store", to = "notify" } } : {},
  )
}

resource "aws_security_group" "load_balancer" {
  #checkov:skip=CKV2_AWS_5:Attached to the load balancer in another module
  name        = "${var.name}-load-balancer"
  description = "Load balancer: HTTPS from CloudFront only"
  vpc_id      = aws_vpc.main.id

  tags = { Name = "${var.name}-load-balancer" }
}

resource "aws_security_group" "service" {
  #checkov:skip=CKV2_AWS_5:Attached to the ECS services in another module
  for_each = local.services

  name        = "${var.name}-${each.key}"
  description = "ECS service ${each.key}"
  vpc_id      = aws_vpc.main.id

  tags = { Name = "${var.name}-${each.key}" }
}

resource "aws_security_group" "release" {
  #checkov:skip=CKV2_AWS_5:Used by the one-off release task
  name        = "${var.name}-release"
  description = "One-off release task"
  vpc_id      = aws_vpc.main.id

  tags = { Name = "${var.name}-release" }
}

resource "aws_security_group" "database" {
  #checkov:skip=CKV2_AWS_5:Attached to RDS in another module
  name        = "${var.name}-database"
  description = "MySQL"
  vpc_id      = aws_vpc.main.id

  tags = { Name = "${var.name}-database" }
}

resource "aws_security_group" "cache" {
  #checkov:skip=CKV2_AWS_5:Attached to ElastiCache in another module
  name        = "${var.name}-cache"
  description = "Redis"
  vpc_id      = aws_vpc.main.id

  tags = { Name = "${var.name}-cache" }
}

# ── Load balancer ────────────────────────────────────────────────────────────
resource "aws_vpc_security_group_ingress_rule" "cloudfront" {
  security_group_id = aws_security_group.load_balancer.id
  description       = "HTTPS from CloudFront"
  prefix_list_id    = data.aws_ec2_managed_prefix_list.cloudfront.id
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
}

resource "aws_vpc_security_group_egress_rule" "load_balancer" {
  for_each = var.service_ports

  security_group_id            = aws_security_group.load_balancer.id
  description                  = "To ${each.key}"
  referenced_security_group_id = aws_security_group.service[each.key].id
  ip_protocol                  = "tcp"
  from_port                    = each.value
  to_port                      = each.value
}

resource "aws_vpc_security_group_ingress_rule" "from_load_balancer" {
  for_each = var.service_ports

  security_group_id            = aws_security_group.service[each.key].id
  description                  = "From the load balancer"
  referenced_security_group_id = aws_security_group.load_balancer.id
  ip_protocol                  = "tcp"
  from_port                    = each.value
  to_port                      = each.value
}

# ── Service to service ───────────────────────────────────────────────────────
resource "aws_vpc_security_group_ingress_rule" "call" {
  for_each = local.calls

  security_group_id            = aws_security_group.service[each.value.to].id
  description                  = "From ${each.value.from}"
  referenced_security_group_id = aws_security_group.service[each.value.from].id
  ip_protocol                  = "tcp"
  from_port                    = var.service_ports[each.value.to]
  to_port                      = var.service_ports[each.value.to]
}

resource "aws_vpc_security_group_egress_rule" "call" {
  for_each = local.calls

  security_group_id            = aws_security_group.service[each.value.from].id
  description                  = "To ${each.value.to}"
  referenced_security_group_id = aws_security_group.service[each.value.to].id
  ip_protocol                  = "tcp"
  from_port                    = var.service_ports[each.value.to]
  to_port                      = var.service_ports[each.value.to]
}

# ── Out to AWS: images, secrets, logs, SQS and S3 ────────────────────────────
resource "aws_vpc_security_group_egress_rule" "https" {
  for_each = merge({ for s in local.services : s => aws_security_group.service[s].id }, { release = aws_security_group.release.id })

  security_group_id = each.value
  description       = "HTTPS to AWS services"
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
}

resource "aws_vpc_security_group_egress_rule" "smtp" {
  security_group_id = aws_security_group.service["notify"].id
  description       = "Email through SES"
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "tcp"
  from_port         = 587
  to_port           = 587
}

# ── Data tier ────────────────────────────────────────────────────────────────
resource "aws_vpc_security_group_ingress_rule" "database" {
  for_each = merge({ for s in local.services : s => aws_security_group.service[s].id }, { release = aws_security_group.release.id })

  security_group_id            = aws_security_group.database.id
  description                  = "MySQL from ${each.key}"
  referenced_security_group_id = each.value
  ip_protocol                  = "tcp"
  from_port                    = 3306
  to_port                      = 3306
}

resource "aws_vpc_security_group_egress_rule" "database" {
  for_each = merge({ for s in local.services : s => aws_security_group.service[s].id }, { release = aws_security_group.release.id })

  security_group_id            = each.value
  description                  = "MySQL"
  referenced_security_group_id = aws_security_group.database.id
  ip_protocol                  = "tcp"
  from_port                    = 3306
  to_port                      = 3306
}

resource "aws_vpc_security_group_ingress_rule" "cache" {
  security_group_id            = aws_security_group.cache.id
  description                  = "Redis from the store"
  referenced_security_group_id = aws_security_group.service["store"].id
  ip_protocol                  = "tcp"
  from_port                    = 6379
  to_port                      = 6379
}

resource "aws_vpc_security_group_egress_rule" "cache" {
  security_group_id            = aws_security_group.service["store"].id
  description                  = "Redis"
  referenced_security_group_id = aws_security_group.cache.id
  ip_protocol                  = "tcp"
  from_port                    = 6379
  to_port                      = 6379
}
