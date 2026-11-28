"""AgentCore Memory + Bedrock Guardrail for this student's assistant (previously created by scripts/provision_ai.py)."""
from __future__ import annotations

from aws_cdk import CfnOutput, Stack
from aws_cdk import aws_bedrock as bedrock
from aws_cdk import aws_bedrockagentcore as agentcore
from aws_cdk import aws_ssm as ssm
from constructs import Construct

from common.ai_resources import ssm_key
from common.config import prefix, rname

BLOCKED_IN = "Sorry, I can't help with that. I can help with shopping, orders, shipping and returns."
BLOCKED_OUT = "Sorry, I can't share that. Is there something else I can help you shop for?"


class AiStack(Stack):
    def __init__(self, scope: Construct, cid: str, **kw) -> None:
        super().__init__(scope, cid, **kw)

        S = agentcore.CfnMemory
        self.memory = agentcore.CfnMemory(
            self, "Memory", name=prefix().replace("-", "_") + "_memory", event_expiry_duration=90,
            description=f"Conversation + customer memory for {prefix()}",
            memory_strategies=[
                S.MemoryStrategyProperty(summary_memory_strategy=S.SummaryMemoryStrategyProperty(
                    name="SessionSummarizer", namespace_templates=["/summaries/{actorId}/{sessionId}/"])),
                S.MemoryStrategyProperty(user_preference_memory_strategy=S.UserPreferenceMemoryStrategyProperty(
                    name="PreferenceLearner", namespace_templates=["/preferences/{actorId}/"])),
                S.MemoryStrategyProperty(semantic_memory_strategy=S.SemanticMemoryStrategyProperty(
                    name="FactExtractor", namespace_templates=["/facts/{actorId}/"])),
            ])

        G = bedrock.CfnGuardrail
        self.guardrail = bedrock.CfnGuardrail(
            self, "Guardrail", name=rname("guardrail"), description=f"Safety rules for the {prefix()} shopping assistant",
            blocked_input_messaging=BLOCKED_IN, blocked_outputs_messaging=BLOCKED_OUT,
            content_policy_config=G.ContentPolicyConfigProperty(filters_config=[
                G.ContentFilterConfigProperty(type=t, input_strength="HIGH", output_strength="HIGH")
                for t in ("HATE", "INSULTS", "SEXUAL", "VIOLENCE", "MISCONDUCT")
            ] + [G.ContentFilterConfigProperty(type="PROMPT_ATTACK", input_strength="HIGH", output_strength="NONE")]),
            topic_policy_config=G.TopicPolicyConfigProperty(topics_config=[G.TopicConfigProperty(
                name="professional-advice", type="DENY",
                definition="Medical, legal, tax or investment advice, or diagnosing health conditions or injuries.",
                examples=["Should I take ibuprofen for my blister?", "Can I sue the manufacturer?", "Which stocks should I buy?"])]),
            # Card numbers and credentials must never travel through chat; checkout never needs them.
            sensitive_information_policy_config=G.SensitiveInformationPolicyConfigProperty(pii_entities_config=[
                G.PiiEntityConfigProperty(type=t, action="BLOCK")
                for t in ("CREDIT_DEBIT_CARD_NUMBER", "CREDIT_DEBIT_CARD_CVV", "US_SOCIAL_SECURITY_NUMBER", "PASSWORD", "AWS_SECRET_KEY")]))
        version = bedrock.CfnGuardrailVersion(self, "GuardrailVersion", guardrail_identifier=self.guardrail.attr_guardrail_id, description="deployed with the stack")
        self.memory_id = self.memory.attr_memory_id
        self.guardrail_id = self.guardrail.attr_guardrail_id
        self.guardrail_version = version.attr_version

        for name, value in (("memory_id", self.memory_id), ("guardrail_id", self.guardrail_id), ("guardrail_version", self.guardrail_version)):
            ssm.StringParameter(self, f"P-{name}", parameter_name=ssm_key(name), string_value=value)
            CfnOutput(self, f"Out-{name}", value=value)
