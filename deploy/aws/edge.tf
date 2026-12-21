# Edge & Load Balancing Layer:
# - AWS WAF (CloudFront scope): rate-based flood limit + AWSManagedRulesKnownBadInputsRuleSet.
# - Amazon CloudFront: free managed HTTPS URL (https://<id>.cloudfront.net) with SecurityHeadersPolicy.
# - Application Load Balancer (Public Subnets 1a/1b): accepts traffic only from CloudFront prefix list
#   and requires matching X-Origin-Verify header before forwarding to EC2 in the private app subnet.

resource "random_password" "origin_verify" {
  length  = 32
  special = false
}

resource "aws_lb" "workspace" {
  name                       = "${local.name}-alb"
  internal                   = false
  load_balancer_type         = "application"
  security_groups            = [aws_security_group.alb.id]
  subnets                    = [aws_subnet.public_a.id, aws_subnet.public_b.id]
  idle_timeout               = 120
  drop_invalid_header_fields = true
  tags                       = { Name = "${local.name}-alb" }
}

resource "aws_lb_target_group" "workspace" {
  name                 = "${local.name}-app-tg"
  port                 = 18765
  protocol             = "HTTP"
  target_type          = "instance"
  vpc_id               = aws_vpc.workspace.id
  deregistration_delay = 15

  health_check {
    enabled             = true
    path                = "/healthz"
    protocol            = "HTTP"
    port                = "traffic-port"
    matcher             = "200"
    interval            = 15
    timeout             = 5
    healthy_threshold   = 2
    unhealthy_threshold = 3
  }

  tags = { Name = "${local.name}-app-tg" }
}

resource "aws_lb_target_group_attachment" "workspace" {
  target_group_arn = aws_lb_target_group.workspace.arn
  target_id        = aws_instance.workspace.id
  port             = 18765
}

resource "aws_lb_listener" "http" {
  load_balancer_arn = aws_lb.workspace.arn
  port              = 80
  protocol          = "HTTP"

  default_action {
    type = "fixed-response"
    fixed_response {
      content_type = "text/plain"
      message_body = "Forbidden"
      status_code  = "403"
    }
  }
}

resource "aws_lb_listener_rule" "cloudfront_origin" {
  listener_arn = aws_lb_listener.http.arn
  priority     = 1

  action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.workspace.arn
  }

  condition {
    http_header {
      http_header_name = "X-Origin-Verify"
      values           = [random_password.origin_verify.result]
    }
  }
}

resource "aws_wafv2_web_acl" "cloudfront" {
  name        = "${local.name}-edge-waf"
  description = "Rate-based and bad-input protection for FiSco CloudFront distribution."
  scope       = "CLOUDFRONT"

  default_action {
    allow {}
  }

  rule {
    name     = "RateLimitPerIP"
    priority = 1

    action {
      block {}
    }

    statement {
      rate_based_statement {
        limit              = 300
        aggregate_key_type = "IP"
      }
    }

    visibility_config {
      cloudwatch_metrics_enabled = true
      metric_name                = "${local.name}-rate-limit"
      sampled_requests_enabled   = true
    }
  }

  rule {
    name     = "AWSManagedRulesKnownBadInputsRuleSet"
    priority = 2

    override_action {
      none {}
    }

    statement {
      managed_rule_group_statement {
        name        = "AWSManagedRulesKnownBadInputsRuleSet"
        vendor_name = "AWS"
      }
    }

    visibility_config {
      cloudwatch_metrics_enabled = true
      metric_name                = "${local.name}-known-bad-inputs"
      sampled_requests_enabled   = true
    }
  }

  visibility_config {
    cloudwatch_metrics_enabled = true
    metric_name                = "${local.name}-edge-waf"
    sampled_requests_enabled   = true
  }

  tags = { Name = "${local.name}-edge-waf" }
}

data "aws_cloudfront_cache_policy" "disabled" {
  name = "Managed-CachingDisabled"
}

data "aws_cloudfront_origin_request_policy" "all_viewer" {
  name = "Managed-AllViewer"
}

data "aws_cloudfront_response_headers_policy" "security" {
  name = "Managed-SecurityHeadersPolicy"
}

resource "aws_cloudfront_distribution" "workspace" {
  enabled         = true
  is_ipv6_enabled = true
  comment         = "FiSco HTTPS web entrypoint"
  http_version    = "http2and3"
  price_class     = "PriceClass_100"
  web_acl_id      = aws_wafv2_web_acl.cloudfront.arn

  origin {
    domain_name = aws_lb.workspace.dns_name
    origin_id   = "fisco-alb"

    custom_origin_config {
      http_port                = 80
      https_port               = 443
      origin_protocol_policy   = "http-only"
      origin_ssl_protocols     = ["TLSv1.2"]
      origin_read_timeout      = 60
      origin_keepalive_timeout = 60
    }

    custom_header {
      name  = "X-Origin-Verify"
      value = random_password.origin_verify.result
    }
  }

  default_cache_behavior {
    target_origin_id           = "fisco-alb"
    viewer_protocol_policy     = "redirect-to-https"
    allowed_methods            = ["GET", "HEAD", "OPTIONS", "PUT", "POST", "PATCH", "DELETE"]
    cached_methods             = ["GET", "HEAD"]
    compress                   = true
    cache_policy_id            = data.aws_cloudfront_cache_policy.disabled.id
    origin_request_policy_id   = data.aws_cloudfront_origin_request_policy.all_viewer.id
    response_headers_policy_id = data.aws_cloudfront_response_headers_policy.security.id
  }

  restrictions {
    geo_restriction {
      restriction_type = "none"
    }
  }

  viewer_certificate {
    cloudfront_default_certificate = true
  }

  tags = { Name = "${local.name}-cdn" }
}
