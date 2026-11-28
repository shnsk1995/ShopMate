"""Public web tier: Cognito login, the streaming backend API (Lambda), and the React site on S3 behind CloudFront.

Browser -> CloudFront -> / (S3, private via OAC) and /api/* (Lambda Function URL, response streaming). One domain, so no CORS.
The backend verifies the Cognito JWT itself (the Function URL is public) and invokes the orchestrator runtime."""
from __future__ import annotations

from aws_cdk import CfnOutput, Duration, RemovalPolicy, Stack
from aws_cdk import aws_cloudfront as cf
from aws_cdk import aws_cloudfront_origins as origins
from aws_cdk import aws_cognito as cognito
from aws_cdk import aws_ecr_assets as ecr_assets
from aws_cdk import aws_iam as iam
from aws_cdk import aws_lambda as lambda_
from aws_cdk import aws_logs as logs
from aws_cdk import aws_s3 as s3
from aws_cdk import aws_s3_deployment as s3deploy
from aws_cdk import aws_ssm as ssm
from constructs import Construct

from common.config import ROOT, cfg, rname

DIST = ROOT / "frontend" / "dist"


class WebStack(Stack):
    def __init__(self, scope: Construct, cid: str, *, agents, **kw) -> None:
        super().__init__(scope, cid, **kw)
        c = cfg()
        if not (DIST / "index.html").exists():
            raise RuntimeError("frontend/dist is missing - run `npm ci && npm run build` in frontend/ before cdk synth/deploy")

        pool = cognito.UserPool(
            self, "Users", user_pool_name=rname("users"), self_sign_up_enabled=True,
            sign_in_aliases=cognito.SignInAliases(email=True), auto_verify=cognito.AutoVerifiedAttrs(email=True),
            standard_attributes=cognito.StandardAttributes(email=cognito.StandardAttribute(required=True, mutable=False)),
            password_policy=cognito.PasswordPolicy(min_length=10, require_lowercase=True, require_uppercase=True, require_digits=True, require_symbols=False),
            account_recovery=cognito.AccountRecovery.EMAIL_ONLY, mfa=cognito.Mfa.OFF,
            deletion_protection=False, removal_policy=RemovalPolicy.DESTROY)
        client = pool.add_client(
            "Web", user_pool_client_name=rname("web"), generate_secret=False, auth_flows=cognito.AuthFlow(user_srp=True),
            prevent_user_existence_errors=True, access_token_validity=Duration.hours(1), id_token_validity=Duration.hours(1),
            refresh_token_validity=Duration.days(30))

        fn = lambda_.DockerImageFunction(
            self, "Api", function_name=rname("api"), architecture=lambda_.Architecture.ARM_64, memory_size=512, timeout=Duration.seconds(150),
            code=lambda_.DockerImageCode.from_image_asset(
                str(ROOT), file="infra/backend.Dockerfile", platform=ecr_assets.Platform.LINUX_ARM64,
                exclude=["agents", "tools", "contracts", "requirements-agents.txt", "infra/agents.Dockerfile"]),
            log_group=logs.LogGroup(self, "ApiLogs", log_group_name=f"/aws/lambda/{rname('api')}", retention=logs.RetentionDays.ONE_WEEK,
                                    removal_policy=RemovalPolicy.DESTROY),
            environment={
                "ENVIRONMENT": "prod", "APP_NAME": c["app_name"], "OWNER": c["owner"], "TRACING": "off",
                "COGNITO_USER_POOL_ID": pool.user_pool_id, "COGNITO_CLIENT_ID": client.user_pool_client_id,
                "ORCHESTRATOR_ARN": agents.orchestrator.attr_agent_runtime_arn,
                "CORS_ORIGINS": "",  # same origin through CloudFront: no cross-origin access at all
            })
        fn.add_to_role_policy(iam.PolicyStatement(
            actions=["bedrock-agentcore:InvokeAgentRuntime"],
            resources=[agents.orchestrator.attr_agent_runtime_arn, f"{agents.orchestrator.attr_agent_runtime_arn}/runtime-endpoint/*"]))
        # Public URL, protected by the Cognito JWT check inside the app (CloudFront OAC would need clients to hash every POST body).
        url = fn.add_function_url(auth_type=lambda_.FunctionUrlAuthType.NONE, invoke_mode=lambda_.InvokeMode.RESPONSE_STREAM)

        site = s3.Bucket(self, "Site", bucket_name=f"{rname('site')}-{self.account}-{self.region}", block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
                         encryption=s3.BucketEncryption.S3_MANAGED, enforce_ssl=True, removal_policy=RemovalPolicy.DESTROY, auto_delete_objects=True)
        dist = cf.Distribution(
            self, "Cdn", comment=f"{rname('assistant')} web", default_root_object="index.html", price_class=cf.PriceClass.PRICE_CLASS_100,
            minimum_protocol_version=cf.SecurityPolicyProtocol.TLS_V1_2_2021,
            default_behavior=cf.BehaviorOptions(
                origin=origins.S3BucketOrigin.with_origin_access_control(site), viewer_protocol_policy=cf.ViewerProtocolPolicy.REDIRECT_TO_HTTPS,
                response_headers_policy=cf.ResponseHeadersPolicy.SECURITY_HEADERS),
            additional_behaviors={"/api/*": cf.BehaviorOptions(
                # CloudFront waits at most 60 s for the next byte; the backend sends an SSE keep-alive every 10 s
                origin=origins.FunctionUrlOrigin(url, read_timeout=Duration.seconds(60)),
                viewer_protocol_policy=cf.ViewerProtocolPolicy.HTTPS_ONLY, allowed_methods=cf.AllowedMethods.ALLOW_ALL,
                cache_policy=cf.CachePolicy.CACHING_DISABLED, origin_request_policy=cf.OriginRequestPolicy.ALL_VIEWER_EXCEPT_HOST_HEADER,
                compress=False)})
        s3deploy.BucketDeployment(self, "DeploySite", sources=[s3deploy.Source.asset(str(DIST))], destination_bucket=site,
                                  distribution=dist, distribution_paths=["/*"])

        self.site_url = f"https://{dist.distribution_domain_name}"
        ssm.StringParameter(self, "P-site-url", parameter_name=f"/{c['app_name']}/{c['owner']}/site-url", string_value=self.site_url)
        CfnOutput(self, "SiteUrl", value=self.site_url)
        CfnOutput(self, "UserPoolId", value=pool.user_pool_id)
        CfnOutput(self, "UserPoolClientId", value=client.user_pool_client_id)
        CfnOutput(self, "ApiFunction", value=fn.function_name)
