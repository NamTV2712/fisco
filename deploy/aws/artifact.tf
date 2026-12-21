locals {
  archive = "${path.module}/../../.local/aws/workspace.tar"
  # Destroy must still work when the local archive is gone.
  digest = fileexists(local.archive) ? filesha256(local.archive) : ""
}

resource "aws_s3_bucket" "runtime" {
  bucket_prefix = "fisco-runtime-"
}

resource "aws_s3_bucket_public_access_block" "runtime" {
  bucket                  = aws_s3_bucket.runtime.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_server_side_encryption_configuration" "runtime" {
  bucket = aws_s3_bucket.runtime.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_s3_bucket_policy" "runtime" {
  bucket = aws_s3_bucket_public_access_block.runtime.bucket
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid       = "DenyInsecureTransport"
      Effect    = "Deny"
      Principal = "*"
      Action    = "s3:*"
      Resource = [
        aws_s3_bucket.runtime.arn,
        "${aws_s3_bucket.runtime.arn}/*",
      ]
      Condition = {
        Bool = {
          "aws:SecureTransport" = "false"
        }
      }
    }]
  })
}

resource "aws_s3_object" "runtime" {
  bucket                 = aws_s3_bucket.runtime.id
  key                    = "workspace.tar"
  source                 = local.archive
  source_hash            = local.digest
  server_side_encryption = "AES256"

  depends_on = [
    aws_s3_bucket_public_access_block.runtime,
    aws_s3_bucket_server_side_encryption_configuration.runtime,
    aws_s3_bucket_policy.runtime,
  ]

  lifecycle {
    precondition {
      condition     = local.digest != ""
      error_message = "Run python -m deploy.aws.package from the repository root first."
    }
  }
}

resource "aws_secretsmanager_secret" "runtime_config" {
  name_prefix             = "fisco-runtime-config-"
  description             = "Optional runtime credentials (GROQ_API_KEY, SEC_USER_AGENT, feature flags) populated outside Terraform state."
  recovery_window_in_days = 0
}

resource "aws_iam_role" "workspace" {
  name_prefix = "fisco-workspace-"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "ec2.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy" "runtime" {
  role = aws_iam_role.workspace.id
  name = "workspace-access"
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "ReadRuntimeBundle"
        Effect   = "Allow"
        Action   = "s3:GetObject"
        Resource = "${aws_s3_bucket.runtime.arn}/${aws_s3_object.runtime.key}"
      },
      {
        Sid    = "ReadRuntimeSecrets"
        Effect = "Allow"
        Action = "secretsmanager:GetSecretValue"
        Resource = [
          aws_db_instance.postgres.master_user_secret[0].secret_arn,
          aws_secretsmanager_secret.runtime_config.arn,
        ]
      },
      {
        Sid      = "DecryptRuntimeSecrets"
        Effect   = "Allow"
        Action   = "kms:Decrypt"
        Resource = "arn:aws:kms:${local.region}:${var.account_id}:key/*"
        Condition = {
          StringEquals = {
            "kms:ViaService" = "secretsmanager.${local.region}.amazonaws.com"
          }
        }
      },
      {
        Sid    = "SessionManagerMinimal"
        Effect = "Allow"
        Action = [
          "ssm:UpdateInstanceInformation",
          "ssmmessages:CreateControlChannel",
          "ssmmessages:CreateDataChannel",
          "ssmmessages:OpenControlChannel",
          "ssmmessages:OpenDataChannel"
        ]
        Resource = "*"
      }
    ]
  })
}

resource "aws_iam_instance_profile" "workspace" {
  name_prefix = "fisco-workspace-"
  role        = aws_iam_role.workspace.name
}
