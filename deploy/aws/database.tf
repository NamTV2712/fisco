# Private Data Tier: Amazon RDS for PostgreSQL 17 with native pgvector in isolated private data subnets.

resource "aws_db_subnet_group" "postgres" {
  name        = "${local.name}-private-data"
  description = "Isolated private data subnets for FiSco RDS PostgreSQL 17"
  subnet_ids  = [aws_subnet.private_data_a.id, aws_subnet.private_data_b.id]
  tags        = { Name = "${local.name}-private-data" }
}

resource "aws_cloudwatch_log_group" "rds_postgres" {
  name              = "/aws/rds/instance/${local.name}-postgres/postgresql"
  retention_in_days = 7
  tags              = { Name = "${local.name}-rds-logs" }
}

resource "aws_db_instance" "postgres" {
  identifier                      = "${local.name}-postgres"
  engine                          = "postgres"
  engine_version                  = "17.12"
  instance_class                  = "db.t4g.micro"
  allocated_storage               = 20
  storage_type                    = "gp3"
  storage_encrypted               = true
  db_name                         = "filingscope"
  username                        = "filingscope"
  manage_master_user_password     = true
  db_subnet_group_name            = aws_db_subnet_group.postgres.name
  vpc_security_group_ids          = [aws_security_group.rds.id]
  publicly_accessible             = false
  multi_az                        = false
  backup_retention_period         = 0
  skip_final_snapshot             = true
  deletion_protection             = false
  apply_immediately               = true
  auto_minor_version_upgrade      = true
  enabled_cloudwatch_logs_exports = ["postgresql"]
  tags                            = { Name = "${local.name}-postgres" }

  depends_on = [
    aws_cloudwatch_log_group.rds_postgres,
    aws_route_table_association.private_data_a,
    aws_route_table_association.private_data_b,
  ]
}
