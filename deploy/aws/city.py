"""Creates the whole city in AWS, and deletes it again.

python deploy/aws/city.py up --email you@example.com
python deploy/aws/city.py show
python deploy/aws/city.py down
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Final

HERE: Final = Path(__file__).resolve().parent
ROOT: Final = HERE.parents[1]
GENERATED: Final = ROOT / "deploy" / "kubernetes" / "aws"
TOOLS: Final = {
    "terraform": "winget install Hashicorp.Terraform",
    "aws": "winget install Amazon.AWSCLI",
    "docker": "Install Docker Desktop",
    "kubectl": "It comes with Docker Desktop",
}
CONTEXT: Final = "smart-traffic-aws"
PORT: Final = 8000


class DeployError(Exception):
    """Something that the person has to solve first."""


def main(arguments: Sequence[str] | None = None) -> int:
    """Run the chosen step."""
    parser = argparse.ArgumentParser(description="The city in AWS")
    steps = parser.add_subparsers(dest="step", required=True)
    up = steps.add_parser("up", help="create or update everything; this costs money")
    up.add_argument("--email", required=True, help="gets a warning about costs")
    steps.add_parser("show", help="open a way to the dashboard")
    steps.add_parser("down", help="delete everything, with all data")
    options = parser.parse_args(arguments)
    try:
        # Deleting must be possible even if Docker is broken.
        check_tools(["terraform", "aws"] if options.step == "down" else list(TOOLS))
        if options.step == "up":
            create(options.email)
        elif options.step == "show":
            show()
        else:
            delete()
    except DeployError as error:
        print(f"\n{error}", file=sys.stderr)
        return 1
    except subprocess.CalledProcessError as error:
        print(f"\nThis step failed: {' '.join(error.cmd[:3])} ...", file=sys.stderr)
        print("Nothing is deleted by itself. Try again, or run 'down'.", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print()
    return 0


def check_tools(needed: Sequence[str]) -> None:
    """Explain what is missing before anything is created."""
    missing = [f"  {tool}: {TOOLS[tool]}" for tool in needed if shutil.which(tool) is None]
    if missing:
        raise DeployError("These programs are missing:\n" + "\n".join(missing))
    if "docker" in needed and read(["docker", "info", "--format", "ok"], check=False) != "ok":
        raise DeployError("Docker does not run. Start Docker Desktop.")
    if not read(["aws", "sts", "get-caller-identity", "--query", "Arn"], check=False):
        raise DeployError("You are not signed in to AWS. Run: aws login")


def create(email: str) -> None:
    """Create the infrastructure, then the services in it."""
    with terraform_identity() as environment:
        terraform(["init", "-input=false"], environment)
        # Terraform shows everything it will create and waits for a "yes".
        terraform(["apply", f"-var=alert_email={email}"], environment)
        outputs = read_outputs(environment)
    image = push_image(outputs)
    write_overlay(outputs, image)
    connect(outputs)
    kubectl(["apply", "-k", str(GENERATED)])
    kubectl(["-n", "smart-traffic", "rollout", "status", "deployment", "--timeout=300s"])
    print("\nThe city runs. See it with:     python deploy/aws/city.py show")
    print("It costs money until you run:  python deploy/aws/city.py down")


def show() -> None:
    """Lead the dashboard to this computer. It has no address on the internet."""
    print(f"Open http://localhost:{PORT} (Ctrl+C stops)", flush=True)
    kubectl(["-n", "smart-traffic", "port-forward", "service/dashboard", f"{PORT}:80"])


def delete() -> None:
    """Delete everything that costs money."""
    with terraform_identity() as environment:
        # The address does not matter for deleting.
        terraform(["destroy", "-var=alert_email=nobody@example.com"], environment)
        left = read(["terraform", f"-chdir={HERE}", "state", "list"], environment=environment)
    if left:
        raise DeployError(f"These still exist:\n{left}")
    shutil.rmtree(GENERATED, ignore_errors=True)
    print("\nEverything is deleted.")


@contextmanager
def terraform_identity() -> Iterator[dict[str, str]]:
    """Let Terraform use the sign-in of "aws login".

    That sign-in is renewed every 15 minutes, and only the AWS program can do it. Terraform
    therefore gets a profile that asks the AWS program each time.
    """
    profile = os.environ.get("AWS_PROFILE", "default")
    if "AWS_ACCESS_KEY_ID" in os.environ:
        yield dict(os.environ)
        return
    usual = Path(os.environ.get("AWS_CONFIG_FILE", Path.home() / ".aws" / "config"))
    config = usual.read_text(encoding="utf-8") if usual.exists() else ""
    with tempfile.TemporaryDirectory() as directory:
        file = Path(directory) / "config"
        file.write_text(add_terraform_profile(config, profile), encoding="utf-8")
        yield os.environ | {"AWS_CONFIG_FILE": str(file), "AWS_PROFILE": "smart-traffic-terraform"}


def add_terraform_profile(config: str, profile: str) -> str:
    """Return the configuration with one more profile."""
    command = f"aws configure export-credentials --profile {profile} --format process"
    return f"{config}\n[profile smart-traffic-terraform]\ncredential_process = {command}\n"


def read_outputs(environment: Mapping[str, str]) -> dict[str, str]:
    """Return the addresses of what Terraform created."""
    text = read(["terraform", f"-chdir={HERE}", "output", "-json"], environment=environment)
    return {name: output["value"] or "" for name, output in json.loads(text).items()}


def push_image(outputs: Mapping[str, str]) -> str:
    """Build the image and upload it, unless it is there already."""
    run(["docker", "build", "--platform", "linux/amd64", "--tag", "smart-traffic:aws", str(ROOT)])
    digest = read(["docker", "image", "inspect", "--format", "{{.Id}}", "smart-traffic:aws"])
    image = f"{outputs['image']}:{digest.removeprefix('sha256:')[:16]}"
    region = outputs["region"]
    repository, tag = outputs["image"].partition("/")[2], image.rpartition(":")[2]
    found = read(
        f"aws ecr describe-images --region {region} --repository-name {repository} "
        f"--image-ids imageTag={tag} --query imageDetails[0].imageDigest".split(),
        check=False,
    )
    if not found:
        password = read(["aws", "ecr", "get-login-password", "--region", region])
        registry = outputs["image"].partition("/")[0]
        login = ["docker", "login", "--username", "AWS", "--password-stdin", registry]
        subprocess.run(login, input=password, text=True, check=True)
        run(["docker", "tag", "smart-traffic:aws", image])
        run(["docker", "push", image])
    return image


def write_overlay(outputs: Mapping[str, str], image: str) -> None:
    """Write the Kubernetes files. They hold the password, so git ignores them."""
    GENERATED.mkdir(exist_ok=True)
    for name, text in render_overlay(outputs, image).items():
        (GENERATED / name).write_text(text, encoding="utf-8")


def render_overlay(outputs: Mapping[str, str], image: str) -> dict[str, str]:
    """Return the files that connect the services to what Terraform created."""
    name, _, tag = image.rpartition(":")
    config = {
        "AWS_DEFAULT_REGION": outputs["region"],
        "SMART_TRAFFIC_QUEUE_URL": outputs["queue_url"],
        "SMART_TRAFFIC_REJECTED_QUEUE_URL": outputs["rejected_queue_url"],
        "SMART_TRAFFIC_RECORDING": outputs["recording"],
    }
    overlay = {
        "apiVersion": "kustomize.config.k8s.io/v1beta1",
        "kind": "Kustomization",
        "namespace": "smart-traffic",
        "resources": ["../base"],
        "images": [{"name": "smart-traffic", "newName": name, "newTag": tag}],
        "configMapGenerator": [{"name": "smart-traffic", "envs": ["config.env"]}],
        "secretGenerator": [{"name": "smart-traffic", "envs": ["secret.env"]}],
    }
    return {
        "kustomization.yaml": json.dumps(overlay, indent=2) + "\n",
        "config.env": "".join(f"{key}={value}\n" for key, value in config.items()),
        "secret.env": f"SMART_TRAFFIC_DATABASE_URL={outputs['database_url']}\n",
    }


def connect(outputs: Mapping[str, str]) -> None:
    """Teach kubectl where the cluster is."""
    region, cluster = outputs["region"], outputs["cluster"]
    run(f"aws eks update-kubeconfig --region {region} --name {cluster} --alias {CONTEXT}".split())


def terraform(arguments: Sequence[str], environment: Mapping[str, str]) -> None:
    """Run Terraform in this directory."""
    run(["terraform", f"-chdir={HERE}", *arguments], environment)


def kubectl(arguments: Sequence[str]) -> None:
    """Run kubectl on the cluster in AWS, whichever one is chosen on this computer."""
    run(["kubectl", "--context", CONTEXT, *arguments])


def run(command: Sequence[str], environment: Mapping[str, str] | None = None) -> None:
    """Run a program and show what it prints."""
    subprocess.run(command, check=True, env=environment)


def read(
    command: Sequence[str], *, check: bool = True, environment: Mapping[str, str] | None = None
) -> str:
    """Run a program and return what it prints, or nothing if it may fail and does."""
    result = subprocess.run(command, check=check, env=environment, capture_output=True, text=True)
    return result.stdout.strip() if result.returncode == 0 else ""


if __name__ == "__main__":
    sys.exit(main())
