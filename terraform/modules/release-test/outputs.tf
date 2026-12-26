output "function_arn" {
  description = "Function that checks the new version."
  value       = aws_lambda_function.main.arn
}

output "hook_role_arn" {
  description = "Role that lets ECS call the function."
  value       = aws_iam_role.hook.arn
  depends_on  = [aws_iam_role_policy.hook]
}
