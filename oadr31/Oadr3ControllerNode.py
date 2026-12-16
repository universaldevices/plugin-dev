
import asyncio, udi_interface, os, shutil, sys, json, time, threading
from udi_interface import OAuth
LOGGER = udi_interface.LOGGER
Custom = udi_interface.Custom

DATA_PATH='./data'
from Oadr3EnergyOptimizerNode import Oadr3EnergyOptimizerNode
from event_log import EVENT_LOG
class Oadr3ControllerNode(udi_interface.Node):
    id = 'oadr31controll'
    """This is a list of properties that were defined in the nodedef"""
    drivers = [{'driver': 'ST', 'value': 0, 'uom': 25, 'name': 'Status'}]
    children = [{'node_class': 'Oadr3EnergyOptimizerNode', 'id': 'oadr3ven',
        'name': 'Oadr3 Energy Optimizer', 'parent': 'oadr31controll'}]

    def __init__(self, polyglot, controller='oadr31controll',
        address='oadr31controll', name='Oadr3 Controller'):
        super().__init__(polyglot, controller, address, name)
        self.Parameters = Custom(polyglot, 'customparams')
        self.poly.addNode(self, conn_status='ST')
        self.oauthService = None
        self.poly.subscribe(polyglot.START, self.__start, address)
        self.poly.subscribe(polyglot.CUSTOMPARAMS, self.parameterHandler)
        self.poly.subscribe(polyglot.POLL, self.__poll)
        self.poly.subscribe(polyglot.STOP, self.__stop)
        self.poly.subscribe(polyglot.CONFIG, self.__configHandler)
        self.poly.subscribe(polyglot.CONFIGDONE, self.__configDoneHandler)
        self.poly.subscribe(polyglot.ADDNODEDONE, self.__addNodeDoneHandler)
        self.poly.subscribe(polyglot.DELNODEDONE, self.__removeNodeDoneHandler)
        self.poly.subscribe(polyglot.CUSTOMNS, self.__customNSHandler)
        self.poly.subscribe(polyglot.CUSTOMDATA, self.customDataHandler)
        self.poly.subscribe(polyglot.DISCOVER, self.discover)
        self.poly.subscribe(polyglot.BONJOUR, self.__bonjourHandler)
        self.configDone = threading.Condition()
        self.configDoneAlready = False

    def getUOM(self, driver: str):
        try:
            for driver_def in self.drivers:
                if driver_def['driver'] == driver:
                    return driver_def['uom']
            return None
        except Exception as ex:
            return None

    def __configHandler(self, param):
        try:
            if os.path.exists(DATA_PATH):
                self.filesUploaded(DATA_PATH)
                shutil.rmtree(DATA_PATH)
            if param:
                return self.processConfig(param)
        except Exception as ex:
            LOGGER.warn(str(ex))

        return True

    def __bonjourHandler(self, message):
        try:
            command = message['command']
            if command == None or command != "bonjour": 
                return
            mdns = message['mdns']
            self.processMDNSResults(mdns)
        except Exception as ex:
            LOGGER.error(str(ex))

    def __start(self):
        LOGGER.info(f'Starting... ')
        try:
            self.poly.setCustomParamsDoc()
            if not self.configDoneAlready:
                with self.configDone:
                    result = self.configDone.wait(timeout=10)
                    if not result:
                        #timedout
                        LOGGER.info("timed out while waiting for configDone")
                        self.__updateStatus(0, True) 
                        return False
            if self.start():
                self.__addAllNodes()
                self.__updateStatus(1, True) 
                return True
            else:
                LOGGER.info("failed processing config ...")
                self.__updateStatus(0, True) 
                return False
        except Exception as ex:
            LOGGER.error(str(ex))
            return False

    def __stop(self):
        LOGGER.info(f'Stopping ... ')
        self.stop()
        self.__updateStatus(0,True)
        return True

    def __poll(self, polltype):
        if not self.configDoneAlready:
            return
        if 'shortPoll' in polltype:
            self.shortPoll()
        elif 'longPoll' in polltype:
            self.longPoll()

    def __addAllNodes(self):
        config = self.poly.getConfig()
        if config is None or config['nodes'] is None or len(config['nodes']) <= 0:
            config = {}
            config['nodes'] = []

        for child in self.children:
            try:
                config['nodes'].append({'nodeDefId': child['id'], 'address':
                child['id'], 'name': child['name'],
                'primaryNode': child['parent']})
            except Exception as ex:
                LOGGER.error(str(ex))
                return

        for node in config['nodes']:
            if node['nodeDefId'] == self.id:
                continue
            if not self.__addNodeFromConfig(node):
                return
        LOGGER.info(f'Done adding nodes ...')
    
    def __getNodeClass(self, nodeDefId:str)->str:
        for child in self.children:
            if child['id'] == nodeDefId:
                return child['node_class']
        return None

    def __addNodeFromConfig(self, node_info) ->bool:
        if node_info is None:
            LOGGER.error('node cannot be null')
            return False
        try:
            node_class = self.__getNodeClass(node_info['nodeDefId'])
            if node_class == None:
                return False 
            node_address=self.getNodeAddress(node_info['nodeDefId'])
            cls = globals()[node_class]
            node = cls(self.poly, node_info['primaryNode'], node_address, node_info['name'])
            if node is None:
                LOGGER.error(f'invalid noddef id ...')
                return False
            else:
                node_r = self.poly.addNode(node)
                if node_r:
                    return True
                LOGGER.error("failed adding node ... ") 
                return False
        except Exception as ex:
            LOGGER.error(str(ex))
            return False

    def __addNodeDoneHandler(self, node):
        try:
            if node['nodeDefId'] == self.id:
                return True
            return self.addNodeDone(node)

        except ValueError as err:
            LOGGER.error(str(x))
            return False

    def __removeNodeDoneHandler(self, node):
        try:
            if node['nodeDefId'] == self.id:
                return True
            return self.nodeRemoved(node)

        except ValueError as err:
            LOGGER.error(str(x))
            return False

    def __configDoneHandler(self):
        rc = False
        with self.configDone:
            self.configDoneAlready = True
            self.configDone.notifyAll()
            rc = True
        return rc

    def __customNSHandler(self, key, data):
        if key == 'oauth':
            # This provides the oAuth config (key='oauth') and saved oAuth tokens (key='oauthTokens))
            if not self.oauthService:
                return 
            try:
                self.oauthService.customNsHandler(key, data)
            except Exception as ex:
                LOGGER.error(ex)
        else:
            self.customParamHandler(key, data)

    def __updateStatus(self, value, force: bool):
        return self.setDriver("ST", value, 2, force)

    def __getStatus(self):
        return self.getDriver("ST")

    def __query(self, command):
        nodes = self.poly.getNodes()
        if nodes is None or len(nodes) == 0:
            return True
        for n in nodes:
            node = nodes[n]
            if node is None:
                continue
            else:
                node.query()

    #######################
    ###### NOTICES ########
    #######################
    def clearNotices(self):
        """
        Call this method to remove the blue ribbon that requests the attention of the user
        """
        self.poly.Notices.clear()

    def setNotices(self, key:str, notice:str) :
        """
        Call this method to add a blue ribbon with notice for the customer to take action
        This is a dictionary. So, you would need to provide the key (i.e. the parameter's name)
        And a string that will be displayed in the ribbon
        """
        if key == None or notice == None:
            LOGGER.error("setNotices requires both the key and the notice.")
            return
        self.poly.Notices[key]=notice

    #####################
    ###### NODES ########
    #####################

    def getNode(self, address:str):
        """
        Call this method to get a node and then call its methods for updating
        their state in IoX. Take a look at the class that implements this node
        it's always a good idea to use isinstance to make sure you are dealing 
        with the correct node.
        The address is the address of the node.
        """
        return self.poly.getNode(address)

    
    #####################
    ###### OAUTH ########
    #####################

    def callOAuthApi(self, method='GET', url=None, params=None, body=None)->bool:
        """
        Use this method to call an OAUTH protected URL
        """
        if not self.oauthService:
            return False
        return self.oauthService(method, url, params, body)

    
    #############################
    ###### CUSTOM PARAMS ########
    #############################
    def createCustomParam(self, key):
        """
        Creates a user defined/custom parameter for key/value pairs of your own and stores in the 
        database. Whenever a key is updated the customParamHandler (below) is called with the 
        key and its updated value. example:
        myKey = self.createCustomParam('myKey')
        self.updateCustomParam(myKey, "my value" )
        """ 
        try:
            return Custom(self.poly, key)
        except Exception as ex:
            LOGGER.error(f'create custom param failed ...')
            return None

    def updateCustomParam(self, key:Custom, value:str):
        """
        Updates a user defined param. Whenever this method is called, customParamHandler is called
        with the updated values.
        """
        try:
            key = value
        except Exception as ex:
            LOGGER.error(f'failed updating custom param ...' )
    
    def sendPushNotification(self, title:str, body:str):
        """
        Send push notifications to UD Mobile
        """
        if title == None or body == None:
            return
        try:
            self.poly.udm_alert(title, body)
        except Exception as ex:
            LOGGER.error(str(ex))

    def __discover(self):
        return self.discover()

    ###
    # This is a list of commands that were defined in the nodedef
    ###
    commands = {'discover': __discover, 'x_query': __query}
    """########WARNING: DO NOT MODIFY THIS LINE!!! NOTHING BELOW IS REGENERATED!#########"""
    from oadr30.vtn import VTNOps
    from oadr30.config import OADR3Config, VTNRefImpl
    from oadr30.resource import Resource 
    from oadr30.scheduler import EventScheduler
    from oadr30 import ValuesMap
    from oadr30.ven import VEN
    sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
    #############################
    ###### START|STOP ###########
    #############################
    ####

    def query_all_thread(self):
        time.sleep(2)
        node = self.getNode('oadr3ven')
        if node:
            node.set_settings()
            self.device_manager.update_settings(node.get_settings())
            asyncio.run(self.device_manager.update_profiles())
            node.queryAll()
            while self.device_manager.should_subscribe():
                self.device_manager.subscribe_events()
                self.device_manager.wait_ready()
            self.shortPoll()

    def start(self)->bool:
        self.timeseries_index = 0
        """
        MANDATORY if and only if you have commands
        This method is called at start so that you can do whatever initialization
        you need. If you return false, the status of the controller node shows 
        disconnected. So, make sure you return the correct status.
        """
        try:
            if not self.vtn_base_url:
                self.setNotices('VTN Base URL','VTN Base URL is mandatory but missing ... using defaults')
                self.vtn_base_url=self.VTNRefImpl.base_url
            if not self.client_id:
                self.setNotices('Client ID', 'Client ID is mandatory but missing ... using defaults')
                self.client_id=self.VTNRefImpl.bl_client_id
            if not self.client_secret:
                self.setNotices('Client Secret', 'Client Secret is mandatory but missing ... using defaults')
                self.client_secret=self.VTNRefImpl.bl_client_secret

            try:
                if self.scale and int(self.scale) != 1:
                    self.OADR3Config.duration_scale=self.scale
                    self.OADR3Config.events_start_now=True
            except Exception as ex:
                pass

            auth_url=self.auth_server_url if self.auth_server_url else self.VTNRefImpl.auth_url 
            self.vtn = self.VTNOps(base_url=self.vtn_base_url, auth_url=auth_url, client_id=self.client_id, client_secret=self.client_secret, auth_token_url_is_json=False )
            if not self.vtn:
                self.setNotices('VTN', 'Failed connecting to the VTN ...')
                return False
            try:
                self.ven = self.vtn.create_ven(resources=[self.Resource()])
                if not self.ven:
                    self.setNotices('VEN', 'Failed registering the VEN ... for now, ignoring ...')
            except:
                pass
                #   return False
            self.clearNotices()
            self.scheduler=self.EventScheduler()
            self.scheduler.registerCallback(self.scheduler_callback)
            self.scheduler.registerFutureCallback(self.scheduler_future_callback, 3600)

            import threading
            from datetime import timedelta
            from optimizers.device_manager import DeviceManager
            from optimizers import base_optimizer, switch_optimizer
            base_optimizer.TESTING_MODE=self.test_mode
            base_optimizer.NEXT_USER_OVERRIDE_CHECK_INTERVAL = timedelta(seconds=3)
            base_optimizer.OPT_OUT_DURATION = timedelta(seconds=10) if base_optimizer.TESTING_MODE else timedelta(days=1)
            switch_optimizer.DUTY_CYCLE_PERIOD_SECONDS = (base_optimizer.OPT_OUT_DURATION.total_seconds()/2) if base_optimizer.TESTING_MODE else (60 * 60)  # 1 hour
            self.device_manager = DeviceManager(self.poly)
            self.device_manager.disable_opt(self.disable_opt)
            from history.device_history import DeviceHistory
            self.history = DeviceHistory()
            thread = threading.Thread(target=self.query_all_thread)
            thread.start()

            return True
        except Exception as ex:
            LOGGER.error(f'start failed .... ')
            LOGGER.error(str(ex))
            return False

    def stop(self)->bool:
        """
        This method is called at stop so that you can do whatever cleaning up 
        that's necessary. The result is not checked so make sure everything is 
        cleaned up
        """
        try:
            return True
        except Exception as ex:
            LOGGER.error(f'stop failed .... ')
            return False


    #############################
    ###### PARAMS ###############
    #############################

    def parameterHandler(self, params:Custom)->bool:
        """
        This method is called with the custom parameters provided by the user.
        It is a dictionary so you get the parameter name/key and the value. e.g.
        params['path']
        """
        from opt_config.ven_settings import EventMode
        self.vtn_base_url=None
        self.auth_server_url=None
        self.test_mode=False
        self.event_mode=EventMode.PRICE
        self.program_id=None
        self.disable_opt=False
        self.last_price=0.0
        self.price_scale=1.0
        self.isInDR = False
        self.dispatch_active = False
        try:
            if 'VTN Base URL' in params:
                self.vtn_base_url=params['VTN Base URL']
            if 'Auth Server URL' in params:
                self.auth_server_url=params['Auth Server URL']
            if 'Client ID' in params:
                self.client_id=params['Client ID']
            if 'Client Secret' in params:
                self.client_secret=params['Client Secret']
            if 'Duration Scale' in params:
                self.scale=params['Duration Scale']
                if self.scale:
                    self.scale=eval(self.scale)
            if 'Price Scale' in params:
                self.price_scale=params['Price Scale']
                if self.price_scale:
                    self.price_scale=eval(self.price_scale)
            if 'Test Mode' in params:
                self.test_mode=params['Test Mode']
                if self.test_mode and (self.test_mode.lower() == 'true' or self.test_mode == '1' or self.test_mode.lower() == 'yes'):
                    self.test_mode=True
                else:
                    self.test_mode=False
            if 'Event Mode' in params:
                mode=params['Event Mode']
                if mode.lower() == 'price':
                    self.event_mode=EventMode.PRICE
                elif mode.lower() == 'simple':
                    self.event_mode=EventMode.SIMPLE
                elif mode.lower() == 'both':
                    self.event_mode=EventMode.BOTH
            
            if 'Disable Opt' in params:
                disable_opt=params['Disable Opt']
                if disable_opt and (disable_opt.lower() == 'true' or disable_opt == '1' or disable_opt.lower() == 'yes'):
                    self.disable_opt=True
                else:
                    self.disable_opt=False
            
            if 'Program ID' in params:
                self.program_id=params['Program ID']

            return True
        except Exception as ex:
            LOGGER.error(f'process param failed .... ')
            return False


    def customParamHandler(self, key, value):
        """
        This method is called when a custom value (key/value) pair that's stored in the 
        database is changed. You can use this method to manage custom parameters of your own
        in the database.
        """
        try:
            return True
        except Exception as ex:
            LOGGER.error(f'process custom param failed .... ')
            return False

    def customDataHandler(self, data):
        """
        Rarely used.
        """
        try:
            return True
        except Exception as ex:
            LOGGER.error(ex)
    
    #####################
    ###### NODES ########
    #####################

    def getNodeAddress(self, nodedef_id):
        """
        This method is called every time a node is added so that you can map it to 
        anything else you want. 
        """
        try:
            #do any mapping you wish. 
            return nodedef_id
        except Exception as ex:
            LOGGER.error(str(ex))
            return False

    def addNodeDone(self, node)->bool:
        """
        " This method is called when adding a node to the system is completed successfully. Make sure you use isinstance
        " to ensure it's your node and then do any additional processing necessary.
        " oauth
        """
        try:
            ###You can store your nodes in a dictionary for mapping or otherwise such as
            #if node == None:
            #   return False
            #self.nodes[node.address] = node
            ###
            return True
        except Exception as ex:
            LOGGER.error(str(ex))
            return False

    def nodeRemoved(self, node)->bool:
        """
        This method is called when a node as been removed from the system
        """
        try:
            ###if you stored your nodes a dictionary, delete them 
            #if node == None:
            #   return False
            #del self.nodes[node.address]
            ###
            return True
        except Exception as ex:
            LOGGER.error(str(ex))
            return False

    

    #####################
    ###### POLL #########
    #####################

    def shortPoll(self)->bool:
        """
        This method is called at every short poll interval. The result is not checked
        """
    
        try:
            if not self.vtn:
                return True
        except Exception as ex:
                LOGGER.info('Not connected to VTN yet ...')
                return True
        try:
            self.device_manager.subscribe_events()
            self.device_manager.wait_sub_complete()

            events = self.vtn.get_events(self.program_id)
            EVENT_LOG.vtn_events(events, program_id=self.program_id,
                                 start_now=getattr(getattr(self, 'OADR3Config', None), 'events_start_now', None))
            if events:
                timeSeries = events.getTimeSeries()
                if not timeSeries:
                    LOGGER.error("failed getting the time series for the event")
                    if not getattr(self, '_logged_bad_events', False):
                        self._logged_bad_events = True
                        LOGGER.error(f"TS-DIAG raw events from VTN: {json.dumps(list(events), default=str)[:4000]}")
                    return False

                for ts in timeSeries:
                    LOGGER.debug(ts)

                self.scheduler.setTimeSeries(timeSeries)
                self.clear_stale_dispatch(timeSeries)
            else: #@MICHEL HERE
                self.scheduler.stop() # stop the scheduler if there are no events to avoid processing stale events
                self.clear_stale_dispatch(None)

            return True
        except Exception as ex:
            LOGGER.error(str(ex))
            return False

    def longPoll(self)->bool:
        """
        This method is called at every long poll interval. The result is not checked
        """
        try:
            self.history.clear_old_records()
            return True
        except Exception as ex:
            LOGGER.error(str(ex))
            return False


    ##########################
    ###### FILE UPLOAD #######
    ##########################

    def filesUploaded(self, path:str)->bool:
        """
        This method is called when files are uplaoded. The path is the directory to which you can find the files
        Do whatever you need with the files because they will be removed once you are done.
        """
        try:
            pass
            ###copy files to your desired directory, something like this:
            #file_path = os.path.join(path, filename)
            #if os.path.isfile(file_path):
            #    dest_path = os.path.join('./', filename)
            #    shutil.copy(file_path, dest_path)
            ###
            return True
        except Exception as ex:
            LOGGER.error(str(ex))
            return False

    ##########################
    ###### CONFIG ############
    ##########################

    def processConfig(self, config):
        """
        This method is called upon start and gives you all the configuration parameters
        used to initialize this plugin including the store, version, etc.
        """
        try:
            return True
        except Exception as ex:
            LOGGER.error(str(ex))
            return False

    def processConfigDone(self)->bool:
        """
        This method is called with the configuration is done. This is rarely used as its main function is to facilitate 
        """
        try:
            return True
        except Exception as ex:
            LOGGER.error(str(ex))
            return False

    #############################
    ###### DISCOVERY ############
    #############################

    def discover(self)->bool:
        """
        This method is called by IoX to discover  
        nodes/devices or service
        """
        try:
            return True
        except Exception as ex:
            LOGGER.error(f'discover failed .... ')
            return False

    def searchForDevicesUsingMDNS(self, type:str, subtypes:str, protocol:str):
        """
        You can search the network using mDNS. To do so, call this method
        type : string = is the type of device you are looking for. If None, then everything
        subtypes : string = is a list of subtypes [string] you are looking for. If None, then everything
        protocol : string = either udp or tcp. If None, then everything
        If any results, processMDNSResults method will be called with a list of devices and their info
        """
        self.poly.bonjour(type, subtypes, protocol)

    def processMDNSResults(self, results:[]):
        """
        If search using mDNS is successful, this method is called with an array of devices. 
        """
        try:
            # Fill out this method based on the results
            return
        except Exception as ex:
            LOGGER.error(str(ex))

    def update_price(self, node, value, force):
        try:
            if self.price_scale:
                value = float(value) * float(self.price_scale)
        except Exception as ex:
            pass
        node.updatePrice(value, force)
        return value

    DISPATCH_UNIT_TO_KW = {'w': 0.001, 'watt': 0.001, 'watts': 0.001,
                           'kw': 1.0, 'kilowatt': 1.0, 'kilowatts': 1.0,
                           'mw': 1000.0, 'megawatt': 1000.0, 'megawatts': 1000.0}

    def dispatch_to_kw(self, value, units):
        """Returns value in kW, or None if the unit is missing or unknown"""
        factor = self.DISPATCH_UNIT_TO_KW.get(str(units).strip().lower()) if units else None
        if factor is None:
            LOGGER.warning(f"DISPATCH_SETPOINT ignored: unsupported units '{units}'")
            return None
        return float(value) * factor

    def show_dispatch(self, node, segment, value):
        kw = self.dispatch_to_kw(value, segment.units)
        EVENT_LOG.write('dispatch', action='ignored' if kw is None else 'shown', raw=value, units=segment.units, kw=kw)
        if kw is None:
            return
        node.updateDispatch(kw, True)
        self.dispatch_active = True

    def clear_dispatch(self, node, reason='segment_end'):
        if self.dispatch_active:
            EVENT_LOG.write('dispatch', action='cleared', reason=reason)
            node.updateDispatch(None, True)
            self.dispatch_active = False

    def clear_stale_dispatch(self, timeSeries):
        """Clears the display when no dispatch segment covers the current time"""
        if not self.dispatch_active:
            return
        from oadr30.datetime_util import get_current_utc_time
        now = get_current_utc_time()
        for ts in timeSeries or []:
            if ts.getPayloadType() == 'DISPATCH_SETPOINT' and ts.getStartTime() <= now < ts.getEndTime():
                return
        node = self.getNode('oadr3ven')
        if node:
            self.clear_dispatch(node, 'stale')

    def scheduler_callback(self, segment):
        """
            Segment is ValuesMap
        """
        try:
            EVENT_LOG.segment(segment, event_mode=str(self.event_mode), in_dr=self.isInDR)
            node = self.getNode('oadr3ven')
            if not node:
                LOGGER.error('VEN node not found ...')
                return
            if not segment:
                LOGGER.error(f"Missing segment ... ")
                self.isInDR = False
                price=self.update_price(node, self.last_price, True)
                node.calculateGridStatus(price)
                return
            if self.event_mode is None:
                #default to both
                self.event_mode = EventMode.BOTH

            LOGGER.debug(f"## Segment:\n{segment}")
            payloadType=segment.getPayloadType()
            paylaodType='n/a' if not payloadType else payloadType
            if segment.isEnded(): 
                LOGGER.debug(f"## Segment ended:\n{segment}")
                if payloadType == 'SIMPLE':
                    self.isInDR = False
                    price=self.update_price(node, self.last_price, True)
                    node.calculateGridStatus(price)
                    LOGGER.debug("DR ended!")
                elif payloadType == 'DISPATCH_SETPOINT':
                    self.clear_dispatch(node)
                return
            
            values=segment.getValues()
            values = [0.0] if not values  else values
            LOGGER.debug(f"Got event of type {payloadType} with value of {values[0]}" )
            
            from opt_config.ven_settings import EventMode

            if paylaodType == 'GHG':
                node.updateGHG(values[0], True)
                return

            if payloadType == 'DISPATCH_SETPOINT':
                self.show_dispatch(node, segment, values[0])
                return

            if self.event_mode == EventMode.PRICE:
                if  payloadType != 'PRICE':
                    LOGGER.warning(f"Event mode is set for PRICE but we got a payload of type {payloadType}")
                    return
                self.last_price = values[0]
                price=self.update_price(node, values[0], True)
                node.calculateGridStatus(price)
                return 
                
            if self.event_mode == EventMode.SIMPLE:
                if payloadType != 'SIMPLE':
                    LOGGER.warning(f"Event mode is set for SIMPLE but we got a payload of type {payloadType}")
                    return
                self.isInDR = True
                node.updateSimple(values[0], True)
                return

            #Event type is BOTH
            if self.isInDR:
                if payloadType == 'SIMPLE':
                    node.updateSimple(values[0], True)
                    return

                if paylaodType == 'PRICE':
                    self.last_price = values[0]
                    self.update_price(node, values[0], True)
                    #do not update grid status
                    return 
            else: #not in DR
                if paylaodType == 'PRICE':
                    self.last_price = values[0]
                    price=self.update_price(node, values[0], True)
                    node.calculateGridStatus(price)
                    return 

                if paylaodType == 'SIMPLE':
                    self.isInDR = True
                    node.updateSimple(values[0], True)
        
        except Exception as ex:
            LOGGER.error(str(ex))


    def scheduler_future_callback(self, segment):
        """
            Segment is ValuesMap
        """
        print (segment)