"""Bedrock Knowledge Base over the theme's policy documents, with S3 Vectors as the store (cheap, serverless, removable).

S3 bucket (docs) -> KB + S3 data source -> an ingestion trigger that waits for COMPLETE. Everything is removed on destroy.
(A *managed* KB would need no vector store, but is not available in us-east-2 yet: CreateKnowledgeBase says type MANAGED is not supported.)"""
from __future__ import annotations

import hashlib

from aws_cdk import CfnOutput, Duration, RemovalPolicy, Stack, triggers
from aws_cdk import aws_bedrock as bedrock
from aws_cdk import aws_iam as iam
from aws_cdk import aws_lambda as lambda_
from aws_cdk import aws_logs as logs
from aws_cdk import aws_s3 as s3
from aws_cdk import aws_s3_deployment as s3deploy
from aws_cdk import aws_s3vectors as s3vectors
from aws_cdk import aws_ssm as ssm
from constructs import Construct

from common.ai_resources import ssm_key
from common.config import ROOT, cfg, rname, theme_dir


class KnowledgeStack(Stack):
    def __init__(self, scope: Construct, cid: str, **kw) -> None:
        super().__init__(scope, cid, **kw)
        docs_dir = theme_dir() / "policies"
        docs_hash = hashlib.sha256(b"".join(p.read_bytes() for p in sorted(docs_dir.glob("*.md")))).hexdigest()[:16]

        bucket = s3.Bucket(
            self, "Docs", bucket_name=f"{rname('kb-docs')}-{self.account}-{self.region}", block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
            encryption=s3.BucketEncryption.S3_MANAGED, enforce_ssl=True, removal_policy=RemovalPolicy.DESTROY, auto_delete_objects=True)
        upload = s3deploy.BucketDeployment(self, "UploadDocs", sources=[s3deploy.Source.asset(str(docs_dir))], destination_bucket=bucket)

        embed_arn = f"arn:aws:bedrock:{self.region}::foundation-model/{cfg()['models']['embedding']}"
        vbucket = s3vectors.CfnVectorBucket(self, "Vectors", vector_bucket_name=f"{rname('kb-vectors')}-{self.account}")
        index = s3vectors.CfnIndex(
            self, "Index", index_name=rname("kb-index"), vector_bucket_arn=vbucket.attr_vector_bucket_arn,
            data_type="float32", dimension=1024, distance_metric="cosine",
            # the chunk text travels as metadata, which is over S3 Vectors' filterable-metadata size limit
            metadata_configuration=s3vectors.CfnIndex.MetadataConfigurationProperty(
                non_filterable_metadata_keys=["AMAZON_BEDROCK_TEXT", "AMAZON_BEDROCK_METADATA"]))

        role = iam.Role(self, "KbRole", role_name=rname("kb-role"), assumed_by=iam.ServicePrincipal("bedrock.amazonaws.com", conditions={
            "StringEquals": {"aws:SourceAccount": self.account},
            "ArnLike": {"aws:SourceArn": f"arn:aws:bedrock:{self.region}:{self.account}:knowledge-base/*"}}))
        bucket.grant_read(role)
        role.add_to_policy(iam.PolicyStatement(actions=["bedrock:InvokeModel"], resources=[embed_arn]))
        role.add_to_policy(iam.PolicyStatement(
            actions=["s3vectors:GetIndex", "s3vectors:QueryVectors", "s3vectors:PutVectors", "s3vectors:GetVectors", "s3vectors:DeleteVectors"],
            resources=[index.attr_index_arn]))

        K = bedrock.CfnKnowledgeBase
        kb = K(self, "Kb", name=rname("kb"), role_arn=role.role_arn, description=f"Store policies for {rname('assistant')}",
               knowledge_base_configuration=K.KnowledgeBaseConfigurationProperty(
                   type="VECTOR", vector_knowledge_base_configuration=K.VectorKnowledgeBaseConfigurationProperty(
                       embedding_model_arn=embed_arn,
                       embedding_model_configuration=K.EmbeddingModelConfigurationProperty(
                           bedrock_embedding_model_configuration=K.BedrockEmbeddingModelConfigurationProperty(
                               dimensions=1024, embedding_data_type="FLOAT32")))),
               storage_configuration=K.StorageConfigurationProperty(
                   type="S3_VECTORS", s3_vectors_configuration=K.S3VectorsConfigurationProperty(index_arn=index.attr_index_arn)))
        kb.node.add_dependency(role)

        ds = bedrock.CfnDataSource(
            self, "Source", name="policies", knowledge_base_id=kb.attr_knowledge_base_id, data_deletion_policy="DELETE",
            data_source_configuration=bedrock.CfnDataSource.DataSourceConfigurationProperty(
                type="S3", s3_configuration=bedrock.CfnDataSource.S3DataSourceConfigurationProperty(
                    bucket_arn=bucket.bucket_arn, bucket_owner_account_id=self.account)),
            vector_ingestion_configuration=bedrock.CfnDataSource.VectorIngestionConfigurationProperty(
                chunking_configuration=bedrock.CfnDataSource.ChunkingConfigurationProperty(
                    chunking_strategy="FIXED_SIZE", fixed_size_chunking_configuration=bedrock.CfnDataSource.FixedSizeChunkingConfigurationProperty(
                        max_tokens=300, overlap_percentage=15))))
        ds.node.add_dependency(upload)

        sync = lambda_.Function(
            self, "SyncFn", function_name=rname("kb-sync"), runtime=lambda_.Runtime.PYTHON_3_12, architecture=lambda_.Architecture.ARM_64,
            handler="tools.kb_sync_handler.handler", code=lambda_.Code.from_asset(str(ROOT / "build" / "tools")),
            timeout=Duration.minutes(10), memory_size=256,
            log_group=logs.LogGroup(self, "SyncLogs", log_group_name=f"/aws/lambda/{rname('kb-sync')}", retention=logs.RetentionDays.ONE_WEEK,
                                    removal_policy=RemovalPolicy.DESTROY),
            environment={"KNOWLEDGE_BASE_ID": kb.attr_knowledge_base_id, "DATA_SOURCE_ID": ds.attr_data_source_id, "DOCS_HASH": docs_hash})
        sync.add_to_role_policy(iam.PolicyStatement(
            actions=["bedrock:StartIngestionJob", "bedrock:GetIngestionJob"], resources=[kb.attr_knowledge_base_arn]))
        trigger = triggers.Trigger(self, "SyncTrigger", handler=sync, timeout=Duration.minutes(10),
                                   invocation_type=triggers.InvocationType.REQUEST_RESPONSE)
        trigger.node.add_dependency(ds)

        self.kb_id, self.kb_arn = kb.attr_knowledge_base_id, kb.attr_knowledge_base_arn
        self.sync_trigger = trigger
        ssm.StringParameter(self, "P-kb", parameter_name=ssm_key("knowledge_base_id"), string_value=self.kb_id)
        CfnOutput(self, "KnowledgeBaseId", value=self.kb_id)
        CfnOutput(self, "DocsBucket", value=bucket.bucket_name)
