"""Deploy-time Lambda (CloudFormation Trigger): sync the policy documents into the Knowledge Base and wait until done.

Runs when the function changes (its DOCS_HASH env var changes whenever a policy document does). A failed or incomplete
ingestion fails the deploy, so a stack is never 'up' with an empty knowledge base."""
from __future__ import annotations

import os
import time

import boto3


def handler(event, context):
    kb, ds = os.environ["KNOWLEDGE_BASE_ID"], os.environ["DATA_SOURCE_ID"]
    client = boto3.client("bedrock-agent")
    job = client.start_ingestion_job(knowledgeBaseId=kb, dataSourceId=ds)["ingestionJob"]["ingestionJobId"]
    deadline = time.time() + max(60, context.get_remaining_time_in_millis() / 1000 - 30)
    while time.time() < deadline:
        j = client.get_ingestion_job(knowledgeBaseId=kb, dataSourceId=ds, ingestionJobId=job)["ingestionJob"]
        if j["status"] == "COMPLETE":
            stats = j.get("statistics", {})
            if stats.get("numberOfDocumentsFailed"):
                raise RuntimeError(f"ingestion finished with failures: {stats}")
            return {"job": job, "statistics": stats}
        if j["status"] == "FAILED":
            raise RuntimeError(f"ingestion failed: {j.get('failureReasons')}")
        time.sleep(5)
    raise RuntimeError(f"ingestion {job} did not finish in time")
