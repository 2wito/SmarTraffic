# Checks the plan without an account and without costs.

mock_provider "aws" {
  mock_data "aws_availability_zones" {
    defaults = { names = ["zone-a", "zone-b", "zone-c"] }
  }

  # AWS checks the form of these identifiers.
  mock_resource "aws_iam_role" {
    defaults = { arn = "arn:aws:iam::123456789012:role/any" }
  }
  mock_resource "aws_sqs_queue" {
    defaults = { arn = "arn:aws:sqs:eu-central-1:123456789012:any.fifo" }
  }
  mock_resource "aws_s3_bucket" {
    defaults = { arn = "arn:aws:s3:::any" }
  }
  mock_resource "aws_launch_template" {
    defaults = { id = "lt-0123456789abcdef0", latest_version = 1 }
  }
}
mock_provider "random" {}
mock_provider "http" {
  mock_data "http" {
    defaults = { response_body = "203.0.113.7\n" }
  }
}

variables {
  alert_email = "someone@example.com"
}

run "is_closed_to_the_internet" {
  command = plan

  assert {
    condition     = aws_eks_cluster.main.vpc_config[0].public_access_cidrs == toset(["203.0.113.7/32"])
    error_message = "Only this computer may reach the control plane."
  }
  assert {
    condition     = aws_db_instance.main.publicly_accessible == false && aws_db_instance.main.storage_encrypted
    error_message = "The database must be private and encrypted."
  }
  assert {
    condition     = alltrue([for subnet in aws_subnet.database : subnet.map_public_ip_on_launch != true])
    error_message = "The database must not be in a public network."
  }
  assert {
    condition     = aws_launch_template.servers.metadata_options[0].http_put_response_hop_limit == 1
    error_message = "Containers must not reach the role of the server."
  }
}

run "fits_the_free_plan_and_a_small_budget" {
  command = plan

  assert {
    condition     = contains(["c7i-flex.large", "m7i-flex.large"], one(aws_eks_node_group.main.instance_types))
    error_message = "The Free plan refuses other types of this size."
  }
  assert {
    condition     = aws_db_instance.main.backup_retention_period <= 1
    error_message = "The Free plan refuses longer backups."
  }
  assert {
    condition     = aws_eks_cluster.main.upgrade_policy[0].support_type == "STANDARD"
    error_message = "Extended support costs six times as much."
  }
  assert {
    condition     = aws_budgets_budget.monthly.cost_types[0].include_credit == false
    error_message = "The budget must count what the credits pay."
  }
}

run "can_be_deleted_completely" {
  command = plan

  assert {
    condition = alltrue([
      aws_db_instance.main.skip_final_snapshot,
      aws_db_instance.main.deletion_protection != true,
      aws_s3_bucket.recording.force_destroy,
      aws_ecr_repository.main.force_delete,
    ])
    error_message = "Something would stay behind and cost money."
  }
}

run "gives_every_service_only_its_own_rights" {
  command = apply

  assert {
    condition     = !strcontains(aws_iam_role_policy.service["controller"].policy, "sqs:")
    error_message = "The controller does not use the queue."
  }
  assert {
    condition     = !strcontains(aws_iam_role_policy.service["connector"].policy, "sqs:ReceiveMessage")
    error_message = "The connector only sends."
  }
  assert {
    condition     = !strcontains(join("", values(aws_iam_role_policy.service)[*].policy), "\"*\"")
    error_message = "No service may touch everything."
  }
}

run "works_without_a_recording" {
  command = apply

  variables {
    recording = "missing.gz"
  }

  assert {
    condition     = output.recording == null
    error_message = "There is no recording to point to."
  }
}

run "refuses_a_wrong_email" {
  command = plan

  variables {
    alert_email = "someone"
  }

  expect_failures = [var.alert_email]
}
