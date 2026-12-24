# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""僅限本機開發：把驗證碼寫入文件，代替真實郵件投遞。

只在 issuer 為本機回環地址時允許啟動，防止誤用於任何對外節點。
用法（容器內）：gunicorn 'dev_delivery:dev_app()'
"""

from __future__ import annotations

import fcntl
import json
import os
import socket
import threading
from urllib.parse import urlsplit

from guduu_node_identity.serve import build_app, load_config

_LOOPBACK = {"localhost", "127.0.0.1", "::1"}


class FileDelivery:
    def __init__(self, path: str) -> None:
        self._path = path

    def send_verification(self, channel: str, to: str, code: str, purpose: str) -> None:
        line = json.dumps({"channel": channel, "to": to, "code": code, "purpose": purpose}) + "\n"
        fd = os.open(self._path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            os.write(fd, line.encode("utf-8"))
        finally:
            os.close(fd)


def _copy(source, target):
    try:
        while data := source.recv(65536):
            target.sendall(data)
        target.shutdown(socket.SHUT_WR)
    except OSError:
        pass


def _forward_matrix(listener):
    while True:
        client, _ = listener.accept()
        try:
            upstream = socket.create_connection(("synapse", 8008), timeout=10)
        except OSError:
            client.close()
            continue
        upstream.settimeout(None)
        for pair in ((client, upstream), (upstream, client)):
            threading.Thread(target=_copy, args=pair, daemon=True).start()


def dev_app():
    config = load_config(os.environ["GUDUU_IDENTITY_CONFIG"])
    if urlsplit(config["issuer"]).hostname not in _LOOPBACK:
        raise SystemExit("開發投遞只允許本機回環 issuer")
    # The workspace service accepts plain HTTP on loopback only, so forward loopback to Synapse here.
    threading.Thread(target=_forward_matrix, args=(socket.create_server(("127.0.0.1", 8008)),), daemon=True).start()
    return build_app(config, message_delivery=FileDelivery(os.environ["GUDUU_DEV_CODES_FILE"]))
