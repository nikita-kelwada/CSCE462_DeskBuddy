import http.client
import json
import threading
import time
import unittest
from email.message import Message

from deskbuddy.config import Config
from deskbuddy.web_app import Dashboard, Handler, Server


class PhoneAccessTests(unittest.TestCase):
    def setUp(self):
        self.dashboard=Dashboard(Config(),':memory:')
        self.server=Server(('127.0.0.1',0),Handler)
        self.server.dashboard=self.dashboard
        # Simulate the LAN Host on a loopback test socket; no network interface is exposed.
        self.server.lan_enabled=True
        self.host=f'192.168.1.42:{self.server.server_port}'
        self.server.allowed_hosts.add(self.host)
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown();self.server.server_close();self.thread.join();self.dashboard.close()

    def request(self,method,path,data=None,cookie=None,token=None,origin=None,host=None):
        headers={'Host':host or self.host,'Content-Type':'application/json'}
        if cookie:headers['Cookie']=cookie
        if token:headers['X-Control-Token']=token
        if origin:headers['Origin']=origin
        conn=http.client.HTTPConnection('127.0.0.1',self.server.server_port,timeout=3)
        conn.request(method,path,body=json.dumps(data) if data is not None else None,headers=headers)
        response=conn.getresponse();raw=response.read()
        result=json.loads(raw) if response.getheader('Content-Type')=='application/json' else raw
        cookie=response.getheader('Set-Cookie');conn.close()
        return response.status,result,cookie

    def pair(self):
        status,_,cookie=self.request('POST','/api/pair',{'code':self.server.pair_code},origin=f'http://{self.host}')
        self.assertEqual(status,200)
        return cookie.split(';')[0]

    def test_pairing_required_for_state_camera_and_control(self):
        self.assertEqual(self.request('GET','/')[0],200)
        for path in ('/api/state','/api/camera.jpg'):
            self.assertEqual(self.request('GET',path)[0],401)
        self.assertEqual(self.request('POST','/api/robot',{'action':'stop'},token=self.dashboard.token)[0],401)
        cookie=self.pair()
        status,state,_=self.request('GET','/api/state',cookie=cookie)
        self.assertEqual(status,200)
        self.assertEqual(self.request('POST','/api/robot',{'action':'stop'},cookie=cookie)[0],403)
        self.assertEqual(self.request('POST','/api/robot',{'action':'stop'},cookie=cookie,token=state['token'],origin=f'http://{self.host}')[0],200)

    def test_pairing_cookie_and_origin_protection(self):
        self.assertEqual(self.request('POST','/api/pair',{'code':self.server.pair_code},origin='http://untrusted.example')[0],403)
        status,_,cookie=self.request('POST','/api/pair',{'code':self.server.pair_code})
        self.assertEqual(status,200)
        for flag in ('HttpOnly','SameSite=Strict','Path=/','Max-Age=2592000'):
            self.assertIn(flag,cookie)
        self.assertEqual(self.request('GET','/api/state',host='untrusted.example:8000')[0],403)

    def test_pairing_attempts_are_limited(self):
        wrong='111111' if self.server.pair_code!='111111' else '222222'
        for _ in range(5):
            self.assertEqual(self.request('POST','/api/pair',{'code':wrong})[0],403)
        self.assertEqual(self.request('POST','/api/pair',{'code':self.server.pair_code})[0],429)
        self.server.pair_attempts['127.0.0.1']=[time.monotonic()-61]
        self.assertEqual(self.request('POST','/api/pair',{'code':self.server.pair_code})[0],200)

    def test_expired_phone_session_must_pair_again(self):
        cookie=self.pair()
        session=cookie.split('=',1)[1]
        self.server.phone_sessions[session]=time.monotonic()-1
        self.assertEqual(self.request('GET','/api/state',cookie=cookie)[0],401)

    def test_remote_peer_cannot_bypass_pairing_with_localhost_header(self):
        handler=object.__new__(Handler)
        handler.server=self.server
        handler.client_address=('192.168.1.99',12345)
        handler.headers=Message()
        handler.headers['Host']=f'localhost:{self.server.server_port}'
        self.assertFalse(handler.authorized())
