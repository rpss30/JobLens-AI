from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest


ROOT_DIR = Path(__file__).resolve().parents[1]
LIGHTSAIL_DIR = ROOT_DIR / "deploy" / "lightsail"
TERRAFORM_DIR = LIGHTSAIL_DIR / "terraform"


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_lightsail_terraform_template_defines_bounded_resources() -> None:
    main_tf = read_text(TERRAFORM_DIR / "main.tf")
    variables_tf = read_text(TERRAFORM_DIR / "variables.tf")
    outputs_tf = read_text(TERRAFORM_DIR / "outputs.tf")
    versions_tf = read_text(TERRAFORM_DIR / "versions.tf")
    example_vars = read_text(TERRAFORM_DIR / "terraform.tfvars.example")
    expected_resources = [
        'resource "aws_lightsail_instance" "app"',
        'resource "aws_lightsail_static_ip" "app"',
        'resource "aws_lightsail_static_ip_attachment" "app"',
        'resource "aws_lightsail_instance_public_ports" "app"',
    ]

    for resource in expected_resources:
        assert resource in main_tf

    forbidden_resources = [
        "aws_db_instance",
        "aws_lightsail_database",
        "aws_lb",
        "aws_elb",
        "aws_s3_bucket",
        "aws_nat_gateway",
        "aws_ecs_service",
        "aws_route53_zone",
    ]

    combined = "\n".join([main_tf, variables_tf, outputs_tf, versions_tf]).lower()

    for resource in forbidden_resources:
        assert resource not in combined

    assert 'source  = "hashicorp/aws"' in versions_tf
    assert 'version = "~> 6.0"' in versions_tf
    assert "default_tags" in main_tf
    assert "merge(\n    var.extra_tags," in main_tf
    assert "Project     = \"JobLens\"" in main_tf
    assert "ManagedBy   = \"Terraform\"" in main_tf
    assert "ip_address_type   = \"ipv4\"" in main_tf
    assert "from_port  = 80" in main_tf
    assert "from_port  = 443" in main_tf
    assert "from_port  = 22" in main_tf
    assert "0.0.0.0/0" in main_tf
    assert "cidr != \"0.0.0.0/0\"" in variables_tf
    assert "203.0.113.10/32" in example_vars

    for internal_port in ["3000", "5432", "8000", "8001"]:
        assert internal_port not in main_tf


def test_lightsail_terraform_validates_when_cli_is_available() -> None:
    if shutil.which("terraform") is None:
        pytest.skip("terraform is not installed")

    subprocess.run(
        ["terraform", f"-chdir={TERRAFORM_DIR}", "fmt", "-check", "-recursive"],
        check=True,
        cwd=ROOT_DIR,
    )
    subprocess.run(
        ["terraform", f"-chdir={TERRAFORM_DIR}", "init", "-backend=false", "-input=false"],
        check=True,
        cwd=ROOT_DIR,
    )
    subprocess.run(
        ["terraform", f"-chdir={TERRAFORM_DIR}", "validate"],
        check=True,
        cwd=ROOT_DIR,
    )
