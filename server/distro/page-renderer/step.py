# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Pass one frame from `docker exec` to the browser session in the same container."""
import socket
import sys
import time

from session import PATH, VIEW_PATH
from wire import read, write

request = read(sys.stdin.buffer)
end = time.monotonic() + 20
with socket.socket(socket.AF_UNIX) as stream:
    while True:
        try:
            stream.connect(VIEW_PATH if request.get('op') == 'view' else PATH)
            break
        except OSError:
            # The browser needs a moment after the container starts.
            if request.get('op') != 'open' or time.monotonic() > end:
                raise
            time.sleep(.2)
    stream.settimeout(50)
    with stream.makefile('rwb') as pipe:
        write(pipe, request)
        write(sys.stdout.buffer, read(pipe))
