from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from homeassistant.core import HomeAssistant
from homeassistant.helpers.typing import ConfigType

if TYPE_CHECKING:
    from .models import Field_device, Queued_service_call


ha: HomeAssistant | None = None
configuration: ConfigType | None = None
unprocessed_requests: "asyncio.Queue[Queued_service_call]" = asyncio.Queue(maxsize=100)
_active_queue_worker = None
field_dev_list: list["Field_device"] = []

_request_id_counter: int = 0            # request ID used to identify requests when respondign to field device
_pending_requests: dict[int, int] = {}  # Maps request hash -> request ID
_active_request_ids: set[int] = set()   # IDs currently in use

