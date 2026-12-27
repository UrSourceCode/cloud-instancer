terraform {
  required_version = ">= 1.10, < 2.0"
  backend "s3" {
    encrypt      = true
    use_lockfile = true
  }
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "= 6.71.0"
    }
  }
}

variable "account" { type = string }
variable "region" { type = string }
variable "generation" {
  type = string
  validation {
    condition     = can(regex("^[0-9a-f]{32}$", var.generation))
    error_message = "Expected a 32-character generation."
  }
}
variable "role_arn" { type = string }
variable "log_group" { type = string }
variable "greeting" { type = string }

provider "aws" {
  region              = var.region
  allowed_account_ids = [var.account]
}

resource "aws_lambda_function" "puzzle" {
  function_name = "instancer-${var.generation}"
  role          = var.role_arn
  filename      = "puzzle.zip"
  handler       = "puzzle.handler"
  runtime       = "python3.12"
  timeout       = 3

  logging_config {
    log_format = "Text"
    log_group  = var.log_group
  }

  environment {
    variables = {
      GREETING = var.greeting
    }
  }

  tags = {
    InstancerGeneration = var.generation
  }
}

resource "aws_lambda_function_url" "web" {
  function_name      = aws_lambda_function.puzzle.function_name
  authorization_type = "NONE"
}

output "public_web" {
  value = {
    host = trimsuffix(trimprefix(aws_lambda_function_url.web.function_url, "https://"), "/")
    port = 443
  }
}
