# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
from __future__ import annotations

import asyncio

from app.healthchecks import ping


def test_ping_empty_url_is_noop():
    assert asyncio.run(ping("")) is None
