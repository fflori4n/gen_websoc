from __future__ import annotations

import asyncio
import datetime
import logging
import time
from typing import Any

from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError

from .internal_var import unprocessed_requests, _active_queue_worker, _request_id_counter, _active_request_ids, _pending_requests
from .models import Field_device, Field_sensor, Queued_service_call
from .types_a_consts import ServiceType
from .state import request_worker

from time import perf_counter_ns

_LOGGER = logging.getLogger(__name__)

def generate_request_id() -> int:
    global _request_id_counter

    while True:
        _request_id_counter = (_request_id_counter + 1) & 0xFFFFFFFF

        if _request_id_counter == 0:
            _request_id_counter = 1

        if _request_id_counter not in _active_request_ids:
            return _request_id_counter

def validate_service_request(service_obj: ServiceCall, check_dev_exists: bool):
    field_device_name = service_obj.service[: service_obj.service.rfind(".")]

    try:
        Field_device.get_field_device_from_list(field_device_name)
    except Exception as e:
        raise HomeAssistantError(e)

    try:
        service_data = dict(service_obj.data)
    except Exception:
        raise HomeAssistantError("service data is not parsable")

    return field_device_name, service_data


async def service_call_enqueue_and_respond(service_obj: ServiceCall) -> dict:
    global _pending_requests, _active_request_ids, _active_queue_worker

    start = perf_counter_ns()

    try:
        service_type = ServiceType(service_obj.service.split(".", 1)[1])
    except ValueError:
        raise HomeAssistantError(f"Unknown service: {service_obj.service}")

    field_device_name, service_data = validate_service_request(service_obj, check_dev_exists=True)

    t1 = perf_counter_ns()

    request = Queued_service_call(
        req_type=service_type,
        device=field_device_name,
        payload=service_data,
        request_id=0,
        timestamp=datetime.datetime.now(),
    )

    # Check for duplicate requests
    existing_id = _pending_requests.get(request.obj_hash)

    t3 = perf_counter_ns()
    if existing_id is not None:
        _LOGGER.debug(f"This request is already in queue with  HASH: {request.obj_hash}, ID: {request.request_id}")
        _LOGGER.debug("HA service handler: validation=%dus deduplicate=%dus enqueue=%dus  total=%dus",
                (t1 - start) // 1000,
                (t3 - t1) // 1000,
                0,
                (t3 - start) // 1000,
        )
        
        return {
            "status": "accepted",
            "request_id": existing_id,
        }

    t2 = perf_counter_ns()

    request.request_id = generate_request_id()

    try:
        unprocessed_requests.put_nowait(request)

    except asyncio.QueueFull:
        raise HomeAssistantError("Failed to insert into unprocessed_requests queue")

    # This is a new request, track it internally, and save it's hash - request_id
    _LOGGER.debug(f"New request created with HASH: {request.obj_hash}, ID: {request.request_id}")
    _pending_requests[request.obj_hash] = request.request_id
    _active_request_ids.add(request.request_id)

    # We got new a new request, if queue worker is not running, start it now.
    if _active_queue_worker is None or _active_queue_worker.done():
        _active_queue_worker = service_obj.hass.async_create_task(request_worker(service_obj.hass))

    t3 = perf_counter_ns()
    
    _LOGGER.debug("HA service handler: validation=%dus deduplicate=%dus enqueue=%dus  total=%dus",
        (t1 - start) // 1000,
        (t2 - t1) // 1000,
        (t3 - t2) // 1000,
        (t3 - start) // 1000,
    )

    return {
        "status": "accepted",
        "request_id": request.request_id,
    }