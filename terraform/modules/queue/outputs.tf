output "arn" {
  description = "ARN of the queue."
  value       = aws_sqs_queue.main.arn
}

output "dead_letter_name" {
  description = "Name of the dead-letter queue."
  value       = aws_sqs_queue.dead_letter.name
}

output "name" {
  description = "Name of the queue."
  value       = aws_sqs_queue.main.name
}

output "url" {
  description = "URL of the queue."
  value       = aws_sqs_queue.main.url
}
