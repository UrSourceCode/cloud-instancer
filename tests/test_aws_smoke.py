"""Exercise the live test's control flow without any network access."""

import json
import runpy
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
Smoke = runpy.run_path(str(ROOT / "scripts/aws_smoke.py"))["Smoke"]


class SmokeTests(unittest.TestCase):
    def setUp(self):
        self.smoke = Smoke("sample", "ap-southeast-1")
        self.smoke.work = Path(self.enterContext(tempfile.TemporaryDirectory())) / self.smoke.name
        self.smoke.tf = Mock()
        self.enterContext(patch("builtins.print"))

    def prepare(self):
        self.smoke.aws = Mock(side_effect=[
            {"Account": "123456789012"},
            {"Subnets": [{"SubnetId": "subnet-example", "AvailableIpAddressCount": 1}]},
            {"Parameter": {"Value": "ami-example"}},
        ])
        self.smoke.absent = Mock(side_effect=[True, True])

    def test_unreachable_sts_stops_before_creating_workspace(self):
        result = subprocess.CompletedProcess([], 1, stderr="Could not connect to the endpoint URL")
        with patch("subprocess.run", return_value=result), self.assertRaisesRegex(RuntimeError, "unreachable"):
            self.smoke.run()
        self.smoke.tf.assert_not_called()
        self.assertFalse(self.smoke.work.exists())

    def test_name_collision_cannot_trigger_destroy(self):
        self.prepare()
        self.smoke.absent.side_effect = [False]
        with self.assertRaisesRegex(RuntimeError, "in use"):
            self.smoke.run()
        self.assertEqual([call.args[0] for call in self.smoke.tf.call_args_list], ["init", "validate"])

    def test_partial_apply_still_destroys_and_checks_aws(self):
        self.prepare()
        self.smoke.tf.side_effect = [None, None, RuntimeError("partial apply"), None]
        with self.assertRaisesRegex(RuntimeError, "partial apply"):
            self.smoke.run()
        self.assertEqual([call.args[0] for call in self.smoke.tf.call_args_list],
                         ["init", "validate", "apply", "destroy"])
        self.assertEqual(self.smoke.absent.call_count, 2)

    def test_failed_validation_still_destroys(self):
        self.prepare()
        self.smoke.validate = Mock(side_effect=RuntimeError("health check"))
        with self.assertRaisesRegex(RuntimeError, "health check"):
            self.smoke.run()
        self.assertEqual(self.smoke.tf.call_args.args[0], "destroy")
        self.assertEqual(self.smoke.absent.call_count, 2)

    def test_validate_tracks_devices_and_checks_profile(self):
        self.smoke.tf.return_value = json.dumps({
            "instance_id": {"value": "i-one"}, "profile_arn": {"value": "profile"},
        })
        item = {"State": {"Name": "running"}, "InstanceType": "t3.nano",
                "NetworkInterfaces": [{"NetworkInterfaceId": "eni-one"}],
                "BlockDeviceMappings": [{"Ebs": {"DeleteOnTermination": True, "VolumeId": "vol-one"}}],
                "MetadataOptions": {"HttpTokens": "required"}, "IamInstanceProfile": {"Arn": "profile"}}
        instances = {"Reservations": [{"Instances": [item]}]}
        status = {"InstanceStatuses": [{"InstanceStatus": {"Status": "ok"}, "SystemStatus": {"Status": "ok"}}]}
        for role in (self.smoke.name, "other"):
            self.smoke.aws = Mock(side_effect=[
                instances, status, instances,
                {"InstanceProfile": {"Arn": "profile", "Roles": [{"RoleName": role}]}},
                {"Volumes": [{"Encrypted": True}]},
            ])
            if role == self.smoke.name:
                self.smoke.validate()
            else:
                with self.assertRaisesRegex(RuntimeError, "IAM role"):
                    self.smoke.validate()
        self.assertEqual(self.smoke.interfaces, {"eni-one"})
        self.assertEqual(self.smoke.volumes, {"vol-one"})

    def test_surviving_untagged_interface_fails_cleanup(self):
        self.smoke.interfaces.add("eni-one")
        self.smoke.aws = Mock(side_effect=[
            {"Reservations": []}, {"Volumes": []}, {"SecurityGroups": []},
            {"NetworkInterfaces": []}, {"NetworkInterfaces": [{"NetworkInterfaceId": "eni-one"}]},
        ])
        with patch("time.monotonic", side_effect=[0, 121]), self.assertRaisesRegex(RuntimeError, "still reports"):
            self.smoke.cleanup()
        self.assertEqual(self.smoke.aws.call_args.args[-1], "Name=network-interface-id,Values=eni-one")

    def test_denied_iam_lookup_does_not_count_as_absence(self):
        results = [subprocess.CompletedProcess([], 1, stderr=f"error ({code})")
                   for code in ("NoSuchEntity", "AccessDenied")]
        with patch("subprocess.run", side_effect=results):
            self.assertIsNone(self.smoke.aws("iam", "get-role", missing_iam=True))
            with self.assertRaisesRegex(RuntimeError, "get-role failed"):
                self.smoke.aws("iam", "get-role", missing_iam=True)
