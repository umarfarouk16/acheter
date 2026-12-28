# GitHub Actions signs in with OIDC, so no AWS key is stored in GitHub.
# Each role trusts this repository only, and one exact context inside it.

resource "aws_iam_openid_connect_provider" "github" {
  url            = "https://token.actions.githubusercontent.com"
  client_id_list = ["sts.amazonaws.com"]
}

locals {
  # Repositories created after 15 July 2026 include numeric IDs in their identity
  subject = "repo:${var.github_owner}@${var.github_owner_id}/${var.github_repository}@${var.github_repository_id}"

  roles = {
    plan    = ["${local.subject}:pull_request", "${local.subject}:ref:refs/heads/main"]
    images  = ["${local.subject}:ref:refs/heads/main"]
    dev     = ["${local.subject}:environment:dev"]
    prod    = ["${local.subject}:environment:prod"]
    destroy = ["${local.subject}:environment:destroy"]
  }

  # What each deployment role is allowed to touch
  scopes = {
    dev     = { environments = ["dev"], states = ["dev"], regions = ["us-east-1"] }
    prod    = { environments = ["prod", "prod-dr"], states = ["prod", "prod-dr"], regions = ["us-east-1", "us-west-2"] }
    destroy = { environments = ["dev", "prod", "prod-dr"], states = ["dev", "prod", "prod-dr"], regions = ["us-east-1", "us-west-2"] }
  }

  ecr_repositories = "arn:aws:ecr:*:${local.account_id}:repository/acheter-*"
}

resource "aws_iam_role" "github" {
  for_each = local.roles

  name                 = "acheter-gha-${each.key}"
  description          = "GitHub Actions: ${each.key}"
  max_session_duration = contains(["dev", "prod", "destroy"], each.key) ? 7200 : 3600

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Federated = aws_iam_openid_connect_provider.github.arn }
      Action    = "sts:AssumeRoleWithWebIdentity"
      Condition = {
        StringEquals = {
          "token.actions.githubusercontent.com:aud" = "sts.amazonaws.com"
          "token.actions.githubusercontent.com:sub" = each.value
        }
      }
    }]
  })
}

# ── Permission boundary ──────────────────────────────────────────────────────
# The most that any role or user created by a deployment can ever do. Without
# it, a deployment role could create an administrator and become it.
resource "aws_iam_policy" "workload_boundary" {
  #checkov:skip=CKV_AWS_290:An upper limit, not a grant. Each role gets its own narrower policy
  #checkov:skip=CKV_AWS_355:An upper limit, not a grant. Each role gets its own narrower policy
  name        = "acheter-workload-boundary"
  description = "Upper limit for every role and user that Acheter deployments create."

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "OwnData"
        Effect = "Allow"
        Action = ["secretsmanager:GetSecretValue", "s3:GetObject", "s3:PutObject",
        "sqs:SendMessage", "sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:GetQueueAttributes", "sqs:GetQueueUrl"]
        Resource = [
          "arn:aws:secretsmanager:*:${local.account_id}:secret:acheter/*",
          "arn:aws:s3:::acheter-*-files-${local.account_id}/*",
          "arn:aws:sqs:*:${local.account_id}:acheter-*",
        ]
      },
      {
        Sid    = "RunContainers"
        Effect = "Allow"
        Action = ["ecr:GetAuthorizationToken", "ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer", "ecr:BatchCheckLayerAvailability",
          "logs:CreateLogGroup", "logs:CreateLogStream", "logs:PutLogEvents", "logs:DescribeLogGroups", "logs:DescribeLogStreams",
          "ses:SendRawEmail",
          "elasticloadbalancing:Describe*", "elasticloadbalancing:ModifyRule", "elasticloadbalancing:ModifyListener",
        "elasticloadbalancing:RegisterTargets", "elasticloadbalancing:DeregisterTargets"]
        Resource = "*"
      },
      {
        Sid      = "ReleaseTest"
        Effect   = "Allow"
        Action   = "lambda:InvokeFunction"
        Resource = "arn:aws:lambda:*:${local.account_id}:function:acheter-*"
      },
    ]
  })
}

# ── gha-plan: read infrastructure and state, never secret values ─────────────
resource "aws_iam_role_policy_attachment" "plan_read" {
  role       = aws_iam_role.github["plan"].name
  policy_arn = "arn:aws:iam::aws:policy/ReadOnlyAccess"
}

resource "aws_iam_role_policy" "plan" {
  name = "limits"
  role = aws_iam_role.github["plan"].id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "NoSecretsOrCustomerData"
        Effect = "Deny"
        Action = ["secretsmanager:GetSecretValue", "secretsmanager:BatchGetSecretValue", "ssm:GetParameter*", "sqs:ReceiveMessage",
          "logs:GetLogEvents", "logs:FilterLogEvents", "logs:StartQuery", "logs:GetQueryResults", "logs:StartLiveTail",
        "cognito-idp:ListUsers*", "cognito-idp:AdminGetUser", "rds:DownloadDBLogFilePortion", "rds:DownloadCompleteDBLogFile"]
        Resource = "*"
      },
      {
        Sid         = "NoOtherFiles"
        Effect      = "Deny"
        Action      = ["s3:GetObject", "s3:GetObjectVersion"]
        NotResource = "${aws_s3_bucket.state.arn}/*"
      },
      {
        Sid      = "SavePlans"
        Effect   = "Allow"
        Action   = "s3:PutObject"
        Resource = "${aws_s3_bucket.state.arn}/plans/*"
      },
    ]
  })
}

# ── gha-images: push images ──────────────────────────────────────────────────
resource "aws_iam_role_policy" "images" {
  name = "push-images"
  role = aws_iam_role.github["images"].id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = "ecr:GetAuthorizationToken"
        Resource = "*"
      },
      {
        Effect = "Allow"
        Action = ["ecr:BatchCheckLayerAvailability", "ecr:BatchGetImage", "ecr:CompleteLayerUpload", "ecr:DescribeImages",
        "ecr:GetDownloadUrlForLayer", "ecr:InitiateLayerUpload", "ecr:PutImage", "ecr:UploadLayerPart"]
        Resource = local.ecr_repositories
      },
    ]
  })
}

# ── gha-dev, gha-prod and gha-destroy ────────────────────────────────────────
resource "aws_iam_role_policy_attachment" "deploy_read" {
  for_each = local.scopes

  role       = aws_iam_role.github[each.key].name
  policy_arn = "arn:aws:iam::aws:policy/ReadOnlyAccess"
}

resource "aws_iam_policy" "deploy_platform" {
  for_each = local.scopes

  name        = "acheter-gha-${each.key}-platform"
  description = "Network, containers, data and edge for ${each.key}"

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        # No instance actions, so other servers in the account are out of reach
        Sid    = "NetworkCreate"
        Effect = "Allow"
        Action = ["ec2:Create*Vpc*", "ec2:CreateSubnet", "ec2:CreateRoute*", "ec2:CreateInternetGateway", "ec2:CreateNatGateway",
          "ec2:CreateSecurityGroup", "ec2:CreateFlowLogs", "ec2:CreateTags", "ec2:AllocateAddress", "ec2:AttachInternetGateway",
        "ec2:Associate*", "ec2:ModifyVpc*", "ec2:ModifySubnetAttribute"]
        Resource  = "*"
        Condition = { StringEquals = { "aws:RequestedRegion" = each.value.regions } }
      },
      {
        Sid    = "NetworkChangeOwn"
        Effect = "Allow"
        Action = ["ec2:Delete*", "ec2:DetachInternetGateway", "ec2:Disassociate*", "ec2:ReleaseAddress", "ec2:ReplaceRoute*",
        "ec2:Authorize*", "ec2:Revoke*", "ec2:ModifySecurityGroupRules", "ec2:UpdateSecurityGroupRuleDescriptions*"]
        Resource = "*"
        Condition = {
          StringEquals = {
            "aws:RequestedRegion"         = each.value.regions
            "aws:ResourceTag/Project"     = "acheter"
            "aws:ResourceTag/Environment" = each.value.environments
          }
        }
      },
      {
        # A new firewall rule has no tags to check yet. Its security group is
        # checked too, by the statement above, so other groups stay out of reach.
        Sid       = "NetworkNewRules"
        Effect    = "Allow"
        Action    = ["ec2:AuthorizeSecurityGroupIngress", "ec2:AuthorizeSecurityGroupEgress"]
        Resource  = "arn:aws:ec2:*:${local.account_id}:security-group-rule/*"
        Condition = { StringEquals = { "aws:RequestedRegion" = each.value.regions } }
      },
      {
        # The database and Redis use AWS's own default settings groups
        Sid    = "DefaultSettingsGroups"
        Effect = "Allow"
        Action = ["rds:CreateDBInstance*", "rds:ModifyDBInstance", "rds:RestoreDBInstance*",
        "elasticache:CreateReplicationGroup", "elasticache:ModifyReplicationGroup"]
        Resource  = ["arn:aws:rds:*:${local.account_id}:og:default:*", "arn:aws:elasticache:*:${local.account_id}:parametergroup:default.*"]
        Condition = { StringEquals = { "aws:RequestedRegion" = each.value.regions } }
      },
      {
        Sid    = "NamedResources"
        Effect = "Allow"
        Action = ["ecs:*", "elasticloadbalancing:*", "rds:*", "elasticache:*", "sqs:*", "logs:*", "cloudwatch:*", "lambda:*", "secretsmanager:*", "s3:*"]
        Resource = flatten([for e in each.value.environments : [
          "arn:aws:ecs:*:${local.account_id}:*/acheter-${e}",
          "arn:aws:ecs:*:${local.account_id}:*/acheter-${e}/*",
          "arn:aws:ecs:*:${local.account_id}:task-definition/acheter-${e}-*",
          "arn:aws:elasticloadbalancing:*:${local.account_id}:*/acheter-${e}-*",
          "arn:aws:elasticloadbalancing:*:${local.account_id}:*/app/acheter-${e}/*",
          "arn:aws:rds:*:${local.account_id}:*:acheter-${e}*",
          "arn:aws:elasticache:*:${local.account_id}:*:acheter-${e}*",
          "arn:aws:sqs:*:${local.account_id}:acheter-${e}-*",
          "arn:aws:logs:*:${local.account_id}:log-group:/acheter/${e}/*",
          "arn:aws:logs:*:${local.account_id}:log-group:aws-waf-logs-acheter-${e}*",
          "arn:aws:logs:*:${local.account_id}:log-group:/aws/rds/instance/acheter-${e}/*",
          "arn:aws:logs:*:${local.account_id}:log-group:/aws/lambda/acheter-${e}-*",
          "arn:aws:cloudwatch:*:${local.account_id}:alarm:acheter-${e}-*",
          "arn:aws:cloudwatch::${local.account_id}:dashboard/acheter-${e}*",
          "arn:aws:lambda:*:${local.account_id}:function:acheter-${e}-*",
          "arn:aws:secretsmanager:*:${local.account_id}:secret:acheter/${e}/*",
          "arn:aws:s3:::acheter-${e}-files-${local.account_id}",
          "arn:aws:s3:::acheter-${e}-files-${local.account_id}/*",
        ]])
      },
    ]
  })
}

resource "aws_iam_policy" "deploy_account" {
  for_each = local.scopes

  name        = "acheter-gha-${each.key}-account"
  description = "State, roles and services without per-resource names for ${each.key}"

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        # AWS offers no resource-level control for these, or only on generated IDs
        Sid    = "ServicesWithoutNames"
        Effect = "Allow"
        Action = ["ecs:RegisterTaskDefinition", "ecs:DeregisterTaskDefinition", "ecs:DeleteTaskDefinitions",
          "application-autoscaling:*", "servicediscovery:*",
          "logs:CreateLogDelivery", "logs:DeleteLogDelivery", "logs:PutResourcePolicy",
          "ecr:GetAuthorizationToken", "cloudwatch:PutMetricData",
        "kms:DescribeKey", "kms:CreateGrant", "kms:Decrypt", "kms:GenerateDataKey*"]
        Resource  = "*"
        Condition = { StringEquals = { "aws:RequestedRegion" = each.value.regions } }
      },
      {
        # CloudFront, its firewall and Route 53 are global
        Sid    = "Edge"
        Effect = "Allow"
        Action = ["cloudfront:CreateDistribution*", "cloudfront:UpdateDistribution", "cloudfront:DeleteDistribution", "cloudfront:TagResource",
          "cloudfront:CreateOriginAccessControl", "cloudfront:UpdateOriginAccessControl", "cloudfront:DeleteOriginAccessControl",
          "wafv2:*", "route53:ChangeResourceRecordSets", "route53:ChangeTagsForResource",
          "route53:CreateHealthCheck", "route53:UpdateHealthCheck", "route53:DeleteHealthCheck",
        "cognito-idp:CreateUserPoolClient", "cognito-idp:UpdateUserPoolClient", "cognito-idp:DeleteUserPoolClient"]
        Resource = "*"
      },
      {
        Sid      = "MarkTestedImages"
        Effect   = "Allow"
        Action   = ["ecr:PutImage", "ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer", "ecr:BatchCheckLayerAvailability"]
        Resource = local.ecr_repositories
      },
      {
        Sid    = "State"
        Effect = "Allow"
        Action = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"]
        Resource = concat(
          [for s in each.value.states : "${aws_s3_bucket.state.arn}/${s}/*"],
          each.key == "prod" ? ["${aws_s3_bucket.state.arn}/plans/*"] : [],
        )
      },
      {
        # Anything created must carry the boundary, so it can never exceed it
        Sid    = "IdentitiesCreate"
        Effect = "Allow"
        Action = ["iam:CreateRole", "iam:CreateUser", "iam:PutRolePolicy", "iam:PutUserPolicy", "iam:AttachRolePolicy",
        "iam:DeleteRolePolicy", "iam:DetachRolePolicy", "iam:DeleteUserPolicy"]
        Resource  = flatten([for e in each.value.environments : ["arn:aws:iam::${local.account_id}:role/acheter-${e}-*", "arn:aws:iam::${local.account_id}:user/acheter-${e}-*"]])
        Condition = { StringEquals = { "iam:PermissionsBoundary" = aws_iam_policy.workload_boundary.arn } }
      },
      {
        Sid    = "IdentitiesManage"
        Effect = "Allow"
        Action = ["iam:DeleteRole", "iam:UpdateRole", "iam:UpdateRoleDescription", "iam:UpdateAssumeRolePolicy", "iam:TagRole", "iam:UntagRole",
        "iam:DeleteUser", "iam:DeleteLoginProfile", "iam:TagUser", "iam:UntagUser", "iam:CreateAccessKey", "iam:DeleteAccessKey", "iam:UpdateAccessKey"]
        Resource = flatten([for e in each.value.environments : ["arn:aws:iam::${local.account_id}:role/acheter-${e}-*", "arn:aws:iam::${local.account_id}:user/acheter-${e}-*"]])
      },
      {
        Sid       = "PassRoles"
        Effect    = "Allow"
        Action    = "iam:PassRole"
        Resource  = [for e in each.value.environments : "arn:aws:iam::${local.account_id}:role/acheter-${e}-*"]
        Condition = { StringEquals = { "iam:PassedToService" = ["ecs-tasks.amazonaws.com", "ecs.amazonaws.com", "lambda.amazonaws.com", "vpc-flow-logs.amazonaws.com"] } }
      },
      {
        Sid      = "ServiceLinkedRoles"
        Effect   = "Allow"
        Action   = "iam:CreateServiceLinkedRole"
        Resource = "arn:aws:iam::${local.account_id}:role/aws-service-role/*"
        Condition = {
          StringEquals = {
            "iam:AWSServiceName" = ["ecs.amazonaws.com", "ecs.application-autoscaling.amazonaws.com", "elasticloadbalancing.amazonaws.com",
            "rds.amazonaws.com", "elasticache.amazonaws.com", "wafv2.amazonaws.com", "delivery.logs.amazonaws.com"]
          }
        }
      },
    ]
  })
}

resource "aws_iam_role_policy_attachment" "deploy_platform" {
  for_each = local.scopes

  role       = aws_iam_role.github[each.key].name
  policy_arn = aws_iam_policy.deploy_platform[each.key].arn
}

resource "aws_iam_role_policy_attachment" "deploy_account" {
  for_each = local.scopes

  role       = aws_iam_role.github[each.key].name
  policy_arn = aws_iam_policy.deploy_account[each.key].arn
}

# ReadOnlyAccess can open every file in S3. This narrows it to the role's own
# state and files, so that dev cannot read prod's state.
resource "aws_iam_role_policy" "deploy_files" {
  for_each = local.scopes

  name = "own-files-only"
  role = aws_iam_role.github[each.key].id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid    = "NoOtherFiles"
      Effect = "Deny"
      Action = ["s3:GetObject", "s3:GetObjectVersion"]
      NotResource = concat(
        [for s in each.value.states : "${aws_s3_bucket.state.arn}/${s}/*"],
        [for e in each.value.environments : "arn:aws:s3:::acheter-${e}-files-${local.account_id}/*"],
        each.key == "prod" ? ["${aws_s3_bucket.state.arn}/plans/*"] : [],
      )
    }]
  })
}

# The destroy role runs without approval, so it can remove things but not make them
resource "aws_iam_role_policy" "destroy_only" {
  name = "no-creating"
  role = aws_iam_role.github["destroy"].id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid    = "NoCreating"
      Effect = "Deny"
      Action = ["ec2:Create*", "ec2:AllocateAddress", "ecs:Create*", "ecs:RunTask", "ecs:StartTask", "ecs:RegisterTaskDefinition", "ecs:ExecuteCommand",
        "rds:Create*", "rds:Restore*", "elasticache:Create*", "elasticloadbalancing:Create*", "cloudfront:Create*", "wafv2:Create*",
        "lambda:Create*", "lambda:UpdateFunctionCode", "lambda:InvokeFunction", "sqs:CreateQueue", "sqs:ReceiveMessage",
        "secretsmanager:CreateSecret", "secretsmanager:PutSecretValue",
        "s3:CreateBucket", "ecr:PutImage", "iam:CreateRole", "iam:CreateUser", "iam:CreateAccessKey", "iam:PutRolePolicy", "iam:PutUserPolicy",
      "iam:AttachRolePolicy", "iam:UpdateAssumeRolePolicy", "iam:PassRole"]
      Resource = "*"
      },
      {
        # Destroying the standby reads this one, because its configuration does
        Sid         = "NoSecretValues"
        Effect      = "Deny"
        Action      = ["secretsmanager:GetSecretValue", "secretsmanager:BatchGetSecretValue"]
        NotResource = "arn:aws:secretsmanager:*:${local.account_id}:secret:acheter/prod/edge-*"
    }]
  })
}
