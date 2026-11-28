"""Aurora Serverless v2 (PostgreSQL + pgvector) reached only through the RDS Data API, so Lambdas need no VPC/NAT.

Everything here is removable: no deletion protection, no final snapshot, secret and log groups deleted with the stack.
The setup Lambda (migrate -> seed -> embed) runs on every deploy whose code changed."""
from __future__ import annotations

from aws_cdk import CfnOutput, Duration, RemovalPolicy, Stack, triggers
from aws_cdk import aws_ec2 as ec2
from aws_cdk import aws_iam as iam
from aws_cdk import aws_lambda as lambda_
from aws_cdk import aws_logs as logs
from aws_cdk import aws_rds as rds
from constructs import Construct

from common.config import ROOT, cfg, rname

DB_NAME = "commerce"


class DatabaseStack(Stack):
    def __init__(self, scope: Construct, cid: str, **kw) -> None:
        super().__init__(scope, cid, **kw)
        c = cfg()

        # Own tiny VPC with isolated subnets only: no NAT gateway (that would cost ~$32/month) and no dependency on a default VPC.
        vpc = ec2.Vpc(self, "Vpc", vpc_name=rname("vpc"), max_azs=2, nat_gateways=0,
                      subnet_configuration=[ec2.SubnetConfiguration(name="db", subnet_type=ec2.SubnetType.PRIVATE_ISOLATED, cidr_mask=24)])

        self.cluster = rds.DatabaseCluster(
            self, "Cluster", cluster_identifier=rname("db"),
            engine=rds.DatabaseClusterEngine.aurora_postgres(version=rds.AuroraPostgresEngineVersion.VER_16_8),
            credentials=rds.Credentials.from_generated_secret("commerce_admin"),
            default_database_name=DB_NAME, enable_data_api=True, storage_encrypted=True,
            writer=rds.ClusterInstance.serverless_v2("Writer", publicly_accessible=False),
            serverless_v2_min_capacity=0, serverless_v2_max_capacity=2,          # 0 = pauses when idle, so an unused cluster costs ~nothing
            serverless_v2_auto_pause_duration=Duration.minutes(10),
            vpc=vpc, vpc_subnets=ec2.SubnetSelection(subnet_type=ec2.SubnetType.PRIVATE_ISOLATED),
            backup=rds.BackupProps(retention=Duration.days(1)),
            deletion_protection=False, removal_policy=RemovalPolicy.DESTROY)
        self.secret = self.cluster.secret
        assert self.secret is not None

        setup = lambda_.Function(
            self, "SetupFn", function_name=rname("db-setup"), runtime=lambda_.Runtime.PYTHON_3_12, architecture=lambda_.Architecture.ARM_64,
            handler="tools.db_setup_handler.handler", code=lambda_.Code.from_asset(str(ROOT / "build" / "tools")),
            timeout=Duration.minutes(15), memory_size=1024,
            log_group=logs.LogGroup(self, "SetupLogs", log_group_name=f"/aws/lambda/{rname('db-setup')}", retention=logs.RetentionDays.ONE_WEEK,
                                    removal_policy=RemovalPolicy.DESTROY),
            environment={"DB_CLUSTER_ARN": self.cluster.cluster_arn, "DB_SECRET_ARN": self.secret.secret_arn, "DB_NAME": DB_NAME,
                         "APP_NAME": c["app_name"], "OWNER": c["owner"], "TRACING": "off"})
        self.cluster.grant_data_api_access(setup)
        setup.add_to_role_policy(iam.PolicyStatement(
            actions=["bedrock:InvokeModel"],
            resources=[f"arn:aws:bedrock:{self.region}::foundation-model/{c['models']['embedding']}"]))

        # Runs after the cluster and the function exist; re-runs whenever the function code changes. A failure fails the deploy.
        trigger = triggers.Trigger(self, "SetupTrigger", handler=setup, timeout=Duration.minutes(15), invocation_type=triggers.InvocationType.REQUEST_RESPONSE,
                                   execute_after=[self.cluster])
        trigger.node.add_dependency(self.cluster)
        self.setup_trigger = trigger

        CfnOutput(self, "ClusterArn", value=self.cluster.cluster_arn)
        CfnOutput(self, "SecretArn", value=self.secret.secret_arn)
