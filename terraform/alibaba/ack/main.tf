# Operator root. Supply preconfigured networking, ACK service roles and a node key pair.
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
variable "name" { type = string }
variable "kubernetes_version" { type = string }
variable "node_vswitch_ids" { type = list(string) }
variable "pod_vswitch_ids" { type = list(string) }
variable "service_cidr" { type = string }
variable "instance_types" { type = list(string) }
variable "key_name" { type = string }

provider "alicloud" { region = var.region }
data "alicloud_account" "operator" {}
resource "alicloud_cs_managed_kubernetes" "event" {
  name                 = var.name
  version              = var.kubernetes_version
  cluster_spec         = "ack.pro.small"
  vswitch_ids          = var.node_vswitch_ids
  pod_vswitch_ids      = var.pod_vswitch_ids
  service_cidr         = var.service_cidr
  new_nat_gateway      = false
  slb_internet_enabled = false
  deletion_protection  = true
  addons {
    name   = "terway-eniip"
    config = jsonencode({ NetworkPolicy = "true" })
  }
  lifecycle {
    prevent_destroy = true
    precondition {
      condition     = data.alicloud_account.operator.id == var.account
      error_message = "Unexpected operator account."
    }
  }
}
resource "alicloud_cs_kubernetes_node_pool" "event" {
  node_pool_name       = "event"
  cluster_id           = alicloud_cs_managed_kubernetes.event.id
  vswitch_ids          = var.node_vswitch_ids
  instance_types       = var.instance_types
  desired_size         = 2
  system_disk_category = "cloud_essd"
  system_disk_size     = 120
  key_name             = var.key_name
}
output "cluster_id" { value = alicloud_cs_managed_kubernetes.event.id }
