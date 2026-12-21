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
  description = "Full ID of the FiSco account, supplied locally."
  type        = string
  validation {
    condition     = can(regex("^[0-9]{8}4998$", var.account_id))
    error_message = "Use the 12-digit AWS account ending in 4998."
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
