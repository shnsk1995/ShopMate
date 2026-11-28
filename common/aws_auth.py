"""SigV4 signing for httpx, so the orchestrator can call IAM-protected AgentCore Runtimes over A2A."""
from __future__ import annotations

import boto3
import httpx
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest

from common.config import cfg


class SigV4HttpxAuth(httpx.Auth):
    requires_request_body = True

    def __init__(self, service: str = "bedrock-agentcore") -> None:
        self.service, self.session = service, boto3.Session()

    def auth_flow(self, request: httpx.Request):
        creds = self.session.get_credentials().get_frozen_credentials()  # refreshed automatically for role credentials
        headers = {k: v for k, v in request.headers.items() if k.lower() not in ("connection", "accept-encoding")}
        aws = AWSRequest(method=request.method, url=str(request.url), data=request.content, headers=headers)
        SigV4Auth(creds, self.service, cfg()["region"]).add_auth(aws)
        for k, v in aws.headers.items():
            request.headers[k] = v
        yield request
