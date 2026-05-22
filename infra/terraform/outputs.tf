output "state_machine_arn" {
  value       = aws_sfn_state_machine.processamento.arn
  description = "ARN da State Machine"
}

output "bucket_origem" {
  value       = aws_s3_bucket.origem.id
  description = "Nome do bucket de entrada de arquivos"
}

output "tabela_processamentos" {
  value       = aws_dynamodb_table.processamentos.name
  description = "Nome da tabela DynamoDB"
}

output "topic_alertas_arn" {
  value       = aws_sns_topic.alertas.arn
  description = "ARN do tópico SNS de alertas"
}

output "log_group_sfn" {
  value       = aws_cloudwatch_log_group.sfn.name
  description = "Log group do Step Functions"
}
