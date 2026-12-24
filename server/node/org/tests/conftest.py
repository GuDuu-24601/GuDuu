# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import os
import uuid
import pytest
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.schema import CreateSchema, DropSchema
from guduu_identity.address import encode_address
from guduu_node_org import Actor, OrganizationService, install_schema


@pytest.fixture
def org_engine(tmp_path):
    url = os.environ.get("GUDUU_ORG_TEST_DATABASE_URL")
    if not url:
        engine = create_engine(f"sqlite:///{tmp_path / 'org.db'}", connect_args={"timeout": 10})
        yield engine
        engine.dispose()
        return
    if not url.startswith("postgresql+psycopg://"):
        raise ValueError("Organization test database must be PostgreSQL")
    admin = create_engine(url)
    schema = "org_test_" + uuid.uuid4().hex
    with admin.begin() as conn:
        conn.execute(CreateSchema(schema))
    engine = create_engine(make_url(url).update_query_dict({"options": f"-csearch_path={schema}"}))
    try:
        yield engine
    finally:
        engine.dispose()
        with admin.begin() as conn:
            conn.execute(DropSchema(schema, cascade=True))
        admin.dispose()


@pytest.fixture
def setup(org_engine):
    engine = org_engine
    install_schema(engine)
    owner, member, stranger, agent = [encode_address(bytes([n]) * 20) for n in range(1, 5)]
    identities = {owner: "person", member: "person", stranger: "person", agent: "ai"}
    clock = [1800000000]
    service = OrganizationService(engine, namespace="test-node", subject_kind=identities.get, clock=lambda: clock[0])
    yield service, Actor(owner), Actor(member), Actor(stranger), agent, identities, clock
    engine.dispose()
