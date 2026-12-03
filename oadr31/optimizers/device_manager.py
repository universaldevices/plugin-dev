"""
Manages devices and their profiles in the system. It uses IoXWrapper to interact with the underlying hardware
and periodically updates device profiles based on the latest data from the iox controller
"""


import asyncio
import os
from typing import Any
from nucore import Node
from nucore import Profile, PromptFormatTypes
from iox import IoXWrapper
from udi_interface import LOGGER
import xml.etree.ElementTree as ET
from opt_config.ven_settings import VENSettings
from .thermostat_optimizer import ThermostatOptimizer
from .dimmer_optimizer import DimmerOptimizer
from .switch_optimizer import SwitchOptimizer
from history.device_history import DeviceHistory
from .base_optimizer import BaseOptimizer
import datetime,time
from datetime import timedelta
import threading
from oadr30.datetime_util import get_current_utc_time

SUBSCRIPTION_COMPLETE_TIMEOUT = 3
IOX_CREDENTIALS_TIMEOUT = 30
PLUGIN_FAMILY = "10"

class DeviceManagerState(threading.Event):
    def __init__(self):
        try:
            super().__init__()
            self._is_subscribed=False
            self._is_profiles_updated=False
            self._last_received_ts:datetime=None
        except Exception as ex:
            LOGGER.error(str(ex))

    def _is_ready(self):
        return self._is_subscribed and self._is_profiles_updated

    def set_subscribed(self, val:bool):
        self._is_subscribed = val
        if self._is_ready():
            self.set()

    def set_profiles_updated(self):
        self._is_profiles_updated=True 
        if self._is_ready():
            self.set()
    
    def should_subscribe(self):
        """
        Determines whether the device manager should subscribe to events based on the current state of profiles and subscription
        """
        return not self._is_profiles_updated or not self._is_subscribed

    def wait_ready(self):
        if not self._is_ready():
            self.wait()
    
    def _is_sub_complete(self):
        if not self._last_received_ts:
            return False
        now = get_current_utc_time()
        diff = (now - self._last_received_ts).total_seconds()
        return diff > SUBSCRIPTION_COMPLETE_TIMEOUT #5 seconds between events = we are done

    def set_last_received(self):
        self._last_received_ts=get_current_utc_time()

    def wait_sub_complete(self):
        try:
            while not self._is_sub_complete():
                time.sleep(1)
        except Exception as ex:
            print(str(ex))
    
class DeviceManager:
    def __init__(self, poly ):
        self.poly = poly
        self.iox = IoXWrapper(json_output=True, poly=self.poly, prompt_format_type=PromptFormatTypes.PROFILE)
        self.profile = Profile(timestamp="", families=[])
        self.thermostats={}
        self.dimmers={}
        self.switches={}
        self.ven=None
        self._state=DeviceManagerState()
        self.disable_optimization=False
        self._missing_nodedefs=set()

    def update_settings(self, settings: VENSettings): 
        """
        Updates the VEN settings for all optimizers
        """
        self.ven_settings = settings
        for optimizer in self.thermostats.values():
            optimizer.update_settings(settings)
        for optimizer in self.dimmers.values():
            optimizer.update_settings(settings)
        for optimizer in self.switches.values():
            optimizer.update_settings(settings)

    def wait_ready(self):
        self._state.wait_ready()

    def wait_sub_complete(self):
        self._state.wait_sub_complete()

    def update_ven_setting(self, control:str, value: Any): 
        """
        Updates the VEN settings for all optimizers
        """
        if not self.ven_settings.is_changed(control, value):
            return
        self.update_settings(self.ven_settings)
    
    async def optimize(self, grid_state:int):
        if self.disable_optimization:
            return
        notification = self.ven_settings.get_notification(grid_state)

        for optimizer in self.thermostats.values():
            await optimizer.optimize(grid_state, notification)
        for optimizer in self.dimmers.values():
            await optimizer.optimize(grid_state, notification)
        for optimizer in self.switches.values():
            await optimizer.optimize(grid_state, notification) 
        if notification:
            notification.push(self.poly)

    def should_subscribe(self):
        """
        Determines whether the device manager should subscribe to events based on the current state of profiles and subscription
        """
        return self._state.should_subscribe() 

    
    def wait_for_credentials(self, timeout: float = IOX_CREDENTIALS_TIMEOUT) -> bool:
        """
        Waits for Polyglot to provide the IoX connection info (base_url/username/password).
        Returns False if the hub reported it is inaccessible or the timeout expires.
        """
        deadline = time.monotonic() + timeout
        while True:
            if getattr(self.iox, "unauthorized", False):
                LOGGER.error("IoX credentials unavailable: Polyglot reported the hub is not accessible")
                return False
            if all(hasattr(self.iox, attr) for attr in ("base_url", "username", "password")):
                return True
            if time.monotonic() >= deadline:
                LOGGER.error(f"Timed out after {timeout}s waiting for IoX credentials from Polyglot")
                return False
            time.sleep(0.5)

    def subscribe_events(self):
        if not self.should_subscribe():
            return
        if not self.wait_for_credentials():
            return
        try:
            self.iox.subscribe_events(
                on_message_callback=self.__on_message__,
                on_connect_callback=self.__on_connect__,
                on_disconnect_callback=self.__on_disconnect__)
        except Exception as ex:
            LOGGER.error(f"Failed to subscribe to events: {str(ex)}")   

    def disable_opt(self, disable: bool):
        """
        Enables or disables optimization for all devices
        """
        self.disable_optimization = disable

    async def update_profiles(self):
        """
        Updates the device profiles by fetching the latest data from the iox controller
        """
        if not await asyncio.to_thread(self.wait_for_credentials):
            return False
        try:
            if not self.profile.load_from_json(await self.iox.get_profiles()):
                LOGGER.error("Failed to load profiles from JSON data")
                return False
            
            response = await self.iox.get_nodes()
            if response is None:
               LOGGER.error("Failed to fetch nodes from URL") 
               return False 
            root = Node.load_from_xml(response)
            if not self.profile.map_nodes(root):
                LOGGER.error("Failed to map nodes from XML data")
                return False
            self.__process_devices__()
            self._state.set_profiles_updated()
            return True
        except Exception as ex:
            LOGGER.error(f"Failed to update profiles: {str(ex)}")
            return False

    def __process_devices__(self):
        """
        Processes devices and categorizes them into thermostats, dimmers, and switches
        """
        try:
            for node in self.profile.nodes.values():
                if (not node.enabled) or node.address in self.thermostats.keys() or node.address in self.dimmers.keys() or node.address in self.switches.keys():
                    continue
                if self.ven is None and node.address.endswith("oadr3ven"):
                    self.ven=node
                    continue
                if node.pnode is not None and node.address != node.pnode:
                    continue
                if str(node.family) == PLUGIN_FAMILY:
                    continue

                node_def = self.__get_node_definitions__(node)
                if not node_def:
                    continue
                props = node_def.properties or {}
                if "CLISPC" in props or "CLISPH" in props:
                    self.thermostats[node.address] = ThermostatOptimizer(self.ven_settings, node, self.iox)
                elif "OL" in props or "RR" in props:
                    self.dimmers[node.address] = DimmerOptimizer(self.ven_settings, node,  self.iox)
                elif any(cmd.id in ("DON", "DFON") for cmd in node_def.cmds.accepts):
                    self.switches[node.address] = SwitchOptimizer(self.ven_settings, node,  self.iox)
        except Exception as ex:
            import traceback
            tb = traceback.format_exc()
            LOGGER.error(tb)

    def __get_node_definitions__(self, node):           
        """ returns a node definition in this format 
            NodeDef(
                id=ndict.get("id"),
                properties=props,
                cmds=cmds,
                nls=ndict.get("nls"),
                icon=ndict.get("icon"),
                links=node_links,
            )
        """
        if not node:
            LOGGER.error("Node is None, cannot get node definitions")
            return None
        key= f"{node.node_def_id}.{node.family}.{node.instance}"
        try:
            return self.profile.lookup[key]
        except Exception as ex:
            if node.address not in self._missing_nodedefs:
                self._missing_nodedefs.add(node.address)
                LOGGER.debug(f"No node definition for {node.address} ({key}); not an optimization target")
            return None

    async def __process_ven__(self, message):
        """
        Processes VEN-specific messages
        @param message: The incoming message from the event stream in JSON
        """
        if not 'control' in message:
            LOGGER.warning(f"Received VEN message without control: {message}")
            return
        control = message['control']
        value = message.get('action', None)['value']
        LOGGER.debug(f"Processing VEN message: control={control}, value={value}")

        if control == "CGS":  # Current Grid Status update
            grid_state = value 
            #create a thread to optimize all devices based on new grid status
            await self.optimize(grid_state)
        elif control == "ST" or control == "GHG":
            #ignore
            pass
        else:
            #one of the settings changed
            self.update_ven_setting(control, value)

    async def __process_node_update__(self, node_address, message):
        """
        Processes node update messages
        @param node_address: The address of the node being updated
        @param message: The incoming message from the event stream in JSON. 
        Action values:
        #define DEVINTIX_NODE_REMOVED_ACTION               "NR"
        #define DEVINTIX_NODE_ADDED_ACTION                 "ND"
        #define DEVINTIX_NODE_ENABLED_ACTION               "EN"
        """
        try:
            action = message.get('action', {}).get('value', None)
            eventInfo = message.get('eventInfo', None)
            if action is None:
                LOGGER.warning(f"No action found in node update message for {node_address}")
                return
            LOGGER.debug(f"Processing node update for {node_address} with action {action} and eventInfo {eventInfo}")
            if action == "NR":
                #remove it from thermostats, dimmers, switches
                if node_address in self.thermostats:
                    del self.thermostats[node_address]
                elif node_address in self.dimmers:
                    del self.dimmers[node_address]
                elif node_address in self.switches:
                    del self.switches[node_address]
            elif action == "ND" :
                #reprocess devices
                await self.update_profiles()
            elif action == "EN":
                eventInfo = message.get('eventInfo', None)
                if eventInfo is None:
                    LOGGER.warning(f"No eventInfo found in node update message for {node_address}, {message}")
                    return
                eventInfo=ET.fromstring(eventInfo)
                enabled = eventInfo.find('enabled')
                if enabled is not None and enabled.text == "false":
                    #remove it from thermostats, dimmers, switches
                    if node_address in self.thermostats:
                        del self.thermostats[node_address]
                    elif node_address in self.dimmers:
                        del self.dimmers[node_address]
                    elif node_address in self.switches:
                        del self.switches[node_address]
                else:
                    #reprocess devices
                    await self.update_profiles() 

        except Exception as ex:
            LOGGER.error(f"Error processing node update for {node_address}: {str(ex)}")
    
    async def __process_busy__(self, message):
        """
        Processes system busy 
        #define DEVINTIX_SYSTEM_IS_NOT_BUSY_ACTION "0"
        #define DEVINTIX_SYSTEM_IS_BUSY_ACTION "1"
        #define DEVINTIX_SYSTEM_IS_IDLE_ACTION "2"
        #define DEVINTIX_SYSTEM_IN_SAFE_MODE_ACTION "3"
        """
        LOGGER.debug(f"Received busy message: {message}")
        return

    async def __process_progress__(self, message):
        """
        Processes progress for long running operations. The action value indicates the progress status. 
        Can be ignored for now 
        """
        LOGGER.debug(f"Received progress message: {message}")
        return
    
            
    async def __on_message__(self, message):
        """
        Callback function to handle incoming messages from subscribed events
        @param message: The incoming message from the event stream in JSON
        """
        self._state.set_last_received()
        if message is None or 'node' not in message or 'control' not in message:
            LOGGER.warning(f"Received invalid message format {message}")
            return
        
        LOGGER.debug(f"Received message: {message}")
        
        try:
            node_address = message.get('node', None)
            control = message.get('control', None)
            if control == "_3": #node updated event
                await self.__process_node_update__(node_address, message)
            #elif control == "_5": #system busy event
            #    await self.__process_busy__(message)
            #elif control == "_7": #system busy event
            #    await self.__process_progress__(message)
            elif control.startswith("_"): #ven message
                pass #ignore other control events
            elif node_address in self.thermostats.keys():
                await self.thermostats[node_address].update_internal_state(message)
            elif node_address in self.dimmers.keys():
                await self.dimmers[node_address].update_internal_state(message)
            elif node_address in self.switches.keys():
                await self.switches[node_address].update_internal_state(message)
            elif self.ven and node_address == self.ven.address:
                await self.__process_ven__(message)
            else:
                # not important
                pass
        except Exception as ex:
            LOGGER.error(str(ex))
    
    async def __on_connect__(self):
        """
        Callback function to handle connection established event
        """
        self._state.set_subscribed(True)
        print("Connected to event stream") 
    
    async def __on_disconnect__(self):
        """
        Callback function to handle disconnection event
        """
        self._state.set_subscribed(False)
        print("Disconnected from event stream")