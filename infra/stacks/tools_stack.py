"""Tools Lambda + Gateway + Policy. The data lives in the database stack. Named from assistant.config.yaml."""
from __future__ import annotations

import json

from aws_cdk import CfnOutput, Duration, RemovalPolicy, Stack
from aws_cdk import aws_bedrockagentcore as agentcore
from aws_cdk import aws_iam as iam
from aws_cdk import aws_lambda as lambda_
from aws_cdk import aws_logs as logs
from aws_cdk import aws_ssm as ssm
from constructs import Construct

from common.ai_resources import ssm_key  # noqa: F401  (kept for symmetry with provision_ai)
from common.config import ROOT, cfg, prefix, rname

TARGET = "tools"
_JSON_TYPE = {"string": "string", "number": "number", "integer": "integer", "boolean": "boolean"}


def tool_definitions() -> list[agentcore.CfnGatewayTarget.ToolDefinitionProperty]:
    """MCP tool schemas generated from contracts/tools.json, so the Gateway can never drift from the contract."""
    from strands.tools.decorator import DecoratedFunctionTool

    from agents import common as ac  # descriptions come from the model-facing tool docstrings

    desc = {v.tool_name: v.tool_spec["description"] for v in vars(ac).values() if isinstance(v, DecoratedFunctionTool)}
    contract = json.loads((ROOT / "contracts" / "tools.json").read_text())
    defs = []
    for name, spec in contract.items():
        props, required = {}, []
        for field, typ in spec["input"].items():
            optional = typ.endswith("?")
            props[field] = agentcore.CfnGatewayTarget.SchemaDefinitionProperty(type=_JSON_TYPE[typ.rstrip("?")], description=field.replace("_", " "))
            if not optional:
                required.append(field)
        defs.append(agentcore.CfnGatewayTarget.ToolDefinitionProperty(
            name=name, description=desc.get(name, name.replace("_", " ")),
            input_schema=agentcore.CfnGatewayTarget.SchemaDefinitionProperty(type="object", properties=props, required=required)))
    return defs


class ToolsStack(Stack):
    def __init__(self, scope: Construct, cid: str, *, database, **kw) -> None:
        super().__init__(scope, cid, **kw)
        c = cfg()

        fn = lambda_.Function(
            self, "ToolsFn", function_name=rname("tools"), runtime=lambda_.Runtime.PYTHON_3_12, architecture=lambda_.Architecture.ARM_64,
            handler="tools.lambda_handler.handler", code=lambda_.Code.from_asset(str(ROOT / "build" / "tools")),
            timeout=Duration.seconds(25), memory_size=512,
            log_group=logs.LogGroup(self, "ToolsLogs", log_group_name=f"/aws/lambda/{rname('tools')}", retention=logs.RetentionDays.ONE_WEEK,
                                    removal_policy=RemovalPolicy.DESTROY),
            environment={"REPO_BACKEND": "postgres", "DB_CLUSTER_ARN": database.cluster.cluster_arn, "DB_SECRET_ARN": database.secret.secret_arn,
                         "DB_NAME": "commerce", "APP_NAME": c["app_name"], "OWNER": c["owner"], "TRACING": "off"})
        database.cluster.grant_data_api_access(fn)
        fn.add_to_role_policy(iam.PolicyStatement(  # semantic search embeds each query
            actions=["bedrock:InvokeModel"], resources=[f"arn:aws:bedrock:{self.region}::foundation-model/{c['models']['embedding']}"]))
        fn.node.add_dependency(database.setup_trigger)  # the schema and catalogue exist before the tools can be called

        role = iam.Role(self, "GatewayRole", role_name=rname("gateway-role"), assumed_by=iam.ServicePrincipal("bedrock-agentcore.amazonaws.com"))
        fn.grant_invoke(role)

        engine = agentcore.CfnPolicyEngine(self, "PolicyEngine", name=rname("policy").replace("-", "_"),
                                           description="Business rules enforced on every tool call at the Gateway")

        gateway = agentcore.CfnGateway(
            self, "Gateway", name=rname("gateway"), role_arn=role.role_arn, protocol_type="MCP", authorizer_type="AWS_IAM",
            description=f"MCP tools for {rname('assistant')}",
            policy_engine_configuration={"arn": engine.attr_policy_engine_arn, "mode": "ENFORCE"},
            exception_level="DEBUG")
        role.add_to_policy(iam.PolicyStatement(
            actions=["bedrock-agentcore:GetPolicyEngine", "bedrock-agentcore:AuthorizeAction", "bedrock-agentcore:PartiallyAuthorizeActions"],
            resources=[engine.attr_policy_engine_arn, self.format_arn(service="bedrock-agentcore", resource="gateway", resource_name="*")]))  # wildcard: the gateway's own ARN would make a cycle
        gateway.node.add_dependency(role)

        target = agentcore.CfnGatewayTarget(
            self, "Target", name=TARGET, gateway_identifier=gateway.attr_gateway_identifier,
            credential_provider_configurations=[agentcore.CfnGatewayTarget.CredentialProviderConfigurationProperty(credential_provider_type="GATEWAY_IAM_ROLE")],
            target_configuration=agentcore.CfnGatewayTarget.TargetConfigurationProperty(mcp=agentcore.CfnGatewayTarget.McpTargetConfigurationProperty(
                lambda_=agentcore.CfnGatewayTarget.McpLambdaTargetConfigurationProperty(
                    lambda_arn=fn.function_arn,
                    tool_schema=agentcore.CfnGatewayTarget.ToolSchemaProperty(inline_payload=tool_definitions())))))
        target.node.add_dependency(role)

        # AgentCore Policy is default-deny, so: one broad permit, plus a forbid per rule in contracts/policies.json
        # (forbid always wins in Cedar). On by default (validated against the live Gateway; `-c policies=false` disables)
        # against the live Gateway's generated schema (scripts/validate_policy.py).
        if self.node.try_get_context("policies") != "false":  # on by default; `-c policies=false` to deploy without rules
            from contracts import policy as rules

            # Not "permit everything": AgentCore Policy rejects that as overly permissive. Name each tool, and only
            # principals of this account: IAM users (an admin testing locally) and this app's agent roles. Agent runtimes call as
            # *assumed roles*, whose principal id is an STS ARN (arn:aws:sts::<acct>:assumed-role/<role>/<session>), not an IAM ARN.
            tools = json.loads((ROOT / "contracts" / "tools.json").read_text())
            actions = ", ".join(f'AgentCore::Action::"{TARGET}___{t}"' for t in tools)
            statements = {"permit-listed-tools": (
                f'permit(principal is AgentCore::IamEntity, action in [{actions}], resource == AgentCore::Gateway::"{gateway.attr_gateway_arn}") '
                f'when {{ principal.id like "arn:aws:iam::{self.account}:*" || '
                f'principal.id like "arn:aws:sts::{self.account}:assumed-role/{prefix()}-*" }};')}
            statements |= {f"forbid-{t.replace('_', '-')}": rules.cedar_forbid(t, gateway.attr_gateway_arn, TARGET) for t in rules.RULES}
            prev = None
            for pname, stmt in statements.items():
                pol = agentcore.CfnPolicy(
                    self, f"Policy-{pname}", name=pname.replace("-", "_"), policy_engine_id=engine.attr_policy_engine_id,
                    definition=agentcore.CfnPolicy.PolicyDefinitionProperty(cedar=agentcore.CfnPolicy.CedarPolicyProperty(statement=stmt)),
                    description=rules.RULES.get(pname.removeprefix("forbid-").replace("-", "_"), {}).get("description", "Allow tool calls"),
                    validation_mode="FAIL_ON_ANY_FINDINGS", enforcement_mode="ACTIVE")
                pol.node.add_dependency(target)
                if prev is not None:
                    pol.node.add_dependency(prev)  # policies are created one at a time
                prev = pol

        self.gateway, self.engine, self.target = gateway, engine, target
        for name, value in (("gateway-url", gateway.attr_gateway_url), ("gateway-arn", gateway.attr_gateway_arn), ("policy-engine-id", engine.attr_policy_engine_id)):
            ssm.StringParameter(self, f"P{name}", parameter_name=f"/{c['app_name']}/{c['owner']}/{name}", string_value=value)
            CfnOutput(self, name.replace("-", "").title(), value=value)
