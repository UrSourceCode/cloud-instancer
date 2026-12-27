"""Run the reviewed starter against a temporary Terraform local backend."""

from pathlib import Path
from tempfile import TemporaryDirectory

from instancer import EventConfig, Service, State
from instancer.provisioning.modules import DirectoryModule, LocalTerraformDriver
from instancer.provisioning.terraform import TerraformExecutor


ROOT = Path(__file__).resolve().parent
DIGEST = "636f9bf70de873015f84f04689cc4dad1a71563c3b8a76be3db8cf13287a06af"


def main():
    driver = LocalTerraformDriver({("starter", "v1"): DirectoryModule(ROOT, DIGEST)})
    config = EventConfig.load(ROOT / "event.yaml", ROOT / "challenge.yaml", driver=driver)
    slot = config.resolve("rctf", "starter-web", "sample-team")
    flags = [{"provider": "flags/dynamic", "flag": "rctf{synthetic_example}"}]
    with TemporaryDirectory() as temp, Service(
        temp, config, executor=TerraformExecutor(driver), workers=0
    ) as service:
        generation = service.start(slot, flags).generation
        while service.orch.step():
            pass
        view = service.status(slot)
        if view.state != State.READY:
            raise RuntimeError(f"unexpected state: {view.state}")
        print(view.state, *(ep.url for ep in view.endpoints))
        print(view.instructions)
        print("Credential fields:", sorted(service.credentials(slot, generation)["values"]))
        service.stop(slot, generation)
        while service.orch.step():
            pass
        if service.status(slot).generation is not None:
            raise RuntimeError("cleanup incomplete")
        print("Released")


if __name__ == "__main__":
    main()
