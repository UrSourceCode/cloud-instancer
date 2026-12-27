#!/usr/bin/env bash
# Run against disposable copies. No remote backend initialization or live apply.
set -euo pipefail
cd "$(dirname "$0")/.."
export CHECKPOINT_DISABLE=1 TF_IN_AUTOMATION=1 TF_INPUT=0
unset TF_DATA_DIR TF_WORKSPACE TF_CLI_ARGS TF_CLI_ARGS_init TF_CLI_ARGS_test TF_CLI_ARGS_validate
terraform fmt -recursive -check -diff terraform
terraform fmt -recursive -check -diff examples/starter/terraform
scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT

check_root() {
  local root=$1 backend=${2:-} work
  work=$(mktemp -d "$scratch/root.XXXXXX")
  cp "$root"/*.tf "$work/"
  if [[ "$root" != examples/starter/terraform ]]; then
    cp "$root/.terraform.lock.hcl" "$work/"
    # A read-only init can verify the archive with zh hashes but cannot add
    # the h1 hash needed to validate the extracted provider on the worker.
    if ! grep -q '"h1:' "$work/.terraform.lock.hcl"; then
      printf 'Missing package hash in %s. Review the generated lock changes below.\n' "$root"
      terraform -chdir="$work" providers lock -platform=linux_amd64
      diff -u "$root/.terraform.lock.hcl" "$work/.terraform.lock.hcl" || true
      return 1
    fi
  fi
  if [[ -n "$backend" ]]; then
    cp "$root/$backend.tf.template" "$work/backend.tf"
    terraform fmt -check -diff "$work/backend.tf"
  fi
  if [[ -d "$root/tests" ]]; then
    mkdir "$work/tests"
    cp "$root"/tests/*.tftest.hcl "$work/tests/"
  fi
  printf 'Validating %s %s\n' "$root" "$backend"
  terraform -chdir="$work" init -backend=false -lockfile=readonly -input=false
  terraform -chdir="$work" validate
  if [[ -d "$work/tests" ]]; then
    terraform -chdir="$work" test
  fi
}

check_root examples/starter/terraform
for root in terraform/aws/* terraform/alibaba/*; do
  if [[ -d "$root" ]]; then
    check_root "$root"
  fi
done
for backend in aws alibaba; do
  check_root terraform/kubernetes/team-workload "$backend"
done
