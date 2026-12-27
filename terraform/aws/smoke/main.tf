# Standalone validation root. Never registered as a player challenge.
terraform {
  required_version = ">= 1.10, < 2.0"
  backend "local" {}
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "= 6.71.0"
    }
  }
}
variable "account" { type = string }
variable "region" { type = string }
variable "name" {
  type = string
  validation {
    condition     = can(regex("^ci-smoke-[0-9a-f]{16}$", var.name))
    error_message = "Use a fresh validation name."
  }
}
variable "ami" { type = string }
variable "subnet" { type = string }

provider "aws" {
  region              = var.region
  allowed_account_ids = [var.account]
  default_tags {
    tags = { CloudInstancerSmoke = var.name }
  }
}

data "aws_subnet" "test" { id = var.subnet }

resource "aws_security_group" "isolated" {
  name    = var.name
  vpc_id  = data.aws_subnet.test.vpc_id
  ingress = []
  egress  = []
}

resource "aws_iam_role" "test" {
  name = var.name
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "ec2.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_instance_profile" "test" {
  name = var.name
  role = aws_iam_role.test.name
}

resource "aws_instance" "test" {
  ami                         = var.ami
  instance_type               = "t3.nano"
  subnet_id                   = var.subnet
  vpc_security_group_ids      = [aws_security_group.isolated.id]
  associate_public_ip_address = false
  iam_instance_profile        = aws_iam_instance_profile.test.name
  metadata_options {
    http_endpoint               = "enabled"
    http_tokens                 = "required"
    http_put_response_hop_limit = 1
  }
  credit_specification { cpu_credits = "standard" }
  root_block_device {
    volume_type           = "gp3"
    encrypted             = true
    delete_on_termination = true
    tags                  = { CloudInstancerSmoke = var.name }
  }
  instance_initiated_shutdown_behavior = "terminate"
  # Backstop if the operator loses connectivity after launch.
  user_data = "#!/bin/sh\nshutdown -P +15\n"
  tags      = { Name = var.name }
}

output "instance_id" { value = aws_instance.test.id }
output "profile_arn" { value = aws_iam_instance_profile.test.arn }
