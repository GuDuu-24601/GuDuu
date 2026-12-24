# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Read the managed activation policy from the operator's read-only platform mount."""
import os
import stat
from pathlib import Path

_POLICY = '/platform/privacy-required-v1'
_BRIDGE = '/dev/shm/guduu-privacy-bridge-token'

def _managed(path):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return False
    except OSError as error:
        raise RuntimeError('LOCAL_PRIVACY_CONFIGURATION_INVALID') from error
    with os.fdopen(fd, 'rb') as policy:
        info = os.fstat(policy.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0
                or info.st_mode & 0o022 or policy.read(4) != b'v1\n'):
            raise RuntimeError('LOCAL_PRIVACY_CONFIGURATION_INVALID')
    return True

# A running worker cannot silently downgrade if the policy file disappears.
MANAGED = _managed(_POLICY)

def setting(name):
    return '1' if MANAGED else os.environ.get(name, '0')

def bridge_file():
    return _BRIDGE if MANAGED else os.environ.get('GUDUU_PRIVACY_GATEWAY_TOKEN_FILE')

def broker_path(kind):
    if kind not in ('office', 'media'):
        raise ValueError('UNKNOWN_CONVERTER')
    override = os.environ.get('GUDUU_' + kind.upper() + '_BROKER_SOCKET')
    if override is not None or not MANAGED:
        return override or ''
    directory = Path('/platform/privacy-converters-v1')
    try:
        info = directory.lstat()
        endpoint = directory / (kind + '.sock')
        if (stat.S_ISDIR(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o022
                and stat.S_ISSOCK(endpoint.lstat().st_mode)):
            return str(endpoint)
    except OSError:
        pass
    return ''
