# Optional, operator-managed event infrastructure. Never use this as a team root.
terraform {
  required_version = ">= 1.10, < 2.0"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "= 6.71.0"
    }
  }
}

variable "account" { type = string }
variable "region" { type = string }
variable "bucket" { type = string }
variable "name" {
  type    = string
  default = "instancer-sum"
}

provider "aws" {
  region              = var.region
  allowed_account_ids = [var.account]
}

resource "aws_s3_bucket" "state" {
  bucket = var.bucket
  lifecycle {
    prevent_destroy = true
  }
}

resource "aws_s3_bucket_public_access_block" "state" {
  bucket                  = aws_s3_bucket.state.id
  block_public_acls       = true
  ignore_public_acls      = true
  block_public_policy     = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_versioning" "state" {
  bucket = aws_s3_bucket.state.id
  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_cloudwatch_log_group" "puzzle" {
  name              = "/instancer/${var.name}"
  retention_in_days = 7
}

resource "aws_iam_role" "puzzle" {
  name = var.name
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Action    = "sts:AssumeRole"
      Effect    = "Allow"
      Principal = { Service = "lambda.amazonaws.com" }
    }]
  })
}

resource "aws_iam_role_policy" "logging" {
  role = aws_iam_role.puzzle.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Action   = ["logs:CreateLogStream", "logs:PutLogEvents"]
      Effect   = "Allow"
      Resource = "${aws_cloudwatch_log_group.puzzle.arn}:*"
    }]
  })
}

output "role_arn" { value = aws_iam_role.puzzle.arn }
output "log_group" { value = aws_cloudwatch_log_group.puzzle.name }
output "bucket" { value = aws_s3_bucket.state.id }
