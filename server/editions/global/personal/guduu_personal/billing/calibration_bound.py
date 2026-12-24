# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Self-hosted stand-in: this server has no official price calibration."""
class ShadowQuote:
    """No caller can create a calibration quote."""

    def __init__(self, *_args, **_kwargs):
        raise ValueError('BILLING_NOT_INCLUDED')
