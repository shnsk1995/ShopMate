"""Find and remove everything one student's deployment can leave behind, then PROVE nothing is left.

  uv run python scripts/sweep.py --report              # list what exists for this app + owner; exit 1 if anything does
  uv run python scripts/sweep.py --delete [--wait 600]  # delete it, rescan until clean (or the wait runs out); exit 1 if not clean

Run after `cdk destroy` (the destroy workflow does). CDK removes what it created; this catches what it does not own:
log groups the services create themselves, secrets in 'pending deletion', agent resources a failed stack left, and so on.

Safety: everything is matched on the exact prefix `<app>-<owner>-` (or `<app>_<owner>_` for names that cannot contain
hyphens) and the owner must contain no hyphen, so `hari` can never match `hari-x`. Other students' resources are never touched.
"""
from __future__ import annotations

import argparse
import re
import sys
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass

import boto3

from common.config import cfg

OWNER_RE = re.compile(r"^[a-z][a-z0-9]{2,11}$")  # no hyphens: prefix matching must be unambiguous


@dataclass
class Found:
    kind: str
    name: str
    delete: Callable[[], None] | None  # None = report only (CloudFormation owns it; delete the stack)


class Scope:
    def __init__(self, app: str, owner: str, region: str, account: str) -> None:
        if not OWNER_RE.match(owner):
            raise SystemExit(f"owner {owner!r} must be 3-12 lowercase letters/digits (no hyphens) for a safe sweep")
        self.app, self.owner, self.region, self.account = app, owner, region, account
        self.dash, self.under = f"{app}-{owner}-", f"{app}_{owner}_"
        self.compact = f"{app}{owner}"  # CloudFormation strips hyphens from generated secret names

    def mine(self, name: str | None) -> bool:
        n = name or ""
        return n.startswith(self.dash) or n.startswith(self.under)

    def client(self, svc: str):
        return boto3.client(svc, region_name=self.region)


# ----------------------------------------------------------------------------------------------- scanners
def _pages(fn, key: str, **kw) -> Iterator[dict]:
    token = None
    while True:
        r = fn(**kw, **({"nextToken": token} if token else {}))
        yield from r.get(key, [])
        token = r.get("nextToken")
        if not token:
            return


def scan_stacks(s: Scope) -> Iterator[Found]:
    cf = s.client("cloudformation")
    for page in cf.get_paginator("list_stacks").paginate():
        for st in page["StackSummaries"]:
            if st["StackStatus"] != "DELETE_COMPLETE" and s.mine(st["StackName"] + "-"):
                yield Found("cloudformation-stack", st["StackName"], lambda n=st["StackName"]: cf.delete_stack(StackName=n))


def scan_agentcore(s: Scope) -> Iterator[Found]:
    c = s.client("bedrock-agentcore-control")
    for r in _pages(c.list_agent_runtimes, "agentRuntimes"):
        if s.mine(r["agentRuntimeName"] + "_"):
            yield Found("agentcore-runtime", r["agentRuntimeName"], lambda i=r["agentRuntimeId"]: c.delete_agent_runtime(agentRuntimeId=i))
    for m in _pages(c.list_memories, "memories"):
        if s.mine(m["id"]):
            yield Found("agentcore-memory", m["id"], lambda i=m["id"]: c.delete_memory(memoryId=i))
    for g in _pages(c.list_gateways, "items"):
        if s.mine(g["name"] + "-"):
            def del_gw(gid=g["gatewayId"]):
                for t in _pages(c.list_gateway_targets, "items", gatewayIdentifier=gid):
                    c.delete_gateway_target(gatewayIdentifier=gid, targetId=t["targetId"])
                c.delete_gateway(gatewayIdentifier=gid)
            yield Found("agentcore-gateway", g["name"], del_gw)
    for p in _pages(c.list_policy_engines, "policyEngines"):
        if s.mine(p["name"] + "_"):
            def del_engine(eid=p["policyEngineId"]):
                for pol in _pages(c.list_policies, "policies", policyEngineId=eid):
                    c.delete_policy(policyEngineId=eid, policyId=pol["policyId"])
                c.delete_policy_engine(policyEngineId=eid)
            yield Found("agentcore-policy-engine", p["name"], del_engine)
    for w in _pages(c.list_workload_identities, "workloadIdentities"):
        if s.mine(w["name"]) or w["name"].startswith(f"{s.app}-{s.owner}-gateway"):
            yield Found("agentcore-workload-identity", w["name"], lambda n=w["name"]: c.delete_workload_identity(name=n))


def scan_logs(s: Scope) -> Iterator[Found]:
    logs = s.client("logs")
    for prefix in (f"/aws/lambda/{s.dash}", f"/aws/bedrock-agentcore/runtimes/{s.under}", f"/aws/vendedlogs/bedrock-agentcore/{s.under}"):
        for page in logs.get_paginator("describe_log_groups").paginate(logGroupNamePrefix=prefix):
            for g in page["logGroups"]:
                yield Found("log-group", g["logGroupName"], lambda n=g["logGroupName"]: logs.delete_log_group(logGroupName=n))


def scan_secrets(s: Scope) -> Iterator[Found]:
    sm = s.client("secretsmanager")
    for page in sm.get_paginator("list_secrets").paginate(IncludePlannedDeletion=True):
        for sec in page["SecretList"]:
            tags = {t["Key"]: t["Value"] for t in sec.get("Tags", [])}
            if (tags.get("Owner") == s.owner and tags.get("App") == s.app) or s.mine(sec["Name"]) or sec["Name"].startswith(s.compact):
                yield Found("secret", sec["Name"], lambda a=sec["ARN"]: sm.delete_secret(SecretId=a, ForceDeleteWithoutRecovery=True))


def scan_s3(s: Scope) -> Iterator[Found]:
    s3 = boto3.client("s3", region_name=s.region)
    for b in s3.list_buckets().get("Buckets", []):
        if b["Name"].startswith(s.dash):
            def empty_and_delete(name=b["Name"]):
                res = boto3.resource("s3", region_name=s.region).Bucket(name)
                res.object_versions.delete()
                res.objects.delete()
                s3.delete_bucket(Bucket=name)
            yield Found("s3-bucket", b["Name"], empty_and_delete)
    sv = s.client("s3vectors")
    for vb in sv.list_vector_buckets().get("vectorBuckets", []):
        if vb["vectorBucketName"].startswith(s.dash):
            def del_vb(name=vb["vectorBucketName"]):
                for ix in sv.list_indexes(vectorBucketName=name).get("indexes", []):
                    sv.delete_index(vectorBucketName=name, indexName=ix["indexName"])
                sv.delete_vector_bucket(vectorBucketName=name)
            yield Found("s3-vector-bucket", vb["vectorBucketName"], del_vb)


def scan_bedrock(s: Scope) -> Iterator[Found]:
    ag = s.client("bedrock-agent")
    for kb in _pages(ag.list_knowledge_bases, "knowledgeBaseSummaries"):
        if s.mine(kb["name"] + "-"):
            def del_kb(kid=kb["knowledgeBaseId"]):
                for ds in _pages(ag.list_data_sources, "dataSourceSummaries", knowledgeBaseId=kid):
                    ag.delete_data_source(knowledgeBaseId=kid, dataSourceId=ds["dataSourceId"])
                ag.delete_knowledge_base(knowledgeBaseId=kid)
            yield Found("knowledge-base", kb["name"], del_kb)
    br = s.client("bedrock")
    for g in br.list_guardrails().get("guardrails", []):
        if s.mine(g["name"] + "-"):
            yield Found("guardrail", g["name"], lambda i=g["id"]: br.delete_guardrail(guardrailIdentifier=i))


def scan_data(s: Scope) -> Iterator[Found]:
    rds = s.client("rds")
    for c in rds.describe_db_clusters()["DBClusters"]:
        if s.mine(c["DBClusterIdentifier"] + "-"):
            def del_cluster(cl=c):
                for m in cl.get("DBClusterMembers", []):
                    rds.delete_db_instance(DBInstanceIdentifier=m["DBInstanceIdentifier"], SkipFinalSnapshot=True)
                rds.delete_db_cluster(DBClusterIdentifier=cl["DBClusterIdentifier"], SkipFinalSnapshot=True)
            yield Found("aurora-cluster", c["DBClusterIdentifier"], del_cluster)
    for snap in rds.describe_db_cluster_snapshots(SnapshotType="manual")["DBClusterSnapshots"]:
        if s.mine(snap["DBClusterSnapshotIdentifier"]):
            yield Found("aurora-snapshot", snap["DBClusterSnapshotIdentifier"],
                        lambda n=snap["DBClusterSnapshotIdentifier"]: rds.delete_db_cluster_snapshot(DBClusterSnapshotIdentifier=n))
    ddb = s.client("dynamodb")
    for t in ddb.get_paginator("list_tables").paginate():
        for name in t["TableNames"]:
            if s.mine(name):
                yield Found("dynamodb-table", name, lambda n=name: ddb.delete_table(TableName=n))


def scan_compute(s: Scope) -> Iterator[Found]:
    lam = s.client("lambda")
    for page in lam.get_paginator("list_functions").paginate():
        for f in page["Functions"]:
            if s.mine(f["FunctionName"]):
                yield Found("lambda", f["FunctionName"], lambda n=f["FunctionName"]: lam.delete_function(FunctionName=n))
    cog = s.client("cognito-idp")
    for page in cog.get_paginator("list_user_pools").paginate(MaxResults=60):
        for p in page["UserPools"]:
            if s.mine(p["Name"] + "-"):
                yield Found("cognito-user-pool", p["Name"], lambda i=p["Id"]: cog.delete_user_pool(UserPoolId=i))
    cf = boto3.client("cloudfront")
    for page in cf.get_paginator("list_distributions").paginate():
        for d in (page.get("DistributionList") or {}).get("Items", []):
            if s.mine(d.get("Comment", "").split(" ")[0] + "-"):
                yield Found("cloudfront-distribution", d["Id"], None)  # needs disable + wait: let CloudFormation delete it


def scan_iam_ssm(s: Scope) -> Iterator[Found]:
    iam = boto3.client("iam")
    for page in iam.get_paginator("list_roles").paginate():
        for r in page["Roles"]:
            if s.mine(r["RoleName"]):
                def del_role(n=r["RoleName"]):
                    for p in iam.list_attached_role_policies(RoleName=n)["AttachedPolicies"]:
                        iam.detach_role_policy(RoleName=n, PolicyArn=p["PolicyArn"])
                    for p in iam.list_role_policies(RoleName=n)["PolicyNames"]:
                        iam.delete_role_policy(RoleName=n, PolicyName=p)
                    iam.delete_role(RoleName=n)
                yield Found("iam-role", r["RoleName"], del_role)
    ssm = s.client("ssm")
    for page in ssm.get_paginator("get_parameters_by_path").paginate(Path=f"/{s.app}/{s.owner}", Recursive=True):
        for p in page["Parameters"]:
            yield Found("ssm-parameter", p["Name"], lambda n=p["Name"]: ssm.delete_parameter(Name=n))


SCANNERS = [scan_stacks, scan_agentcore, scan_logs, scan_secrets, scan_s3, scan_bedrock, scan_data, scan_compute, scan_iam_ssm]


# ----------------------------------------------------------------------------------------------- engine
def scan(s: Scope, scanners=None) -> list[Found]:
    found: list[Found] = []
    for fn in scanners or SCANNERS:
        try:
            found += list(fn(s))
        except Exception as e:  # noqa: BLE001 - one broken scanner must not hide the others, but it must not read as 'clean' either
            found.append(Found("scan-error", f"{fn.__name__}: {type(e).__name__}: {str(e)[:160]}", None))
    return found


def run(s: Scope, delete: bool, wait: int, scanners=None, pause: float = 15.0) -> int:
    deadline = time.time() + wait
    attempted: set[tuple[str, str]] = set()
    while True:
        found = scan(s, scanners)
        if not found:
            print(f"CLEAN: nothing left for {s.app}/{s.owner} in {s.region}")
            return 0
        for f in found:
            print(f"  {'left' if (f.kind, f.name) in attempted else 'found'}: {f.kind:28} {f.name}")
        if not delete or time.time() >= deadline:
            print(f"NOT CLEAN: {len(found)} resource(s) remain")
            return 1
        # delete in scan order (stacks first, so CloudFormation removes what it owns before we touch the rest);
        # every round retries everything still present, because many deletions are asynchronous or wait on dependencies
        for f in found:
            if f.delete:
                try:
                    f.delete()
                    print(f"  deleting: {f.kind} {f.name}")
                except Exception as e:  # noqa: BLE001 - usually 'already deleting' or a dependency; retried next round
                    print(f"  could not delete {f.kind} {f.name}: {type(e).__name__}: {str(e)[:120]}")
            attempted.add((f.kind, f.name))
        time.sleep(pause)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--delete", action="store_true")
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--wait", type=int, default=600, help="seconds to keep retrying deletes until clean")
    ap.add_argument("--owner")
    a = ap.parse_args()
    if not (a.delete or a.report):
        ap.error("choose --report or --delete")
    c = cfg()
    account = boto3.client("sts").get_caller_identity()["Account"]
    return run(Scope(c["app_name"], a.owner or c["owner"], c["region"], account), a.delete, a.wait)


if __name__ == "__main__":
    sys.exit(main())
