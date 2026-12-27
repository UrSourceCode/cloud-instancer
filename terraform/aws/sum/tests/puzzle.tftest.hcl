mock_provider "aws" {
  mock_resource "aws_lambda_function_url" {
    defaults = {
      function_url = "https://demo.lambda-url.ap-southeast-1.on.aws/"
    }
  }
}

variables {
  generation = "1234567890abcdef1234567890abcdef"
  account    = "123456789012"
  region     = "ap-southeast-1"
  role_arn   = "arn:aws:iam::123456789012:role/instancer-sum"
  log_group  = "/instancer/instancer-sum"
  greeting   = "Hello"
}

run "isolated_endpoint" {
  command = apply

  assert {
    condition     = aws_lambda_function.puzzle.function_name == "instancer-${var.generation}"
    error_message = "Unexpected function name"
  }
  assert {
    condition     = output.public_web.host == "demo.lambda-url.ap-southeast-1.on.aws" && output.public_web.port == 443
    error_message = "Expected an HTTPS endpoint"
  }
}
