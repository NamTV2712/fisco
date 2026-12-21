data "aws_ssm_parameter" "ubuntu" {
  name            = "/aws/service/canonical/ubuntu/server/24.04/stable/current/amd64/hvm/ebs-gp3/ami-id"
  with_decryption = false
}

resource "aws_instance" "workspace" {
  # uv.lock targets Linux x86_64. m7i-flex.large (2 vCPU, 8 GiB RAM) is Free-Tier eligible and non-burstable.
  ami                         = nonsensitive(data.aws_ssm_parameter.ubuntu.value)
  instance_type               = "m7i-flex.large"
  subnet_id                   = aws_subnet.private_app.id
  associate_public_ip_address = false
  vpc_security_group_ids      = [aws_security_group.workspace.id]
  iam_instance_profile        = aws_iam_instance_profile.workspace.name
  tags                        = { Name = "${local.name}-app" }

  metadata_options {
    http_tokens                 = "required"
    http_put_response_hop_limit = 1
  }

  root_block_device {
    volume_type           = "gp3"
    volume_size           = 30
    encrypted             = true
    delete_on_termination = true
  }

  instance_initiated_shutdown_behavior = "stop"
  user_data_replace_on_change          = true
  user_data = templatefile("${path.module}/bootstrap.sh.tftpl", {
    region             = local.region
    bucket             = aws_s3_object.runtime.bucket
    key                = aws_s3_object.runtime.key
    sha256             = local.digest
    db_host            = aws_db_instance.postgres.address
    db_port            = aws_db_instance.postgres.port
    db_name            = aws_db_instance.postgres.db_name
    db_secret_arn      = aws_db_instance.postgres.master_user_secret[0].secret_arn
    runtime_secret_arn = aws_secretsmanager_secret.runtime_config.arn
    public_origin      = "https://${aws_cloudfront_distribution.workspace.domain_name}"
  })

  depends_on = [
    aws_route_table_association.private_app,
    aws_vpc_endpoint.s3,
    aws_iam_role_policy.runtime,
    aws_secretsmanager_secret.runtime_config,
    aws_vpc_security_group_ingress_rule.workspace_from_alb,
    aws_vpc_security_group_ingress_rule.rds_from_workspace,
    aws_db_instance.postgres,
  ]
}

output "web_url" {
  description = "Direct HTTPS web URL served via CloudFront + WAF -> ALB -> Private EC2."
  value       = "https://${aws_cloudfront_distribution.workspace.domain_name}"
}

output "instance_id" {
  description = "Private EC2 instance ID for optional SSM Session Manager shell/debug."
  value       = aws_instance.workspace.id
}

output "rds_endpoint" {
  description = "Private Amazon RDS PostgreSQL 17 endpoint (reachable only inside the VPC)."
  value       = aws_db_instance.postgres.endpoint
}

output "ssm_url" {
  description = "Optional loopback URL when using SSM Session Manager port forwarding."
  value       = "http://127.0.0.1:18765"
}

output "runtime_secret_arn" {
  description = "Secrets Manager ARN for optional runtime credentials (GROQ_API_KEY, SEC_USER_AGENT, Live SEC / LLM flags)."
  value       = aws_secretsmanager_secret.runtime_config.arn
}
