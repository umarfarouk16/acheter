data "archive_file" "code" {
  type        = "zip"
  source_file = "${path.module}/src/release_test.py"
  output_path = "${path.root}/release_test.zip"
}

resource "aws_cloudwatch_log_group" "main" {
  name              = "/aws/lambda/${var.name}-release-test"
  retention_in_days = 14
}

resource "aws_iam_role" "function" {
  name                 = "${var.name}-release-test"
  permissions_boundary = var.permissions_boundary

  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "sts:AssumeRole", Principal = { Service = "lambda.amazonaws.com" } }]
  })
}

resource "aws_iam_role_policy" "function" {
  name = "run"
  role = aws_iam_role.function.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = ["secretsmanager:GetSecretValue"], Resource = var.edge_secret_arn },
      { Effect = "Allow", Action = ["logs:CreateLogStream", "logs:PutLogEvents"], Resource = "${aws_cloudwatch_log_group.main.arn}:*" },
    ]
  })
}

resource "aws_lambda_function" "main" {
  #checkov:skip=CKV_AWS_117:It tests the public address, so it must run outside the VPC
  #checkov:skip=CKV_AWS_116:ECS calls it directly and reads the answer, so there is nothing to queue
  #checkov:skip=CKV_AWS_115:Runs a few times per release
  #checkov:skip=CKV_AWS_272:The code is in this repository and deployed by the same reviewed pipeline
  #checkov:skip=CKV_AWS_50:Its log is enough to debug three page loads
  #checkov:skip=CKV_AWS_173:Its settings are not secret
  function_name    = "${var.name}-release-test"
  description      = "Checks a new store version before customers see it"
  role             = aws_iam_role.function.arn
  runtime          = "python3.13"
  handler          = "release_test.handler"
  timeout          = 60
  filename         = data.archive_file.code.output_path
  source_code_hash = data.archive_file.code.output_base64sha256

  environment {
    variables = {
      EDGE_SECRET_ARN = var.edge_secret_arn
      STORE_URL       = var.store_url
    }
  }

  depends_on = [aws_cloudwatch_log_group.main, aws_iam_role_policy.function]
}

# Lets ECS call the function
resource "aws_iam_role" "hook" {
  name                 = "${var.name}-release-hook"
  permissions_boundary = var.permissions_boundary

  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "sts:AssumeRole", Principal = { Service = "ecs.amazonaws.com" } }]
  })
}

resource "aws_iam_role_policy" "hook" {
  name = "call-release-test"
  role = aws_iam_role.hook.id

  policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "lambda:InvokeFunction", Resource = aws_lambda_function.main.arn }]
  })
}
