"""One event and runtime, with explicitly selected CTFd and/or rCTF routes."""

import os
from pathlib import Path

from instancer import EventConfig, Service
from instancer.adapters import ctfd, rctf, service_token
from instancer.provisioning.alibaba import AlibabaDriver
from instancer.provisioning.aws import AWSDriver
from instancer.provisioning.kubernetes import KubernetesChallenge
from instancer.provisioning.parcel_challenge import ParcelChallenge
from instancer.provisioning.sum_challenge import SumChallenge
from instancer.provisioning.terraform import TerraformExecutor


def build():
    root = Path(__file__).resolve().parents[2]
    mode = os.environ["INSTANCER_DRIVER"]
    driver = None
    if mode in ("aws", "alibaba"):
        catalog = {("mirror", "v1"): KubernetesChallenge(root / "terraform/kubernetes/team-workload", mode)}
        if mode == "aws":
            catalog["sum", "v1.0.0"] = SumChallenge(root / "terraform/aws/sum")
            driver = AWSDriver(catalog)
        else:
            catalog["parcel", "v1"] = ParcelChallenge(root / "terraform/alibaba/parcel")
            driver = AlibabaDriver(catalog)
    elif mode != "offline":
        raise ValueError("unknown driver")
    paths = os.environ["INSTANCER_CHALLENGES"].split(os.pathsep)
    config = EventConfig.load(os.environ["INSTANCER_EVENT"], *paths, driver=driver)
    platforms = set(os.environ.get("INSTANCER_PLATFORMS", "ctfd").split(","))
    if not platforms <= {"ctfd", "rctf"} or not platforms <= config.auth_refs.keys():
        raise ValueError("select only configured platforms")
    credentials = {config.auth_refs[p]: os.environ[f"INSTANCER_{p.upper()}_TOKEN"] for p in platforms}
    for platform in platforms:
        service_token(config, credentials, platform)
    executor = TerraformExecutor(driver) if driver else None
    service = Service(os.environ["INSTANCER_RUNTIME"], config, executor=executor)
    try:
        app = ctfd.create_app(service, credentials) if "ctfd" in platforms else None
        if "rctf" in platforms:
            app = rctf.create_app(service, credentials, app=app)
    except BaseException:
        service.close()
        raise
    app.extensions["instancer"] = service
    return app
