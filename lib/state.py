from __future__ import annotations

import asyncio
import logging
import time
import json
from datetime import datetime

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from .internal_var import ha, field_dev_list, unprocessed_requests, _active_queue_worker
from .constants import EVENT_REQUEST_RESULT
from .models import Field_device, Field_sensor, Queued_service_call
from .types_a_consts import ServiceType

_LOGGER = logging.getLogger(__name__)

def set_ha_state(ha_instance: HomeAssistant, entity_id : str, new_state, new_attributes) -> bool :

    if not ha_instance:
        raise ValueError("Function called without valid homeassistant instance")

#     if (not new_entity.name) or (not field_device.name):
#         raise ValueError("Field device or its entity has an invalid name")

    present_entity = ha_instance.states.get(entity_id)

    if (present_entity is None) or (present_entity.state != new_state) or (present_entity.attributes != new_attributes):

        ha_instance.add_job(ha_instance.states.async_set, entity_id, new_state, new_attributes or {}, False)

        # if present_entity is None:
        #     _LOGGER.debug("Create Entity: %s = %s w %s", entity_id, new_state, new_attributes or {})
        # else:
        #     _LOGGER.debug("Set Entity: %s = %s ", entity_id, new_state)
    return True

async def update_entities_from_internal_state(ha_instance: HomeAssistant):

    for field_dev in field_dev_list:
        for field_sensor in field_dev.field_sensors:
            if not field_sensor.ha_state_up_to_date:
                set_ha_state(ha_instance, f"{field_dev.name}.{field_sensor.name}", field_sensor.state, field_sensor.attributes)
                await asyncio.sleep(0)
    
        if field_dev.en_device_meta:
            for meta_entity in field_dev.meta_tag_list:
                name, state, attributes = field_dev.get_meta(meta_entity)
                if name is not None:
                    set_ha_state(ha_instance, name, state, attributes)
                    await asyncio.sleep(0)

async def reset_stale_sensors(ha: HomeAssistant, current_time: datetime):
    global _active_queue_worker

    if _active_queue_worker is not None:
        try:
            await asyncio.wait_for(asyncio.shield(_active_queue_worker),timeout=30)
        except asyncio.TimeoutError:
            _LOGGER.warning("Reset stale timed out waiting for queue worker to finish.")
            return

    for field_dev in field_dev_list:

        field_dev.numof_sensors_timeout = 0
        field_dev.numof_sensors_working = 0

        for field_sensor in field_dev.field_sensors:
            await asyncio.sleep(0)
            stale = field_sensor.clear_if_stale(current_time)
            if stale is not None:
                if stale == True:
                    field_dev.numof_sensors_working = field_dev.numof_sensors_working + 1
                else:
                    field_dev.numof_sensors_timeout = field_dev.numof_sensors_timeout  + 1
                    
def on_set_val(ha: HomeAssistant, request: Queued_service_call):

    try:
        selected_field_dev = Field_device.get_field_device_from_list(request.device)
    except Exception as e:
        raise HomeAssistantError(e)

    try:
        _LOGGER.debug("Requst ID: %d, from: %s at %s", request.request_id, request.device, request.timestamp.strftime("%Y-%m-%d %H:%M:%S"))
        _LOGGER.debug("Paylod: %s", json.dumps(request.payload, indent=2))
    except Exception as e:
        _LOGGER.debug("Error logging processed packet: %s", e)

    changed_items = ""
    for key, value in request.payload.items():
        selected_field_sensor = Field_sensor.get_field_sensor_from_list(selected_field_dev, key)
        updated = selected_field_sensor.update_loc_state(value, request.timestamp)
        if updated == True:
            changed_items += f"{selected_field_dev.name}::{selected_field_sensor.name}->{value}\n"
        else:
            changed_items += f"{selected_field_dev.name}::{selected_field_sensor.name}={value}\n"
    _LOGGER.debug("%s", changed_items)

async def route_a_process_request(ha: HomeAssistant, request: Queued_service_call) -> None:

    match request.req_type:
        case ServiceType.SET_VALUE:
            on_set_val(ha, request)
        case ServiceType.SET_TIMESTAMPED_VALUE:
            pass
        case _:
            _LOGGER.error("Failed to route %s to be processed.", request.req_type)

async def request_worker(hass: HomeAssistant):
    global _active_queue_worker

    _LOGGER.warning("Request worker running.")

    while True:

        try:
            request = await asyncio.wait_for(unprocessed_requests.get(),timeout=5.0)
        except asyncio.TimeoutError:
            _LOGGER.debug("No more requests, worker exiting")
            break
        
        status = "completed"
        error = None

        try:
            await asyncio.wait_for(route_a_process_request(hass, request),timeout=15.0)

        except asyncio.TimeoutError:
            status = "failed"
            error = "Processing request timed out"
            _LOGGER.error("Request %s processing timed out",request.request_id)

        except Exception as err:
            status = "failed"
            error = str(err)
            _LOGGER.exception("Failed processing request %s",request.request_id)

        finally:
            # Fire event on event bus to notfy the client that request was completed.
            hass.bus.async_fire(EVENT_REQUEST_RESULT, {"request_id": request.request_id,"device": request.device,"status": status,**({"error": error} if error else {})})
            unprocessed_requests.task_done()

    await update_entities_from_internal_state(hass)
    await reset_stale_sensors(hass, datetime.now())

    _LOGGER.warning("Request worker done.")
    _active_queue_worker = None
    return
        
async def clear_all_states(event, ha_instance : HomeAssistant):

    _LOGGER.debug("component is preparing for HA shutdown")

    for field_dev in field_dev_list:
        for field_sensor in field_dev.field_sensors:
            field_sensor.clear_value()
        
        if field_dev.en_device_meta:
            for meta_entity in field_dev.meta_tag_list:
                name, state, attributes = field_dev.get_meta(meta_entity)
                set_ha_state(ha_instance, name, None, attributes)

    await update_entities_from_internal_state(ha_instance)
    _LOGGER.debug("finished.ready to go offline.")
