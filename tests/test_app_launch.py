import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import unittest

ROOT=Path(__file__).resolve().parents[1]


class LaunchTests(unittest.TestCase):
    def test_standalone_demo_rejects_live_camera_before_initialization(self):
        result=subprocess.run([sys.executable,'main.py','--demo','--live-camera','--headless'],
                              cwd=ROOT,capture_output=True,text=True,timeout=5)
        self.assertNotEqual(result.returncode,0)
        self.assertIn('entirely simulated camera',result.stderr)

    def test_demo_rejects_hardware_before_initialization(self):
        result=subprocess.run([sys.executable,'web_app.py','--demo','--hardware'],cwd=ROOT,capture_output=True,text=True,timeout=5)
        self.assertNotEqual(result.returncode,0)
        self.assertIn('entirely simulated',result.stderr)

    @unittest.skipIf(importlib.util.find_spec('pygame') is None,'Pygame optional')
    def test_display_and_web_run_together_and_shutdown_cleanly(self):
        env={**os.environ,'SDL_VIDEODRIVER':'dummy','SDL_AUDIODRIVER':'dummy'}
        result=subprocess.run([sys.executable,'web_app.py','--demo','--display','--sound','--port','0','--duration','.4'],
                              cwd=ROOT,env=env,capture_output=True,text=True,timeout=10)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertIn('http://localhost:',result.stdout)
        self.assertIn('Server shutting down',result.stderr)

    def test_preflight_refuses_unconfigured_hardware_without_access(self):
        result=subprocess.run([sys.executable,'scripts/check_setup.py','--hardware','--json'],cwd=ROOT,capture_output=True,text=True,timeout=5)
        import json
        state=json.loads(result.stdout)
        self.assertEqual(result.returncode,1)
        self.assertFalse(state['ready'])
        self.assertFalse(state['hardware_accessed'])
