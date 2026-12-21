# Three-tier VPC layout across two Availability Zones:
# - Public subnets (us-east-1a, us-east-1b): ALB (CloudFront-only ingress) and NAT Gateway.
# - Private app subnet (us-east-1a): FiSco EC2 instance (no public IPv4, accepts TCP 18765 only from ALB SG).
# - Private data subnets (us-east-1a, us-east-1b): Amazon RDS PostgreSQL 17 + pgvector (isolated, no internet route).

data "aws_ec2_managed_prefix_list" "cloudfront" {
  name = "com.amazonaws.global.cloudfront.origin-facing"
}

resource "aws_vpc" "workspace" {
  cidr_block           = "10.42.0.0/20"
  enable_dns_support   = true
  enable_dns_hostnames = true
  tags                 = { Name = local.name }
}

resource "aws_subnet" "public_a" {
  vpc_id            = aws_vpc.workspace.id
  cidr_block        = "10.42.0.0/24"
  availability_zone = "us-east-1a"
  tags              = { Name = "${local.name}-public-a" }
}

resource "aws_subnet" "public_b" {
  vpc_id            = aws_vpc.workspace.id
  cidr_block        = "10.42.1.0/24"
  availability_zone = "us-east-1b"
  tags              = { Name = "${local.name}-public-b" }
}

resource "aws_subnet" "private_app" {
  vpc_id            = aws_vpc.workspace.id
  cidr_block        = "10.42.2.0/24"
  availability_zone = "us-east-1a"
  tags              = { Name = "${local.name}-private-app-a" }
}

resource "aws_subnet" "private_data_a" {
  vpc_id            = aws_vpc.workspace.id
  cidr_block        = "10.42.4.0/24"
  availability_zone = "us-east-1a"
  tags              = { Name = "${local.name}-private-data-a" }
}

resource "aws_subnet" "private_data_b" {
  vpc_id            = aws_vpc.workspace.id
  cidr_block        = "10.42.5.0/24"
  availability_zone = "us-east-1b"
  tags              = { Name = "${local.name}-private-data-b" }
}

resource "aws_internet_gateway" "outbound" {
  vpc_id = aws_vpc.workspace.id
  tags   = { Name = local.name }
}

resource "aws_eip" "nat" {
  domain = "vpc"
  tags   = { Name = "${local.name}-nat" }
}

resource "aws_nat_gateway" "outbound" {
  allocation_id = aws_eip.nat.id
  subnet_id     = aws_subnet.public_a.id
  tags          = { Name = "${local.name}-nat" }

  depends_on = [aws_internet_gateway.outbound]
}

resource "aws_route_table" "public" {
  vpc_id = aws_vpc.workspace.id
  route {
    cidr_block = "0.0.0.0/0"
    gateway_id = aws_internet_gateway.outbound.id
  }
  tags = { Name = "${local.name}-public" }
}

resource "aws_route_table_association" "public_a" {
  subnet_id      = aws_subnet.public_a.id
  route_table_id = aws_route_table.public.id
}

resource "aws_route_table_association" "public_b" {
  subnet_id      = aws_subnet.public_b.id
  route_table_id = aws_route_table.public.id
}

resource "aws_route_table" "private_app" {
  vpc_id = aws_vpc.workspace.id
  route {
    cidr_block     = "0.0.0.0/0"
    nat_gateway_id = aws_nat_gateway.outbound.id
  }
  tags = { Name = "${local.name}-private-app" }
}

resource "aws_route_table_association" "private_app" {
  subnet_id      = aws_subnet.private_app.id
  route_table_id = aws_route_table.private_app.id
}

# Isolated route table for RDS: local VPC routing only (no IGW, no NAT Gateway).
resource "aws_route_table" "private_data" {
  vpc_id = aws_vpc.workspace.id
  tags   = { Name = "${local.name}-private-data" }
}

resource "aws_route_table_association" "private_data_a" {
  subnet_id      = aws_subnet.private_data_a.id
  route_table_id = aws_route_table.private_data.id
}

resource "aws_route_table_association" "private_data_b" {
  subnet_id      = aws_subnet.private_data_b.id
  route_table_id = aws_route_table.private_data.id
}

# Free Gateway VPC Endpoint keeps the S3 bundle download inside the AWS network (zero NAT data fees).
resource "aws_vpc_endpoint" "s3" {
  vpc_id            = aws_vpc.workspace.id
  service_name      = "com.amazonaws.${local.region}.s3"
  vpc_endpoint_type = "Gateway"
  route_table_ids   = [aws_route_table.private_app.id]
  tags              = { Name = "${local.name}-s3-endpoint" }
}

resource "aws_security_group" "rds" {
  name        = "${local.name}-rds"
  description = "Private RDS PostgreSQL 17 + pgvector. Allows TCP 5432 only from the FiSco app security group."
  vpc_id      = aws_vpc.workspace.id
  egress      = []
  tags        = { Name = "${local.name}-rds" }
}

resource "aws_security_group" "workspace" {
  name        = "${local.name}-app"
  description = "Private FiSco EC2 host. Accepts TCP 18765 only from ALB SG; outbound 80/443 via NAT/S3 endpoint and 5432 to RDS."
  vpc_id      = aws_vpc.workspace.id

  dynamic "egress" {
    for_each = [80, 443]
    content {
      from_port   = egress.value
      to_port     = egress.value
      protocol    = "tcp"
      cidr_blocks = ["0.0.0.0/0"]
    }
  }

  egress {
    description     = "PostgreSQL TLS traffic to private RDS instance"
    from_port       = 5432
    to_port         = 5432
    protocol        = "tcp"
    security_groups = [aws_security_group.rds.id]
  }

  tags = { Name = "${local.name}-app" }
}

resource "aws_security_group" "alb" {
  name        = "${local.name}-alb"
  description = "Application Load Balancer accepting HTTP only from AWS CloudFront origin-facing IPs."
  vpc_id      = aws_vpc.workspace.id

  ingress {
    description     = "Allow origin traffic only from CloudFront managed prefix list"
    from_port       = 80
    to_port         = 80
    protocol        = "tcp"
    prefix_list_ids = [data.aws_ec2_managed_prefix_list.cloudfront.id]
  }

  egress {
    description     = "Forward requests to FiSco EC2 workspace in private subnet"
    from_port       = 18765
    to_port         = 18765
    protocol        = "tcp"
    security_groups = [aws_security_group.workspace.id]
  }

  tags = { Name = "${local.name}-alb" }
}

resource "aws_vpc_security_group_ingress_rule" "workspace_from_alb" {
  security_group_id            = aws_security_group.workspace.id
  referenced_security_group_id = aws_security_group.alb.id
  ip_protocol                  = "tcp"
  from_port                    = 18765
  to_port                      = 18765
  description                  = "Allow HTTP 18765 only from the FiSco ALB security group"
}

resource "aws_vpc_security_group_ingress_rule" "rds_from_workspace" {
  security_group_id            = aws_security_group.rds.id
  referenced_security_group_id = aws_security_group.workspace.id
  ip_protocol                  = "tcp"
  from_port                    = 5432
  to_port                      = 5432
  description                  = "Allow PostgreSQL 5432 only from the FiSco EC2 security group"
}
