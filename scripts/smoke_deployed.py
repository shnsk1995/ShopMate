"""Smoke-test the DEPLOYED site as a real user: create a confirmed temporary Cognito user (admin API), sign in with SRP,
run the golden conversations through the public CloudFront URL, and always delete the user.

  uv run --with pycognito python scripts/smoke_deployed.py [--only 1 2 5]
"""
from __future__ import annotations

import os
import secrets
import subprocess
import sys

import boto3

from common.config import cfg, prefix


def main() -> int:
    region = cfg()["region"]
    out = {o["OutputKey"]: o["OutputValue"] for o in boto3.client("cloudformation", region_name=region)
           .describe_stacks(StackName=f"{prefix()}-web")["Stacks"][0]["Outputs"]}
    pool, client_id, url = out["UserPoolId"], out["UserPoolClientId"], out["SiteUrl"]
    idp = boto3.client("cognito-idp", region_name=region)
    email, pw = f"smoke-{secrets.token_hex(4)}@example.com", f"Smoke-{secrets.token_urlsafe(12)}-9"
    idp.admin_create_user(UserPoolId=pool, Username=email, MessageAction="SUPPRESS",
                          UserAttributes=[{"Name": "email", "Value": email}, {"Name": "email_verified", "Value": "true"}])
    try:
        idp.admin_set_user_password(UserPoolId=pool, Username=email, Password=pw, Permanent=True)
        from pycognito import Cognito

        u = Cognito(pool, client_id, username=email, user_pool_region=region)
        u.authenticate(password=pw)
        env = {**os.environ, "BASE_URL": url, "SMOKE_TOKEN": u.id_token}
        print(f"smoke against {url} as a temporary user")
        return subprocess.run([sys.executable, "scripts/smoke.py", *(sys.argv[1:] or ["--only", "1", "2", "4", "5", "6", "10"])], env=env).returncode
    finally:
        idp.admin_delete_user(UserPoolId=pool, Username=email)
        print("temporary user deleted")


if __name__ == "__main__":
    sys.exit(main())
