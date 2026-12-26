output "region" {
  value = var.region
}

output "cluster" {
  value = aws_eks_cluster.main.name
}

output "image" {
  value = aws_ecr_repository.main.repository_url
}

output "queue_url" {
  value = aws_sqs_queue.events.url
}

output "rejected_queue_url" {
  value = aws_sqs_queue.rejected.url
}

output "recording" {
  description = "Empty if there is no recording."
  value       = one([for file in aws_s3_object.recording : "s3://${file.bucket}/${file.key}"])
}

output "database_url" {
  value = join("", [
    "postgresql://traffic:${random_password.database.result}@",
    "${aws_db_instance.main.endpoint}/traffic?sslmode=require",
  ])
  sensitive = true
}
