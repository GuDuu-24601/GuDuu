# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Local discoverability directory; explicit installation, no credentials or email copies."""
import unicodedata
from sqlalchemy import MetaData, Table, Column, String, Boolean, Integer, select, insert, update, inspect
from sqlalchemy.exc import IntegrityError
from . import schema

metadata = MetaData()
people = Table('identity_people', metadata,
    Column('address', String(44), primary_key=True),
    Column('number', String(12), nullable=False, unique=True),
    Column('nickname', String(64), nullable=False),
    Column('nickname_key', String(2048), nullable=False, index=True),
    Column('name_search', Boolean, nullable=False, default=True),
    Column('email_search', Boolean, nullable=False, default=False),
    Column('revision', Integer, nullable=False, default=1))


introductions = Table('identity_personal_introductions', metadata,
    Column('address', String(44), primary_key=True),
    Column('bio', String(280), nullable=False),
    Column('revision', Integer, nullable=False))


def normalize_name(value):
    return unicodedata.normalize('NFKC', value).casefold()


def ensure_person(conn, address, name):
    # Older installations retain login compatibility until the operator installs the table.
    if not inspect(conn).has_table(people.name):
        return None
    existing = conn.execute(select(people).where(people.c.address == address)).mappings().first()
    if existing:
        return dict(existing)
    from .number_pool import allocate
    # Lock the owning account so concurrent profile reads cannot consume twice.
    conn.execute(select(schema.account.c.address).where(schema.account.c.address == address).with_for_update()).one()
    existing = conn.execute(select(people).where(people.c.address == address)).mappings().first()
    if existing:
        return dict(existing)
    number = allocate(conn, address)
    name = name.strip() or number
    conn.execute(update(schema.account).where(schema.account.c.address == address,
        schema.account.c.display_name == '').values(display_name=name))
    conn.execute(insert(people).values(address=address, number=number,
        nickname=name[:64], nickname_key=normalize_name(name[:64]), name_search=True, email_search=False, revision=1))
    return dict(conn.execute(select(people).where(people.c.address == address)).mappings().one())


def install(engine):
    metadata.create_all(engine)
    with engine.begin() as conn:
        for row in conn.execute(select(schema.account.c.address, schema.account.c.display_name).where(schema.account.c.kind == 'person')).all():
            ensure_person(conn, row.address, row.display_name)


class PeopleDirectory:
    def __init__(self, engine, server_name, allowed=lambda address: True):
        self.engine, self.server_name, self.allowed = engine, server_name, allowed

    def me(self, address):
        with self.engine.begin() as conn:
            row = conn.execute(select(schema.account).where(schema.account.c.address == address,
                schema.account.c.kind == 'person', schema.account.c.status == 'active')).mappings().one()
            result = ensure_person(conn, address, row['display_name'])
            if result is None:
                raise RuntimeError('DIRECTORY_UNAVAILABLE')
            return {k: result[k] for k in ('number', 'nickname', 'name_search', 'email_search', 'revision')}

    def save(self, address, data):
        if (type(data) is not dict or set(data) != {'nickname', 'name_search', 'email_search', 'revision'} or
                type(data['nickname']) is not str or not 1 <= len(data['nickname'].strip()) <= 64 or
                any(unicodedata.category(c).startswith('C') for c in data['nickname']) or
                type(data['name_search']) is not bool or type(data['email_search']) is not bool or
                type(data['revision']) is not int or data['revision'] < 1):
            raise ValueError('INVALID_REQUEST')
        self.me(address)
        with self.engine.begin() as conn:
            if data['email_search'] and not conn.execute(select(schema.email.c.address).where(
                    schema.email.c.address == address, schema.email.c.verified_at > 0)).first():
                raise ValueError('VERIFIED_EMAIL_REQUIRED')
            name = data['nickname'].strip()
            changed = conn.execute(update(people).where(people.c.address == address, people.c.revision == data['revision']).values(
                nickname=name, nickname_key=normalize_name(name), name_search=data['name_search'],
                email_search=data['email_search'], revision=data['revision'] + 1))
            if changed.rowcount != 1:
                raise ValueError('PROFILE_CHANGED')
        return self.me(address)

    def numbers(self, ids):
        if type(ids) is not list or not 1 <= len(ids) <= 100 or any(type(i) is not str or len(i) > 255 for i in ids):
            raise ValueError('INVALID_REQUEST')
        suffix = ':' + self.server_name
        addresses = {i[1:-len(suffix)] for i in ids if i.startswith('@') and i.endswith(suffix)}
        with self.engine.connect() as conn:
            rows = conn.execute(select(people.c.address, people.c.number).join(schema.account,
                people.c.address == schema.account.c.address).where(people.c.address.in_(addresses),
                schema.account.c.kind == 'person', schema.account.c.status == 'active')).all()
        return [{'id': '@' + row.address + suffix, 'number': row.number} for row in rows if self.allowed(row.address)]

    def search(self, actor, value):
        if not isinstance(value, str) or not 1 <= len(value.strip()) <= 255:
            raise ValueError('INVALID_QUERY')
        value = value.strip()
        source = people.join(schema.account, people.c.address == schema.account.c.address)
        query = select(people).select_from(source).where(schema.account.c.kind == 'person',
            schema.account.c.status == 'active', people.c.address != actor)
        if value.startswith('@'):
            suffix = ':' + self.server_name
            if not value.endswith(suffix):
                return []
            query = query.where(people.c.address == value[1:-len(suffix)])
        elif '@' in value:
            query = query.join(schema.email, schema.email.c.address == people.c.address).where(
                people.c.email_search.is_(True), schema.email.c.email == value.lower(), schema.email.c.verified_at > 0)
        elif value.isascii() and value.isdigit():
            if not 2 <= len(value) <= 12:
                return []
            query = query.where(people.c.number == value)
        else:
            query = query.where(people.c.name_search.is_(True), people.c.nickname_key.contains(normalize_name(value), autoescape=True))
        with self.engine.connect() as conn:
            rows = conn.execute(query.order_by(people.c.number).limit(20)).mappings().all()
        return [{'id': '@' + row['address'] + ':' + self.server_name, 'name': row['nickname'], 'number': row['number']}
                for row in rows if self.allowed(row['address'])]


    def introduction(self, address):
        with self.engine.connect() as conn:
            account = conn.execute(select(schema.account.c.address).where(schema.account.c.address == address,
                schema.account.c.kind == 'person', schema.account.c.status == 'active')).first()
            if not account or not self.allowed(address):
                raise ValueError('PROFILE_UNAVAILABLE')
            row = conn.execute(select(introductions).where(introductions.c.address == address)).mappings().first()
            return {'bio': row['bio'] if row else '', 'revision': row['revision'] if row else 0}

    def save_introduction(self, address, data):
        if (type(data) is not dict or set(data) != {'bio', 'revision'} or type(data['bio']) is not str or
                len(data['bio']) > 280 or type(data['revision']) is not int or data['revision'] < 0 or
                any(unicodedata.category(c).startswith('C') and c != '\n' for c in data['bio'])):
            raise ValueError('INVALID_REQUEST')
        self.introduction(address)
        try:
            with self.engine.begin() as conn:
                if data['revision'] == 0:
                    conn.execute(insert(introductions).values(address=address, bio=data['bio'], revision=1))
                else:
                    changed = conn.execute(update(introductions).where(introductions.c.address == address,
                        introductions.c.revision == data['revision']).values(bio=data['bio'], revision=data['revision'] + 1))
                    if changed.rowcount != 1:
                        raise ValueError('PROFILE_CHANGED')
        except IntegrityError:
            raise ValueError('PROFILE_CHANGED') from None
        return self.introduction(address)
