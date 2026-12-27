# Shared Kubernetes on EKS and ACK

Use this model for ordinary, unprivileged web workloads. A shared control plane and nodes do not provide hard isolation. For teams with host access, privileged containers, cluster privileges or untrusted administrative workloads, choose dedicated environments. Review [Kubernetes multi-tenancy](https://kubernetes.io/docs/concepts/security/multi-tenancy/) and [EKS isolation](https://docs.aws.amazon.com/eks/latest/best-practices/tenant-isolation.html).

## Choose the shared infrastructure

Bring an existing cluster or provision one per event with a separate operator identity and separate Terraform state. Both optional roots create billable infrastructure and protect the cluster from accidental destruction. Neither is part of team cleanup.

| Cluster | Operator preparation | Runtime state and example |
| --- | --- | --- |
| [EKS](../terraform/aws/eks/main.tf) | Supply account, region, name, supported Kubernetes version, cluster and node role ARNs, Linux instance type and private subnet IDs in at least two availability zones. Provide outbound connectivity or private endpoints and node CNI permissions. Review the [VPC CNI policy settings](https://docs.aws.amazon.com/eks/latest/userguide/cni-network-policy.html) and system namespace traffic before using strict mode. | [S3 setup](aws.md) and [AWS bindings](../examples/kubernetes/aws/) |
| [ACK](../terraform/alibaba/ack/main.tf) | Activate ACK and prepare service roles, a VPC with egress, node and pod vSwitches, non-overlapping service CIDR, key pair, supported instance types and Kubernetes version. Supply account, name and region. The sample requests Terway with NetworkPolicy enabled. | [OSS and TableStore setup](alibaba.md) and [Alibaba bindings](../examples/kubernetes/alibaba/) |

1. The worker needs private API reachability, `kubectl` and an explicit trusted kubeconfig and context. Grant read access to the `kube-system` namespace metadata. Record its UID from `kubectl --kubeconfig FILE --context NAME get ns kube-system -o jsonpath='{.metadata.uid}'`. The driver checks this identity separately from the cloud account. Supply a credential plugin available on the worker PATH or a protected rotating credential.
2. Use a dedicated event cluster or enforce worker scope with admission controls. Restrict namespace creation and deletion to owned `ctf-<generation>` namespaces. Limit namespaced writes to the workload resource kinds and `team-flag` Secret. The worker needs get/create on this Secret. Block changes to shared resources, role bindings, other teams’ namespaces and policies by players. Enable encryption of Secrets at rest and restrict audit payloads.
3. Install a shared ingress controller with a default wildcard TLS certificate, wildcard DNS and HTTPS routing. Set `ingress_class` and `ingress_namespace` to match. The controller must route from its own namespace to pods on 8080. The policy denies pod egress. Test actual enforcement and cluster metadata isolation before admitting teams. Do not select a class that creates one external load balancer per Ingress.
4. Build the [mirror image](../examples/kubernetes/image/) from that directory and publish to an operator-controlled registry for the intended nodes. Configure node pull access and use the immutable image digest. Replace every placeholder in a private copy of the event and challenge files. Choose a separate DNS domain for workloads outside the platform cookie scope.

## Register the workload

From the repository root this example validates both configurations without contacting either cloud. Use one driver per running service. Additional modules for that cloud can share its catalog.

```python
from instancer import EventConfig
from instancer.provisioning.aws import AWSDriver
from instancer.provisioning.alibaba import AlibabaDriver
from instancer.provisioning.kubernetes import KubernetesChallenge
from instancer.provisioning.terraform import TerraformExecutor

for cloud, driver_class in [("aws", AWSDriver), ("alibaba", AlibabaDriver)]:
    module = KubernetesChallenge("terraform/kubernetes/team-workload", cloud)
    driver = driver_class({("mirror", "v1"): module})
    root = f"examples/kubernetes/{cloud}"
    config = EventConfig.load(f"{root}/event.yaml", f"{root}/challenge.yaml", driver=driver)
    executor = TerraformExecutor(driver)
    slot = config.resolve("ctfd", "42", "demo-team")
```

The [module](../src/instancer/provisioning/kubernetes.py) stages [one root](../terraform/kubernetes/team-workload/main.tf), the [locked provider](https://releases.hashicorp.com/terraform-provider-kubernetes/2.38.0/terraform-provider-kubernetes_2.38.0_SHA256SUMS) and the selected backend template as `backend.tf`. Use the executor to stage it. Never apply the bare directory directly. Changes to the bundle require a reviewed digest for each backend and a new revision.

Terraform creates one restricted namespace with a quota, network policy, Deployment, ClusterIP Service and Ingress. Setup creates a Secret from the CTFd-generated or rCTF-supplied flag file. The container reads `/run/ctf/flag` and returns `GENERATION` at `/health`. Instancer checks that exact response over HTTPS before publishing the URL. Treat the URL as private. The example serves anyone who knows it.

## Check and retire

Run `PYTHONPATH=src python3 -m unittest discover -s tests -p test_kubernetes.py` for simulated lifecycle tests. In a connected test environment, run `terraform init -backend=false -lockfile=readonly` and `terraform validate` in each operator root and the workload directory. Verify provider checksums before a live trial.

During an authorized trial, start two teams. Check distinct hosts, correct flags, denied cross-team traffic and blocked egress. Stop one team and let the other expire. Verify both namespaces disappear, including their Secrets, and the controller, cluster and backend survive. Review traffic and costs.

A cluster UID mismatch, foreign state ID, replaced namespace or surviving namespace blocks automatic release. Preserve the pinned workspace and inspect the original cluster, namespace UID, finalizers and state before retrying cleanup. Never repoint a runtime to a replacement cluster. Retire shared infrastructure separately after every lease is accounted for. Review deletion protection, worker access, retained state and external load balancers at event close.
