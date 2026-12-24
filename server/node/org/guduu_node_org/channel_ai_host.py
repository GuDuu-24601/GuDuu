# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Explicit host assembly. Neither import nor schema inspection calls a model."""
from sqlalchemy import inspect


def validate_config(value):
    if (type(value) is not dict or not {'rooms', 'default_model', 'max_turns'} <= set(value)
            or set(value) - {'rooms', 'default_model', 'max_turns', 'personal_channels'}
            or type(value.get('personal_channels', False)) is not bool
            or type(value['rooms']) is not list or not 0 <= len(value['rooms']) <= 100
            or (not value['rooms'] and not value.get('personal_channels', False))
            or any(type(r) is not str or not r.startswith('!') or len(r) > 255 for r in value['rooms'])
            or len(set(value['rooms'])) != len(value['rooms'])
            or type(value['default_model']) is not str or not value['default_model'].strip() or len(value['default_model']) > 200
            or type(value['max_turns']) is not int or not 1 <= value['max_turns'] <= 100):
        raise ValueError('Explicit channel AI scopes, model and turn budget required')
    return value


def assemble(associations, settings, config, *, personal_control_origin=None):
    if config is None:
        return None
    config = validate_config(config)
    if settings is None:
        raise ValueError('Channel AI requires model settings')
    from .channel_ai_schema import metadata as conversations
    from .personal_ai_schema import metadata as personal
    inspector = inspect(associations.service.engine)
    for table in [*conversations.sorted_tables, *personal.sorted_tables]:
        if not inspector.has_table(table.name) or not set(table.columns.keys()).issubset({c['name'] for c in inspector.get_columns(table.name)}):
            raise ValueError('Channel AI schema must be explicitly installed')
    from .workspace_channel_task import WorkspaceChannelTasks
    from .channel_ai_authority import ChannelAIAuthority
    from .channel_ai_models import ChannelModels, ChannelTaskSettings
    from .channel_ai_conversation import ChannelAIConversation
    from .channel_ai_execution import ChannelAIExecution
    from .personal_ai_tasks import PersonalAITasks
    from .workspace_task_planner import WorkspaceTaskPlanner
    from .workspace_task_run import WorkspaceTaskRun
    from .channel_ai_service import ChannelAIService
    tasks = WorkspaceChannelTasks(associations)
    authority = ChannelAIAuthority(tasks)
    arguments = dict(default_model=config['default_model'], allowed_rooms=config['rooms'])
    organization_settings = ChannelTaskSettings(settings, **arguments)
    personal_settings = ChannelTaskSettings(settings, personal=True,
        personal_channels=config.get('personal_channels', False), **arguments)
    models = ChannelModels(organization_settings, personal_settings)
    conversation = ChannelAIConversation(authority, models, settings.cipher,
        clock=associations.service.clock, max_turns=config['max_turns'])
    if personal_control_origin:
        from .channel_ai_reply_source import directory_reader, publisher, personal_revision_generator
        conversation.reply_directory = directory_reader(personal_control_origin)
        conversation.reply_publish = publisher(personal_control_origin)
        conversation.reply_generate = personal_revision_generator(personal_control_origin)
        from .channel_ai_reply_source import personal_coding_client
        conversation.coding_request = personal_coding_client(personal_control_origin)
        from .channel_ai_reply_source import personal_agent_budget
        conversation.agent_budget = personal_agent_budget(personal_control_origin)
        conversation.agent_generate = personal_revision_generator(personal_control_origin, action="task_agent_generate", timeout=240)
        conversation.task_generate = personal_revision_generator(personal_control_origin, action="task_conversation_generate", timeout=240)
    planner = WorkspaceTaskPlanner(tasks, organization_settings)
    runner = WorkspaceTaskRun(planner)
    personal_tasks = PersonalAITasks(authority)
    personal_planner = WorkspaceTaskPlanner(personal_tasks, personal_settings)
    personal_planner.table_map = personal_tasks.table_map
    personal_runner = WorkspaceTaskRun(personal_planner)
    personal_runner.table_map = personal_tasks.table_map
    from .channel_ai_task_control import personal_control_reader
    control = personal_control_reader(personal_control_origin) if personal_control_origin else None
    service = ChannelAIService(conversation, ChannelAIExecution(conversation, runner, personal_runner, personal_control=control))
    from .channel_ai_agent_schema import jobs, health, inbox
    if all(inspector.has_table(t.name) for t in (jobs,health)):
        from .channel_ai_agent import PersonalTaskAgent
        service.agent = PersonalTaskAgent(service)
    service.task_inbox_available = inspector.has_table(inbox.name)
    # Main AI control services answer 503 until their tables are installed explicitly.
    from .main_ai_escalations import MainAIEscalations
    from .main_ai_broker import MainAIBroker
    service.escalations = MainAIEscalations(service)
    service.broker = MainAIBroker(service)
    from .main_ai_supervisor import MainAISupervisor
    service.supervisor = MainAISupervisor(service)
    from .main_ai_connectors import MainAIConnectors
    service.connectors = MainAIConnectors(service)
    # Only read-only connector operations are wired into scans and the broker.
    service.supervisor.register_adapter('connector.email', service.connectors.supervisor_email_adapter)
    service.supervisor.register_adapter('connector.github', service.connectors.supervisor_github_adapter)
    service.broker.register_executor('connector.github', service.connectors.broker_github_executor)
    service.broker.register_executor('connector.email', service.connectors.broker_email_executor)
    service.broker.register_executor('connector.mcp', service.connectors.broker_mcp_executor)
    from .main_ai_harness import MainAIHarness
    service.harness = MainAIHarness(service)
    return service
