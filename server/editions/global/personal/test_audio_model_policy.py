# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from guduu_personal.privacy import privacy_av_transport as transport


class AudioModelPolicyTests(unittest.TestCase):
    def test_managed_policy_and_environment_precedence(self):
        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ):
            os.environ.pop("GUDUU_PRIVACY_AUDIO_MODELS", None)
            path = Path(root) / "models"
            with patch.object(transport, "AUDIO_MODEL_POLICY", path):
                self.assertFalse(transport.audio_model("example"))
                path.write_text("example")
                self.assertTrue(transport.audio_model("example"))
                self.assertFalse(transport.audio_model("example-other"))
                os.environ["GUDUU_PRIVACY_AUDIO_MODELS"] = ""
                self.assertFalse(transport.audio_model("example"))
                del os.environ["GUDUU_PRIVACY_AUDIO_MODELS"]
                path.write_bytes(b"x" * 4097)
                self.assertFalse(transport.audio_models())
                path.write_bytes(b"\xff")
                self.assertFalse(transport.audio_models())
                path.unlink()
                other = path.with_name("elsewhere")
                other.write_text("example")
                path.symlink_to(other)
                self.assertFalse(transport.audio_models())
