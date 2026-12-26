output "user_pool_id" {
  description = "ID of the staff user pool."
  value       = aws_cognito_user_pool.staff.id
}
