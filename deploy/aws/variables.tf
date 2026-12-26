variable "region" {
  description = "Where everything runs."
  type        = string
  default     = "eu-central-1"
}

variable "alert_email" {
  description = "Gets a message when the costs of a month pass the limits."
  type        = string

  validation {
    condition     = can(regex("^[^@\\s]+@[^@\\s]+\\.[^@\\s]+$", var.alert_email))
    error_message = "This is not an email address."
  }
}

variable "monthly_budget" {
  description = "Dollars per month, before credits. A warning only: AWS does not stop at it."
  type        = number
  default     = 20
}

variable "admin_cidr" {
  description = "Who may reach the control plane of the cluster. The default is this computer."
  type        = string
  default     = null
}

variable "kubernetes_version" {
  description = "Keep it in standard support: extended support costs six times as much."
  type        = string
  default     = "1.36"
}

variable "node_type" {
  description = "The AWS Free plan accepts only types that are marked as eligible."
  type        = string
  default     = "m7i-flex.large"
}

variable "node_count" {
  description = "One is enough. Two also survive the loss of a server."
  type        = number
  default     = 1

  validation {
    condition     = var.node_count >= 1 && var.node_count <= 3
    error_message = "Choose 1 to 3 servers."
  }
}

variable "recording" {
  description = "The file from convert-recording. Without it, Zurich shows only the comparison."
  type        = string
  default     = "../../data/zurich.json.gz"
}
