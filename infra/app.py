#!/usr/bin/env python3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import aws_cdk as cdk  # noqa: E402

from common.config import cfg, prefix  # noqa: E402
from infra.stacks.agents_stack import AgentsStack  # noqa: E402
from infra.stacks.ai_stack import AiStack  # noqa: E402
from infra.stacks.database_stack import DatabaseStack  # noqa: E402
from infra.stacks.knowledge_stack import KnowledgeStack  # noqa: E402
from infra.stacks.tools_stack import ToolsStack  # noqa: E402
from infra.stacks.web_stack import WebStack  # noqa: E402

app = cdk.App()
env = cdk.Environment(region=cfg()["region"])  # account comes from your AWS credentials
database = DatabaseStack(app, f"{prefix()}-db", env=env)
tools = ToolsStack(app, f"{prefix()}-tools", database=database, env=env)
tools.add_dependency(database)
ai = AiStack(app, f"{prefix()}-ai", env=env)
knowledge = KnowledgeStack(app, f"{prefix()}-kb", env=env)
agents = AgentsStack(app, f"{prefix()}-agents", tools=tools, ai=ai, knowledge=knowledge, env=env)
web = WebStack(app, f"{prefix()}-web", agents=agents, env=env)
cdk.Tags.of(app).add("App", cfg()["app_name"])
cdk.Tags.of(app).add("Owner", cfg()["owner"])  # IAM permissions, cost reports and the destroy sweep all key on this tag
app.synth()
