# Operator root. Supply existing private subnets and EKS service and node roles.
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
variable "name" { type = string }
variable "kubernetes_version" { type = string }
variable "cluster_role_arn" { type = string }
variable "node_role_arn" { type = string }
variable "private_subnet_ids" { type = set(string) }
variable "instance_type" { type = string }

provider "aws" {
  allowed_account_ids = [var.account]
  region              = var.region
}
resource "aws_eks_cluster" "event" {
  name     = var.name
  role_arn = var.cluster_role_arn
  version  = var.kubernetes_version
  vpc_config {
    subnet_ids              = var.private_subnet_ids
    endpoint_private_access = true
    endpoint_public_access  = false
  }
  access_config { authentication_mode = "API" }
  bootstrap_self_managed_addons = false
  lifecycle { prevent_destroy = true }
}
resource "aws_eks_addon" "cni" {
  cluster_name = aws_eks_cluster.event.name
  addon_name   = "vpc-cni"
  configuration_values = jsonencode({
    enableNetworkPolicy = "true"
    env                 = { NETWORK_POLICY_ENFORCING_MODE = "strict" }
  })
}
resource "aws_eks_addon" "proxy" {
  cluster_name = aws_eks_cluster.event.name
  addon_name   = "kube-proxy"
}
resource "aws_eks_node_group" "event" {
  depends_on      = [aws_eks_addon.cni, aws_eks_addon.proxy]
  cluster_name    = aws_eks_cluster.event.name
  node_group_name = "event"
  node_role_arn   = var.node_role_arn
  subnet_ids      = var.private_subnet_ids
  instance_types  = [var.instance_type]
  scaling_config {
    min_size     = 2
    desired_size = 2
    max_size     = 4
  }
}
resource "aws_eks_addon" "dns" {
  depends_on   = [aws_eks_node_group.event]
  cluster_name = aws_eks_cluster.event.name
  addon_name   = "coredns"
}
output "cluster_name" { value = aws_eks_cluster.event.name }
