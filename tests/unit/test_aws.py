"""What can be checked about AWS without an account."""

import argparse
import importlib.util
import shutil
import subprocess
from pathlib import Path
from types import ModuleType

import boto3
import pytest
from moto import mock_aws
from tests.unit.test_recording import make_recording

from smart_traffic.recording.commands import ADDRESS_VARIABLE, find_recording
from smart_traffic.recording.recording import InvalidRecordingError

DEPLOY = Path(__file__).parents[2] / "deploy"
OUTPUTS = {
    "region": "eu-central-1",
    "queue_url": "https://sqs.eu-central-1.amazonaws.com/1/events.fifo",
    "rejected_queue_url": "https://sqs.eu-central-1.amazonaws.com/1/rejected.fifo",
    "recording": "",
    "database_url": "postgresql://traffic:s3cret@db:5432/traffic?sslmode=require",
}
IMAGE = "1.dkr.ecr.eu-central-1.amazonaws.com/smart-traffic:abc123"
NO_OPTION = argparse.Namespace(recording=None)


@pytest.fixture
def city() -> ModuleType:
    spec = importlib.util.spec_from_file_location("city", DEPLOY / "aws" / "city.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def fake_aws(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "test")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "test")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")


@pytest.mark.usefixtures("fake_aws")
def test_recording_is_read_from_s3(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    recording = make_recording()
    recording.save(tmp_path / "file.gz")
    monkeypatch.setenv(ADDRESS_VARIABLE, "s3://bucket/a/zurich.json.gz")

    with mock_aws():
        client = boto3.client("s3")
        client.create_bucket(Bucket="bucket")
        with pytest.raises(InvalidRecordingError, match="s3://bucket"):
            find_recording(NO_OPTION)

        client.upload_file(str(tmp_path / "file.gz"), "bucket", "a/zurich.json.gz")
        assert find_recording(NO_OPTION) == recording


def test_empty_address_means_no_recording(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ADDRESS_VARIABLE, "")

    assert find_recording(NO_OPTION) is None


def test_password_is_only_in_the_secret_file(city: ModuleType) -> None:
    files = city.render_overlay(OUTPUTS, IMAGE)

    assert [name for name, text in files.items() if "s3cret" in text] == ["secret.env"]


def test_terraform_asks_the_aws_program_for_its_identity(city: ModuleType) -> None:
    config = city.add_terraform_profile("[default]\nregion = x", "default")

    assert config.startswith("[default]\nregion = x\n[profile smart-traffic-terraform]\n")
    assert "export-credentials --profile default --format process" in config


def test_missing_program_is_explained(
    city: ModuleType, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(shutil, "which", lambda tool: None if tool == "terraform" else tool)

    assert city.main(["down"]) == 1
    assert "winget install Hashicorp.Terraform" in capsys.readouterr().err


@pytest.mark.skipif(shutil.which("kubectl") is None, reason="kubectl is not installed")
def test_kubernetes_accepts_the_files(city: ModuleType, tmp_path: Path) -> None:
    shutil.copytree(DEPLOY / "kubernetes" / "base", tmp_path / "base")
    (tmp_path / "aws").mkdir()
    for name, text in city.render_overlay(OUTPUTS, IMAGE).items():
        (tmp_path / "aws" / name).write_text(text)

    command = ["kubectl", "kustomize", str(tmp_path / "aws")]
    result = subprocess.run(command, check=True, capture_output=True, text=True).stdout

    assert result.count(f"image: {IMAGE}") == 8
    assert "serviceAccountName: ingest" in result
