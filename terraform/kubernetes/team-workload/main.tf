terraform {
  required_version = ">= 1.10, < 2.0"
  required_providers {
    kubernetes = {
      source  = "hashicorp/kubernetes"
      version = "= 2.38.0"
    }
  }
}

# The driver stages exactly one backend and verifies the account and cluster.
variable "account" { type = string }
variable "region" { type = string }
variable "generation" {
  type = string
  validation {
    condition     = can(regex("^[0-9a-f]{32}$", var.generation))
    error_message = "Expected a generation ID."
  }
}
variable "kubeconfig" { type = string }
variable "context" { type = string }
variable "cluster_uid" { type = string }
variable "domain" { type = string }
variable "image" { type = string }
variable "ingress_class" { type = string }
variable "ingress_namespace" { type = string }

provider "kubernetes" {
  config_path    = var.kubeconfig
  config_context = var.context
}

locals {
  name   = "ctf-${var.generation}"
  labels = { "instancer-generation" = var.generation }
  host   = "${local.name}.${var.domain}"
}

data "kubernetes_namespace_v1" "identity" {
  metadata { name = "kube-system" }
}

resource "kubernetes_namespace_v1" "team" {
  metadata {
    name   = local.name
    labels = merge(local.labels, { "pod-security.kubernetes.io/enforce" = "restricted" })
  }
  lifecycle {
    precondition {
      condition     = data.kubernetes_namespace_v1.identity.metadata[0].uid == var.cluster_uid
      error_message = "Unexpected Kubernetes cluster."
    }
  }
}

resource "kubernetes_resource_quota_v1" "team" {
  metadata {
    name      = "team"
    namespace = kubernetes_namespace_v1.team.metadata[0].name
    labels    = local.labels
  }
  spec {
    hard = {
      pods                     = "2"
      "requests.cpu"           = "500m"
      "requests.memory"        = "256Mi"
      "limits.cpu"             = "1"
      "limits.memory"          = "512Mi"
      "services.loadbalancers" = "0"
      "services.nodeports"     = "0"
    }
  }
}

resource "kubernetes_network_policy_v1" "team" {
  metadata {
    name      = "team"
    namespace = kubernetes_namespace_v1.team.metadata[0].name
    labels    = local.labels
  }
  spec {
    pod_selector {}
    policy_types = ["Ingress", "Egress"]
    ingress {
      from {
        namespace_selector {
          match_labels = { "kubernetes.io/metadata.name" = var.ingress_namespace }
        }
      }
      ports {
        port     = "8080"
        protocol = "TCP"
      }
    }
  }
}

resource "kubernetes_deployment_v1" "team" {
  depends_on = [kubernetes_network_policy_v1.team, kubernetes_resource_quota_v1.team]
  # The setup phase supplies the mounted Secret after apply.
  wait_for_rollout = false
  metadata {
    name      = "team"
    namespace = kubernetes_namespace_v1.team.metadata[0].name
    labels    = local.labels
  }
  spec {
    replicas = 1
    selector { match_labels = local.labels }
    template {
      metadata { labels = local.labels }
      spec {
        automount_service_account_token = false
        security_context {
          run_as_non_root = true
          run_as_user     = 10001
          run_as_group    = 10001
          fs_group        = 10001
          seccomp_profile { type = "RuntimeDefault" }
        }
        container {
          name  = "puzzle"
          image = var.image
          env {
            name  = "GENERATION"
            value = var.generation
          }
          port { container_port = 8080 }
          resources {
            requests = { cpu = "50m", memory = "64Mi" }
            limits   = { cpu = "250m", memory = "128Mi" }
          }
          security_context {
            allow_privilege_escalation = false
            read_only_root_filesystem  = true
            capabilities { drop = ["ALL"] }
          }
          volume_mount {
            mount_path = "/run/ctf"
            name       = "flag"
            read_only  = true
          }
          readiness_probe {
            http_get {
              path = "/health"
              port = 8080
            }
          }
        }
        volume {
          name = "flag"
          secret { secret_name = "team-flag" }
        }
      }
    }
  }
}

resource "kubernetes_service_v1" "team" {
  metadata {
    name      = "team"
    namespace = kubernetes_namespace_v1.team.metadata[0].name
    labels    = local.labels
  }
  spec {
    selector = local.labels
    type     = "ClusterIP"
    port {
      port        = 80
      target_port = 8080
    }
  }
}

resource "kubernetes_ingress_v1" "team" {
  metadata {
    name      = "team"
    namespace = kubernetes_namespace_v1.team.metadata[0].name
    labels    = local.labels
  }
  spec {
    ingress_class_name = var.ingress_class
    tls { hosts = [local.host] }
    rule {
      host = local.host
      http {
        path {
          path      = "/"
          path_type = "Prefix"
          backend {
            service {
              name = kubernetes_service_v1.team.metadata[0].name
              port { number = 80 }
            }
          }
        }
      }
    }
  }
}

output "public_web" {
  value = { host = local.host, port = 443 }
}
