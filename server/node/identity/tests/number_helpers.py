# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Isolated signed pool fixture; never used by runtime installation."""
import tempfile
from pathlib import Path
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from guduu_node_identity.number_registry import NumberRegistry
from guduu_node_identity.number_pool import install_pool

def seed_pool(engine, node='test', count=30):
    with tempfile.TemporaryDirectory() as tmp:
        registry=NumberRegistry(Path(tmp)/'registry.db');registry.install()
        key=Ed25519PrivateKey.generate()
        envelope=registry.issue(node,'fixture',count,key.private_bytes_raw())
        install_pool(engine,envelope,node,key.public_key().public_bytes_raw())
