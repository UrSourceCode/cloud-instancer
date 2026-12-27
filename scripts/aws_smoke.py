"""Opt-in EC2 and IAM check. Uses an isolated local Terraform state for one run."""

import argparse
import json
import os
import secrets
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def progress(message):
    try:
        print(message, flush=True)
    except OSError:
        # A closed terminal must not prevent the destroy command from running.
        pass


class Smoke:
    def __init__(self, profile, region, plugin_dir=None):
        self.env = {
            "PATH": os.environ["PATH"], "HOME": str(Path.home()), "AWS_PROFILE": profile,
            "AWS_REGION": region, "AWS_DEFAULT_REGION": region, "AWS_PAGER": "",
            "AWS_EC2_METADATA_DISABLED": "true", "AWS_IGNORE_CONFIGURED_ENDPOINT_URLS": "true",
            "TF_INPUT": "0", "TF_IN_AUTOMATION": "1", "CHECKPOINT_DISABLE": "1",
            "TF_CLI_CONFIG_FILE": os.devnull,
        }
        self.name = "ci-smoke-" + secrets.token_hex(8)
        self.work = ROOT / "runtime" / self.name
        self.plugin_dir = Path(plugin_dir).expanduser().resolve() if plugin_dir else None
        self.interfaces = set()
        self.volumes = set()

    def verified(self, message):
        progress(message)
        try:
            with (self.work / "checks.log").open("a", encoding="utf-8") as checks:
                checks.write(message + "\n")
        except OSError:
            progress("Could not save the check result. Keep the terminal output for verification.")

    def aws(self, *args, missing_iam=False):
        result = subprocess.run(["aws", *args, "--output", "json", "--cli-connect-timeout", "5",
                                 "--cli-read-timeout", "15"], env=self.env,
                                capture_output=True, text=True, timeout=90)
        if result.returncode:
            if missing_iam and "(NoSuchEntity)" in result.stderr:
                return None
            if "Could not connect to the endpoint URL" in result.stderr:
                raise RuntimeError(f"AWS {args[0]} endpoint unreachable")
            raise RuntimeError(f"AWS {args[0]} {args[1]} failed")
        return json.loads(result.stdout)

    def tf(self, *args):
        cmd = ["terraform", *args, "-no-color"]
        with (self.work / "terraform.log").open("ab") as log:
            if args[0] == "output":
                result = subprocess.run(cmd, cwd=self.work, env=self.env, stdout=subprocess.PIPE, stderr=log)
                if result.returncode:
                    raise RuntimeError("Terraform output failed")
                return result.stdout
            stage = f"Terraform {args[0]}"
            if args[0] == "init":
                stage += " (installing the AWS provider)"
            progress(f"{stage} started. Private log in {self.work / 'terraform.log'}")
            started = time.monotonic()
            with subprocess.Popen(cmd, cwd=self.work, env=self.env, stdout=log, stderr=log) as process:
                while True:
                    try:
                        code = process.wait(timeout=15)
                        break
                    except subprocess.TimeoutExpired:
                        progress(f"{stage} still running after {int(time.monotonic() - started)}s.")
            if code:
                if b"no space left on device" in (self.work / "terraform.log").read_bytes().lower():
                    raise RuntimeError(f"{stage} failed due to insufficient disk space. "
                                       "For installation, use --plugin-dir with an unpacked provider mirror")
                raise RuntimeError(f"Terraform {args[0]} failed")
            progress(f"{stage} completed.")

    def validate(self):
        outputs = json.loads(self.tf("output", "-json"))
        instance = outputs["instance_id"]["value"]
        profile = outputs["profile_arn"]["value"]
        item = self.aws("ec2", "describe-instances", "--instance-ids",
                        instance)["Reservations"][0]["Instances"][0]
        # The primary interface need not inherit the instance tags.
        self.interfaces.update(n["NetworkInterfaceId"] for n in item["NetworkInterfaces"])
        self.volumes.update(b["Ebs"]["VolumeId"] for b in item["BlockDeviceMappings"])
        if len(self.interfaces) != 1 or len(self.volumes) != 1:
            raise RuntimeError("Expected one network interface and one root volume")
        deadline = time.monotonic() + 420
        while True:
            statuses = self.aws("ec2", "describe-instance-status", "--instance-ids",
                                instance)["InstanceStatuses"]
            status = statuses[0] if statuses else {}
            instance_health = status.get("InstanceStatus", {}).get("Status", "pending")
            system_health = status.get("SystemStatus", {}).get("Status", "pending")
            if instance_health == system_health == "ok":
                break
            progress(f"Waiting for EC2 health checks (instance {instance_health}, system {system_health}).")
            if time.monotonic() >= deadline:
                raise RuntimeError("EC2 did not pass both health checks in time")
            time.sleep(10)
        item = self.aws("ec2", "describe-instances", "--instance-ids",
                        instance)["Reservations"][0]["Instances"][0]
        actual = self.aws("iam", "get-instance-profile", "--instance-profile-name",
                          self.name)["InstanceProfile"]
        disks = self.aws("ec2", "describe-volumes", "--volume-ids", *self.volumes)["Volumes"]
        if (item["State"]["Name"] != "running" or item["InstanceType"] != "t3.nano"
                or item.get("PublicIpAddress") or item["MetadataOptions"]["HttpTokens"] != "required"
                or not item["BlockDeviceMappings"][0]["Ebs"]["DeleteOnTermination"]
                or len(disks) != 1 or not disks[0]["Encrypted"]
                or item["IamInstanceProfile"]["Arn"] != profile or actual["Arn"] != profile
                or [role["RoleName"] for role in actual["Roles"]] != [self.name]):
            raise RuntimeError("EC2 settings or attached IAM role did not match")
        self.verified("EC2 health, private address, IMDSv2 and IAM profile verified.")

    def absent(self):
        selector = "Name=tag:CloudInstancerSmoke,Values=" + self.name
        reservations = self.aws("ec2", "describe-instances", "--filters", selector)["Reservations"]
        if any(i["State"]["Name"] != "terminated" for r in reservations for i in r["Instances"]):
            return False
        for operation, field in (("describe-volumes", "Volumes"),
                                 ("describe-security-groups", "SecurityGroups"),
                                 ("describe-network-interfaces", "NetworkInterfaces")):
            if self.aws("ec2", operation, "--filters", selector)[field]:
                return False
        for ids, key, operation, field in (
            (self.interfaces, "network-interface-id", "describe-network-interfaces", "NetworkInterfaces"),
            (self.volumes, "volume-id", "describe-volumes", "Volumes"),
        ):
            if ids and self.aws("ec2", operation, "--filters",
                                f"Name={key},Values={','.join(sorted(ids))}")[field]:
                return False
        for action, option in (("get-instance-profile", "--instance-profile-name"),
                               ("get-role", "--role-name")):
            if self.aws("iam", action, option, self.name, missing_iam=True) is not None:
                return False
        return True

    def cleanup(self):
        self.tf("destroy", "-auto-approve", "-lock-timeout=30s")
        progress("Checking AWS for remaining resources.")
        deadline = time.monotonic() + 120
        while not self.absent():
            if time.monotonic() >= deadline:
                raise RuntimeError("AWS still reports resources for this test")
            time.sleep(5)
        self.verified("Destroy completed and AWS cleanup verified.")

    def run(self):
        init_args = ["init", "-lockfile=readonly"]
        if self.plugin_dir:
            if not self.plugin_dir.is_dir():
                raise RuntimeError("Terraform plugin directory does not exist")
            init_args.append(f"-plugin-dir={self.plugin_dir}")
            progress("Using a local provider directory with the pinned Terraform lock file.")
        progress(f"Checking AWS identity, default subnets and AMI in {self.env['AWS_REGION']}.")
        account = self.aws("sts", "get-caller-identity")["Account"]
        subnets = self.aws("ec2", "describe-subnets", "--filters",
                           "Name=default-for-az,Values=true", "Name=state,Values=available")["Subnets"]
        available = sorted(s["SubnetId"] for s in subnets if s["AvailableIpAddressCount"] > 0)
        if not available:
            raise RuntimeError("No available default subnet")
        ami = self.aws("ssm", "get-parameter", "--name",
                       "/aws/service/ami-amazon-linux-latest/al2023-ami-minimal-kernel-default-x86_64")
        variables = dict(name=self.name, account=account, region=self.env["AWS_REGION"],
                         subnet=available[0], ami=ami["Parameter"]["Value"])
        self.work.mkdir(mode=0o700, parents=True)
        for filename in ("main.tf", ".terraform.lock.hcl"):
            shutil.copyfile(ROOT / "terraform/aws/smoke" / filename, self.work / filename)
        (self.work / "run.auto.tfvars.json").write_text(json.dumps(variables))
        self.tf(*init_args)
        self.tf("validate")
        progress("Checking that the test name is unused in EC2 and IAM.")
        if not self.absent():
            raise RuntimeError("The test identifier is already in use")
        progress(f"Validating one t3.nano in {self.env['AWS_REGION']} under {self.name}.")
        try:
            self.tf("apply", "-auto-approve", "-lock-timeout=30s")
            self.validate()
        finally:
            self.cleanup()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", required=True, action="store_true", help="allow billable AWS resources")
    parser.add_argument("--region", required=True)
    parser.add_argument("--profile", default="default")
    parser.add_argument("--plugin-dir", type=Path, help="trusted local Terraform provider mirror root")
    args = parser.parse_args()
    os.umask(0o077)
    smoke = Smoke(args.profile, args.region, args.plugin_dir)
    try:
        smoke.run()
    except (OSError, RuntimeError, subprocess.SubprocessError, ValueError, LookupError) as error:
        print(f"Validation failed ({error}).", file=sys.stderr)
        if smoke.work.is_dir():
            print(f"Review private state and verify cleanup in {smoke.work}", file=sys.stderr)
        sys.exit(1)
