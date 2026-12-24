# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""AI usage v1 is provider metadata, not a billing receipt."""
def normalize(value):
    if type(value) is not dict or set(value) != {'input_tokens', 'output_tokens', 'total_tokens'}:
        return None
    if any(type(v) is not int or not 0 <= v <= 10**12 for v in value.values()):
        return None
    if value['total_tokens'] != value['input_tokens'] + value['output_tokens']:
        return None
    return dict(value)


def call_with_usage(provider, url, data):
    provider.reported_usage = None
    transport = provider.factory.transport
    if not callable(getattr(transport, 'post_with_usage', None)):
        return transport.post(url, data)
    result, usage = transport.post_with_usage(url, data)
    provider.reported_usage = normalize(usage)
    return result
