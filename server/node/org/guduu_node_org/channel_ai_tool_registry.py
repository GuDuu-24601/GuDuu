# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Scoped task tools and on-demand product skills.

Architecture reference: OpenMausBot's skill index + validated tool catalog + actual
receipts. This is a GuDuu adapter, not an OpenMausBot server or a public MCP endpoint.
All calls happen inside PersonalTaskAgent's lease and live authorization checks.
Document writes return an encrypted checkpoint. Coding calls delegate to the
actor-bound isolated workspace API; no tool runs code on the application host
or accepts an actor/channel supplied by the model.
"""
import hashlib
import json
from pathlib import Path

from .channel_ai_agent_tools import ToolError, calculate, read_url

SKILLS = {
    'guduu-task': 'Execute the approved task and review actual progress.',
    'guduu-artifacts': 'Read, write, append and revise immutable task documents.',
    'guduu-coding': 'Use the owner-connected cloud coding workspace and actual terminal receipts.',
    'guduu-context': 'Read effective references, calculate and read supplied URLs.',
}
ROOT = Path(__file__).with_name('agent_skills')


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def skill(name):
    if name not in SKILLS:
        raise ToolError('skill_not_available')
    content = (ROOT / name / 'SKILL.md').read_text()
    if len(content.encode()) > 6000:
        raise ToolError('skill_size_limit')
    return dict(name=name, description=SKILLS[name], content=content,
                sha256=hashlib.sha256(content.encode()).hexdigest())


def text(limit=2000, minimum=0):
    return {'type': 'string', 'minLength': minimum, 'maxLength': limit}


OFFSET = {'type': 'integer', 'minimum': 0, 'maximum': 48000}
ID = text(32, 32)
HASH = text(64, 64)
# One registry governs both model discovery and execution validation.
TOOLS = {
    'guduu.tools.list': ('List executable tools with input schemas, four per page.', {'offset': OFFSET}, []),
    'guduu.skills.list': ('List available task skills.', {}, []),
    'guduu.skills.read': ('Read a named skill before using its workflow.', {'name': text(40, 1)}, ['name']),
    'guduu.task.status': ('Read the approved task, remaining plan and recent receipts.', {}, []),
    'guduu.channel.describe': ('Read this task channel; no other channel access.', {}, []),
    'guduu.artifacts.list': ('List saved documents with IDs and hashes, paginated.', {'offset': OFFSET}, []),
    'guduu.artifacts.read': ('Read a saved document page.', {'id': ID, 'offset': OFFSET}, ['id']),
    'guduu.artifacts.write': ('Save outer content as a new Markdown document.', {'title': text(200, 1)}, ['title']),
    'guduu.artifacts.patch': ('Create a version replacing one exact before with outer content.',
                            {'id': ID, 'sha256': HASH, 'before': text(1000, 1), 'title': text(200, 1)}, ['id', 'sha256', 'before', 'title']),
    'guduu.artifacts.revise': ('Create a complete coherent replacement version, preserving its parent unchanged.',
                             {'id': ID, 'sha256': HASH, 'title': text(200, 1)}, ['id', 'sha256', 'title']),
    'guduu.artifacts.append': ('Create a version appending outer content to a document.',
                             {'id': ID, 'sha256': HASH, 'title': text(200, 1)}, ['id', 'sha256', 'title']),
    'guduu.context.search': ('Search effective channel references; empty query lists all.', {'query': text(300), 'offset': OFFSET}, ['query']),
    'guduu.context.read': ('Read an effective reference by its exact returned key.', {'key': text(160, 1), 'offset': OFFSET}, ['key']),
    'guduu.coding.status': ('Read the connected coding workspace and recent real command output.', {}, []),
    'guduu.coding.terminal': ('Execute a shell command in the owner-connected isolated project workspace; never on GuDuu servers.', {'command': text(6000, 1)}, ['command']),
    'guduu.coding.resume': ('Resume the already-connected workspace within live membership and daily time allowance.', {}, []),
    'guduu.coding.stop': ('Stop all workspace processes, keeping project files.', {}, []),
    'guduu.calculate': ('Calculate numeric arithmetic.', {'expression': text(1000, 1)}, ['expression']),
    'guduu.read_url': ('Read a public HTTPS URL supplied by the task owner.', {'url': text(1800, 1)}, ['url']),
}


def catalog():
    return [dict(name=name, description=description,
                 inputSchema=dict(type='object', additionalProperties=False,
                                  properties=properties, required=required),
                 effect='workspace' if name in {'guduu.coding.terminal','guduu.coding.resume','guduu.coding.stop'} else 'task_document' if name in WRITES else 'read')
            for name, (description, properties, required) in TOOLS.items()]


WRITES = {'guduu.artifacts.write', 'guduu.artifacts.patch', 'guduu.artifacts.append', 'guduu.artifacts.revise'}


def version():
    return hashlib.sha256(encode([catalog(), [skill(n)['sha256'] for n in SKILLS],
                                 hashlib.sha256(Path(__file__).read_bytes()).hexdigest()]).encode()).hexdigest()


def index():
    return [dict(name=name, description=description) for name, description in SKILLS.items()]


def tool_index():
    return [dict(name=name, arguments=required,
                 optional=[key for key in props if key not in required])
            for name, (_, props, required) in TOOLS.items()]


def validate(call):
    if type(call) is not dict or set(call) != {'name', 'arguments'}:
        raise ToolError('invalid_tool_call')
    name, args = call['name'], call['arguments']
    if type(name) is not str or name not in TOOLS:
        raise ToolError('tool_not_available')
    _, properties, required = TOOLS[name]
    if type(args) is not dict or set(args) - set(properties) or set(required) - set(args):
        raise ToolError('invalid_tool_arguments')
    for key, value in args.items():
        spec = properties[key]
        if spec['type'] == 'string':
            if type(value) is not str or not spec['minLength'] <= len(value) <= spec['maxLength'] or '\x00' in value:
                raise ToolError('invalid_tool_arguments')
        elif type(value) is not int or not spec['minimum'] <= value <= spec['maximum']:
            raise ToolError('invalid_tool_arguments')
    return name, args


def decode_call(value):
    def unique(pairs):
        result = {}
        for key, item in pairs:
            if key in result:
                raise ToolError('duplicate_tool_argument')
            result[key] = item
        return result
    return json.loads(value, object_pairs_hook=unique)


def documents(data):
    # Older runs did not record kind; only actual draft/final output counts as a
    # document. Already authorized cross-run references retain their original IDs.
    values = [a for a in data.get('references', []) if a.get('kind', 'document') == 'document']
    values += [s['artifact'] for s in data['steps'] if s.get('artifact') and
               s['artifact'].get('kind', 'document' if s['tool'] in ('draft', 'finish') else 'receipt') == 'document']
    return list({a['id']: a for a in values}.values())


def page(value, offset):
    if offset > len(value):
        raise ToolError('invalid_offset')
    end = offset + 2400
    return dict(text=value[offset:end], offset=offset, length=len(value),
                next_offset=end if end < len(value) else None)


def references(context):
    values = []
    for key in ('space_rules', 'project_rules'):
        if context.get(key):
            values.append(dict(key=key, title=key, content=context[key]))
    for kind in ('rule_posts', 'knowledge'):
        for item in context.get(kind, []):
            values.append(dict(key=kind + ':' + str(item.get('source', '')) + ':' + item['id'],
                               title=item['title'], content=item['content']))
    return values


def execute(call, content, data, *, read_context, describe_channel, coding=None):
    """Return a receipt and optional new document. Caller assigns ID and commits."""
    name, args = validate(call)
    if name.startswith('guduu.coding.'):
        if coding is None:raise ToolError('coding_not_connected')
        if name in ('guduu.coding.terminal','guduu.coding.resume') and 'guduu-coding' not in data.get('loaded_skills',[]):
            raise ToolError('read_coding_skill_first')
        result=coding(name,args)
        if result.get('error'):raise ToolError(result['error'])
        return result,None
    if name == 'guduu.tools.list':
        rows = catalog(); offset = args.get('offset', 0)
        return dict(tools=rows[offset:offset+4], next_offset=offset+4 if offset+4 < len(rows) else None), None
    if name == 'guduu.skills.list':
        return {'skills': index()}, None
    if name == 'guduu.skills.read':
        return skill(args['name']), None
    if name == 'guduu.task.status':
        return dict(plan=data['plan'], phase=data['phase'], remaining=data['remaining'],
                    completed_steps=len(data['steps']), notes=data['notes'],
                    recent=[{k: s.get(k) for k in ('title', 'tool', 'status', 'error')} for s in data['steps'][-8:]]), None
    if name == 'guduu.channel.describe':
        return describe_channel(), None
    if name == 'guduu.artifacts.list':
        rows = documents(data); offset = args.get('offset', 0)
        return dict(documents=[{k: a.get(k) for k in ('id', 'title', 'sha256', 'parent')} for a in rows[offset:offset+12]],
                    total=len(rows), next_offset=offset+12 if offset+12 < len(rows) else None), None
    if name.startswith('guduu.artifacts.'):
        source = None
        if name != 'guduu.artifacts.write':
            source = next((a for a in documents(data) if a['id'] == args['id']), None)
            if source is None:
                raise ToolError('artifact_not_found')
        if name == 'guduu.artifacts.read':
            return dict(id=source['id'], title=source['title'], sha256=source['sha256'],
                        **page(source['content'], args.get('offset', 0))), None
        if source and (source['sha256'] != args['sha256'] or
                       hashlib.sha256(source['content'].encode()).hexdigest() != args['sha256']):
            raise ToolError('artifact_version_changed')
        value = content
        if name == 'guduu.artifacts.patch':
            if source['content'].count(args['before']) != 1:
                raise ToolError('patch_requires_one_exact_match')
            value = source['content'].replace(args['before'], content, 1)
        elif name == 'guduu.artifacts.append':
            value = source['content'] + content
        # Preserve the deployed client contract: larger packages use named parts.
        if not value.strip() or len(value) > 10000:
            raise ToolError('document_size_limit')
        document = dict(title=args['title'], content=value, kind='document', parent=source['id'] if source else None,
                        sha256=hashlib.sha256(value.encode()).hexdigest())
        return dict(saved=True, title=args['title'], sha256=document['sha256'], length=len(value)), document
    if name.startswith('guduu.context.'):
        revision, context = read_context(); rows = references(context)
        if name == 'guduu.context.read':
            ref = next((r for r in rows if r['key'] == args['key']), None)
            if ref is None:
                raise ToolError('reference_not_available')
            return dict(key=ref['key'], title=ref['title'], revision=revision,
                        **page(ref['content'], args.get('offset', 0))), None
        query = args['query'].casefold(); offset = args.get('offset', 0)
        matches = [r for r in rows if query in (r['title'] + '\n' + r['content']).casefold()]
        return dict(revision=revision, matches=[dict(key=r['key'], title=r['title'], excerpt=r['content'][:240]) for r in matches[offset:offset+8]],
                    total=len(matches), next_offset=offset+8 if offset+8 < len(matches) else None), None
    if name == 'guduu.calculate':
        return dict(expression=args['expression'], result=calculate(args['expression'])), None
    if name == 'guduu.read_url':
        return read_url(args['url'], data['allowed_urls']), None
    raise ToolError('tool_not_available')
