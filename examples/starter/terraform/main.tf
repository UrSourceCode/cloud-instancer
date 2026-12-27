terraform {
  required_version = ">= 1.10, < 2.0"
  backend "local" {}
}

variable "generation" { type = string }
variable "greeting" { type = string }

resource "terraform_data" "example" {
  input = {
    generation = var.generation
    greeting   = var.greeting
  }
}

output "web" {
  value = {
    host = "web-${terraform_data.example.output.generation}.example.invalid"
    port = 443
  }
}

output "terminal" {
  value = {
    host = "tty-${terraform_data.example.output.generation}.example.invalid"
    port = 2222
  }
}
