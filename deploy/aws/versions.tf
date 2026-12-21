terraform {
  required_version = ">= 1.10, < 2.0"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.6"
    }
  }
}

variable "account_id" {
  description = "Intended 12-digit AWS account ID for this deployment. Supply explicitly (for example via TF_VAR_account_id) to prevent deploying to an unintended account."
  type        = string
  nullable    = false

  validation {
    condition     = can(regex("^[0-9]{12}$", var.account_id))
    error_message = "account_id must be an explicitly configured 12-digit AWS account ID."
  }
}

locals {
  region = "us-east-1"
  name   = "fisco"
}

provider "aws" {
  region              = local.region
  allowed_account_ids = [var.account_id]
  default_tags {
    tags = {
      Project     = "FiSco"
      Environment = "workspace"
      ManagedBy   = "Terraform"
    }
  }
}
