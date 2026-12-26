# Every service gets an identity of its own, with only the rights that it needs. No key is
# stored anywhere: EKS gives the containers credentials that expire after a few hours.

locals {
  read_recording = {
    Effect   = "Allow"
    Action   = ["s3:GetObject"]
    Resource = "${aws_s3_bucket.recording.arn}/*"
  }

  permissions = {
    connector = [
      local.read_recording,
      { Effect = "Allow", Action = ["sqs:SendMessage"], Resource = aws_sqs_queue.events.arn },
    ]
    ingest = [
      local.read_recording,
      {
        Effect   = "Allow"
        Action   = ["sqs:ReceiveMessage", "sqs:DeleteMessage"]
        Resource = aws_sqs_queue.events.arn
      },
      { Effect = "Allow", Action = ["sqs:SendMessage"], Resource = aws_sqs_queue.rejected.arn },
    ]
    controller = [local.read_recording]
    dashboard  = [local.read_recording]
  }
}

resource "aws_iam_role" "service" {
  for_each = local.permissions

  name = "${local.name}-${each.key}"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = ["sts:AssumeRole", "sts:TagSession"]
      Principal = { Service = "pods.eks.amazonaws.com" }
    }]
  })
}

resource "aws_iam_role_policy" "service" {
  for_each = local.permissions

  name   = "work"
  role   = aws_iam_role.service[each.key].id
  policy = jsonencode({ Version = "2012-10-17", Statement = each.value })
}

resource "aws_eks_pod_identity_association" "service" {
  for_each = local.permissions

  cluster_name    = aws_eks_cluster.main.name
  namespace       = "smart-traffic"
  service_account = each.key
  role_arn        = aws_iam_role.service[each.key].arn

  depends_on = [aws_iam_role_policy.service]
}
