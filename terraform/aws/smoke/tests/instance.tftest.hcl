mock_provider "aws" {
  mock_data "aws_subnet" {
    defaults = {
      vpc_id = "vpc-0123456789abcdef0"
    }
  }
}

variables {
  account = "123456789012"
  name    = "ci-smoke-0123456789abcdef"
  region  = "ap-southeast-1"
  subnet  = "subnet-0123456789abcdef0"
  ami     = "ami-0123456789abcdef0"
}

run "private_nano" {
  command = plan

  assert {
    condition = (
      aws_instance.test.instance_type == "t3.nano" &&
      !aws_instance.test.associate_public_ip_address &&
      aws_instance.test.metadata_options[0].http_tokens == "required" &&
      length(aws_security_group.isolated.ingress) == 0 &&
      length(aws_security_group.isolated.egress) == 0
    )
    error_message = "Use a private nano instance with IMDSv2 and an isolated security group."
  }
  assert {
    condition = (
      aws_instance.test.iam_instance_profile == var.name &&
      aws_iam_instance_profile.test.role == var.name &&
      aws_instance.test.root_block_device[0].encrypted &&
      aws_instance.test.root_block_device[0].delete_on_termination &&
      aws_instance.test.instance_initiated_shutdown_behavior == "terminate"
    )
    error_message = "Check the IAM profile, encrypted volume and termination settings."
  }
}
