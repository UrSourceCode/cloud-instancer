terraform {
  required_version = ">= 1.10, < 2.0"
  backend "oss" {
    encrypt = true
    acl     = "private"
  }
  required_providers {
    alicloud = {
      source  = "aliyun/alicloud"
      version = "= 1.293.0"
    }
  }
}

variable "account" { type = string }
variable "region" { type = string }
variable "puzzle_bucket" { type = string }
variable "generation" {
  type = string
  validation {
    condition     = can(regex("^[0-9a-f]{32}$", var.generation))
    error_message = "Expected a generation ID."
  }
}

provider "alicloud" {
  region = var.region
}

data "alicloud_account" "worker" {}

resource "alicloud_oss_bucket_object" "parcel" {
  bucket        = var.puzzle_bucket
  key           = "parcels/${var.generation}.txt"
  source        = "parcel.txt"
  acl           = "private"
  content_type  = "text/plain"
  cache_control = "no-store"

  lifecycle {
    precondition {
      condition     = data.alicloud_account.worker.id == var.account
      error_message = "The provider is using an unexpected Alibaba Cloud account."
    }
  }
}
