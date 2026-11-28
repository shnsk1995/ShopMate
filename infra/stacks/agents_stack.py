"""The six agents as AgentCore Runtimes: one ARM64 image, one runtime + least-privilege role per agent.

Specialists speak A2A (port 9000); the orchestrator speaks HTTP (port 8080) and calls specialists over A2A with SigV4.
Runtime ARNs are published to SSM at /<app>/<owner>/agents/<name>, which is how the orchestrator discovers them."""
from __future__ import annotations

from aws_cdk import CfnOutput, Stack
from aws_cdk import aws_bedrockagentcore as agentcore
from aws_cdk import aws_ecr_assets as ecr_assets
from aws_cdk import aws_iam as iam
from aws_cdk import aws_ssm as ssm
from constructs import Construct

from common.config import ROOT, cfg, rname, ssm_agent_param

SPECIALISTS = {  # agent -> uses the Gateway tools?
    "product_search": True, "orders": True, "policy": False, "shipping": True, "support": True,
}


class AgentsStack(Stack):
    def __init__(self, scope: Construct, cid: str, *, tools, ai, knowledge, **kw) -> None:
        super().__init__(scope, cid, **kw)
        c = cfg()
        region, account = self.region, self.account

        image = ecr_assets.DockerImageAsset(self, "Image", directory=str(ROOT), file="infra/agents.Dockerfile",
                                            platform=ecr_assets.Platform.LINUX_ARM64,
                                            exclude=["backend", "requirements-backend.txt", "infra/backend.Dockerfile"])  # a backend change must not roll the agents

        def make_role(name: str) -> iam.Role:
            role = iam.Role(
                self, f"{name}-role", role_name=rname(f"{name}-role".replace("_", "-")),
                assumed_by=iam.ServicePrincipal("bedrock-agentcore.amazonaws.com", conditions={
                    "StringEquals": {"aws:SourceAccount": account},
                    "ArnLike": {"aws:SourceArn": f"arn:aws:bedrock-agentcore:{region}:{account}:*"}}))
            image.repository.grant_pull(role)
            role.add_to_policy(iam.PolicyStatement(actions=["logs:CreateLogGroup", "logs:DescribeLogGroups"],
                                                   resources=[f"arn:aws:logs:{region}:{account}:log-group:*"]))
            role.add_to_policy(iam.PolicyStatement(
                actions=["logs:CreateLogStream", "logs:PutLogEvents", "logs:DescribeLogStreams"],
                resources=[f"arn:aws:logs:{region}:{account}:log-group:/aws/bedrock-agentcore/runtimes/*"]))
            role.add_to_policy(iam.PolicyStatement(  # AgentCore Observability
                actions=["xray:PutTraceSegments", "xray:PutTelemetryRecords", "xray:GetSamplingRules", "xray:GetSamplingTargets"], resources=["*"]))
            role.add_to_policy(iam.PolicyStatement(actions=["cloudwatch:PutMetricData"], resources=["*"],
                                                   conditions={"StringEquals": {"cloudwatch:namespace": "bedrock-agentcore"}}))
            role.add_to_policy(iam.PolicyStatement(
                actions=["bedrock-agentcore:GetWorkloadAccessToken", "bedrock-agentcore:GetWorkloadAccessTokenForJWT",
                         "bedrock-agentcore:GetWorkloadAccessTokenForUserId"],
                resources=[f"arn:aws:bedrock-agentcore:{region}:{account}:workload-identity-directory/default",
                           f"arn:aws:bedrock-agentcore:{region}:{account}:workload-identity-directory/default/workload-identity/*"]))
            role.add_to_policy(iam.PolicyStatement(  # `us.` models are cross-region inference profiles: the model may run in any US region
                actions=["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"],
                resources=["arn:aws:bedrock:*::foundation-model/anthropic.*", f"arn:aws:bedrock:{region}:{account}:inference-profile/us.anthropic.*"]))
            return role

        def base_env(name: str, protocol_env: dict) -> dict:
            return {
                "AGENT": name, "APP_NAME": c["app_name"], "OWNER": c["owner"], "BIND_HOST": "0.0.0.0", **protocol_env,
                # AgentCore Observability: spans go to CloudWatch's GenAI dashboard via the AWS OpenTelemetry distro
                "AGENT_OBSERVABILITY_ENABLED": "true", "OTEL_PYTHON_DISTRO": "aws_distro", "OTEL_PYTHON_CONFIGURATOR": "aws_configurator",
                "OTEL_EXPORTER_OTLP_PROTOCOL": "http/protobuf", "OTEL_TRACES_EXPORTER": "otlp",
                "OTEL_RESOURCE_ATTRIBUTES": f"service.name={rname(name.replace('_', '-'))}",
                "GATEWAY_URL": tools.gateway.attr_gateway_url,
            }

        def make_runtime(name: str, protocol: str, env: dict, role: iam.Role) -> agentcore.CfnRuntime:
            rt = agentcore.CfnRuntime(
                self, f"{name}-runtime", agent_runtime_name=rname(name.replace("_", "-")).replace("-", "_"), role_arn=role.role_arn,
                description=f"{name} agent of {rname('assistant')}",
                agent_runtime_artifact=agentcore.CfnRuntime.AgentRuntimeArtifactProperty(
                    container_configuration=agentcore.CfnRuntime.ContainerConfigurationProperty(container_uri=image.image_uri)),
                network_configuration=agentcore.CfnRuntime.NetworkConfigurationProperty(network_mode="PUBLIC"),
                protocol_configuration=protocol, environment_variables=env)
            rt.node.add_dependency(role)  # role + its policy must exist before the runtime pulls the image
            ssm.StringParameter(self, f"{name}-arn", parameter_name=ssm_agent_param(name), string_value=rt.attr_agent_runtime_arn)
            CfnOutput(self, f"{name}-runtime-arn", value=rt.attr_agent_runtime_arn)
            return rt

        specialists: dict[str, agentcore.CfnRuntime] = {}
        for name, uses_tools in SPECIALISTS.items():
            role = make_role(name)
            if name == "policy":  # policy answers come from the Knowledge Base
                role.add_to_policy(iam.PolicyStatement(actions=["bedrock:Retrieve"], resources=[knowledge.kb_arn]))
            if uses_tools:
                role.add_to_policy(iam.PolicyStatement(actions=["bedrock-agentcore:InvokeGateway"], resources=[tools.gateway.attr_gateway_arn]))
            extra = {"KNOWLEDGE_BASE_ID": knowledge.kb_id} if name == "policy" else {}
            specialists[name] = make_runtime(name, "A2A", base_env(name, {"A2A_PORT": "9000", **extra}), role)

        role = make_role("orchestrator")
        role.add_to_policy(iam.PolicyStatement(
            actions=["bedrock-agentcore:InvokeAgentRuntime", "bedrock-agentcore:GetAgentCard"],  # A2A: fetch the specialist's card, then call it
            resources=[f"arn:aws:bedrock-agentcore:{region}:{account}:runtime/*"]))  # specialists' ids are generated, so the ARN is a wildcard in this account
        role.add_to_policy(iam.PolicyStatement(actions=["ssm:GetParameter"], resources=[
            f"arn:aws:ssm:{region}:{account}:parameter/{c['app_name']}/{c['owner']}/*"]))
        role.add_to_policy(iam.PolicyStatement(  # conversation + long-term memory
            actions=["bedrock-agentcore:CreateEvent", "bedrock-agentcore:GetEvent", "bedrock-agentcore:ListEvents", "bedrock-agentcore:ListSessions",
                     "bedrock-agentcore:RetrieveMemoryRecords", "bedrock-agentcore:ListMemoryRecords", "bedrock-agentcore:GetMemoryRecord",
                     "bedrock-agentcore:DeleteEvent"],
            resources=[f"arn:aws:bedrock-agentcore:{region}:{account}:memory/*"]))
        role.add_to_policy(iam.PolicyStatement(actions=["bedrock:ApplyGuardrail"], resources=[
            f"arn:aws:bedrock:{region}:{account}:guardrail/*"]))
        env = base_env("orchestrator", {"PORT": "8080", "AGENT_DISCOVERY": "ssm", "MEMORY_ID": ai.memory_id,
                                         "GUARDRAIL_ID": ai.guardrail_id, "GUARDRAIL_VERSION": ai.guardrail_version})
        orchestrator = make_runtime("orchestrator", "HTTP", env, role)
        for rt in specialists.values():
            orchestrator.node.add_dependency(rt)  # specialists first, so their SSM parameters exist before any request
        self.orchestrator = orchestrator
