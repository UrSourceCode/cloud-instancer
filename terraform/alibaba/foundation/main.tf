# Optional operator-managed shared infrastructure. Use a separate state store.
terraform {
  required_version = ">= 1.10, < 2.0"
  required_providers {
    alicloud = {
      source  = "aliyun/alicloud"
      version = "= 1.293.0"
    }
  }
}

variable "account" { type = string }
variable "region" { type = string }
variable "state_bucket" { type = string }
variable "puzzle_bucket" { type = string }
variable "lock_instance" { type = string }
variable "lock_table" {
  type    = string
  default = "instancer_locks"
}

provider "alicloud" {
  region = var.region
}

data "alicloud_account" "worker" {
  lifecycle {
    postcondition {
      condition     = self.id == var.account
      error_message = "Unexpected foundation account."
    }
    postcondition {
      condition     = var.state_bucket != var.puzzle_bucket
      error_message = "State and parcels need distinct buckets."
    }
  }
}

resource "alicloud_oss_bucket" "state" {
  depends_on    = [data.alicloud_account.worker]
  bucket        = var.state_bucket
  force_destroy = false
  versioning {
    status = "Enabled"
  }
  lifecycle {
    prevent_destroy = true
  }
}

resource "alicloud_oss_bucket" "puzzles" {
  depends_on    = [data.alicloud_account.worker]
  bucket        = var.puzzle_bucket
  force_destroy = false
}

resource "alicloud_ots_instance" "locks" {
  depends_on  = [data.alicloud_account.worker]
  name        = var.lock_instance
  description = "Terraform locks"
  lifecycle {
    prevent_destroy = true
  }
}

resource "alicloud_ots_table" "locks" {
  instance_name = alicloud_ots_instance.locks.name
  table_name    = var.lock_table
  time_to_live  = -1
  max_version   = 1
  primary_key {
    name = "LockID"
    type = "String"
  }
  lifecycle {
    prevent_destroy = true
  }
}

output "state_bucket" { value = alicloud_oss_bucket.state.bucket }
output "puzzle_bucket" { value = alicloud_oss_bucket.puzzles.bucket }
output "tablestore_table" { value = alicloud_ots_table.locks.table_name }
output "tablestore_endpoint" {
  value = "https://${alicloud_ots_instance.locks.name}.${var.region}.ots.aliyuncs.com"
}
