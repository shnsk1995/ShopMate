"""Check, before deploying, everything that otherwise fails 20 minutes into a deploy. Prints every problem with the fix.

  uv run python scripts/preflight.py            # OWNER and AWS credentials come from the environment, as in CI
"""
from __future__ import annotations

import shutil
import subprocess
import sys

import boto3

from common.config import cfg
from scripts.sweep import OWNER_RE

problems: list[str] = []
warnings: list[str] = []


def check(ok: bool, good: str, bad: str, fatal: bool = True) -> None:
    print(("  ok   " if ok else ("  FAIL " if fatal else "  warn ")) + (good if ok else bad.splitlines()[0]))
    if not ok:
        (problems if fatal else warnings).append(bad)


def main() -> int:
    try:
        c = cfg()
    except ValueError as e:  # e.g. OWNER with capitals or spaces: common.config refuses it
        print(f"  FAIL {e}\n\n1 problem(s):\n  - Fix the repository variable OWNER: 3-12 lowercase letters/digits (no hyphens), unique to you.")
        return 1
    region, owner = c["region"], c["owner"]
    print(f"app={c['app_name']} owner={owner} region={region}")
    check(bool(OWNER_RE.match(owner)), f"OWNER {owner!r} is valid",
          f"OWNER {owner!r} is invalid.\nSet the repository variable OWNER to 3-12 lowercase letters/digits (no hyphens), unique to you.")
    try:
        ident = boto3.client("sts", region_name=region).get_caller_identity()
        check(True, f"AWS credentials work (account {ident['Account']}, {ident['Arn'].split('/')[-1]})", "")
    except Exception as e:  # noqa: BLE001
        check(False, "", f"AWS credentials do not work ({type(e).__name__}).\nCheck the AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY secrets in the 'aws' environment.")
        return report()
    try:
        boto3.client("ssm", region_name=region).get_parameter(Name="/cdk-bootstrap/hnb659fds/version")
        check(True, "CDK is bootstrapped in this account and region", "")
    except Exception:  # noqa: BLE001
        check(False, "", f"CDK is not bootstrapped in {region}.\nAsk the admin, or run once: npx aws-cdk bootstrap aws://<account>/{region}")
    rt = boto3.client("bedrock-runtime", region_name=region)
    for label, model in (("orchestrator model", c["models"]["orchestrator"]), ("specialist model", c["models"]["specialist"])):
        try:
            rt.converse(modelId=model, messages=[{"role": "user", "content": [{"text": "hi"}]}], inferenceConfig={"maxTokens": 5})
            check(True, f"{label} is enabled ({model})", "")
        except Exception as e:  # noqa: BLE001
            check(False, "", f"{label} {model} cannot be invoked ({type(e).__name__}).\nEnable model access in the Bedrock console for {region}, or change `models:` in assistant.config.yaml.")
    try:
        import json
        rt.invoke_model(modelId=c["models"]["embedding"], body=json.dumps({"inputText": "hi", "dimensions": 1024}))
        check(True, f"embedding model is enabled ({c['models']['embedding']})", "")
    except Exception as e:  # noqa: BLE001
        check(False, "", f"embedding model {c['models']['embedding']} cannot be invoked ({type(e).__name__}).\nEnable it in the Bedrock console for {region}.")
    try:
        dest = boto3.client("xray", region_name=region).get_trace_segment_destination()["Destination"]
        check(dest == "CloudWatchLogs", "CloudWatch Transaction Search is on (agent traces will show in GenAI Observability)",
              "CloudWatch Transaction Search is off, so agent traces will not appear in the GenAI dashboard.\nThe admin enables it once per account and region (see CLAUDE.md).", fatal=False)
    except Exception:  # noqa: BLE001
        check(False, "", "Could not read the X-Ray trace destination.\nOptional: tracing will not reach CloudWatch until Transaction Search is on.", fatal=False)
    if shutil.which("docker"):
        ok = subprocess.run(["docker", "buildx", "version"], capture_output=True).returncode == 0
        check(ok, "docker buildx is available (the agent and API images are built for ARM64)", "docker buildx is missing; the ARM64 images cannot be built.")
    else:
        check(False, "", "docker is not installed; CDK builds the agent and API container images with it.")
    return report()


def report() -> int:
    if problems:
        print(f"\n{len(problems)} problem(s):")
        for p in problems:
            print("  - " + p.replace("\n", "\n    "))
        return 1
    print("\npreflight passed" + (f" ({len(warnings)} warning(s))" if warnings else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
