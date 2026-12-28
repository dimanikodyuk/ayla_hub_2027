"""Validate the narrow restart authorization and job lifecycle without running sudo."""
import importlib.util
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

HUB=Path(__file__).resolve().parents[1]/"hub.py"
spec=importlib.util.spec_from_file_location("ayla_v14",HUB)
hub=importlib.util.module_from_spec(spec);spec.loader.exec_module(hub)

class HubRestart(unittest.TestCase):
    def setUp(self):
        hub.self_restart_set("idle")
        hub.BUSY.clear()
    def tearDown(self):
        hub.self_restart_set("idle");hub.BUSY.clear()
    def test_windows_and_development_refuse(self):
        with patch.object(hub,"IS_WINDOWS",True):
            self.assertFalse(hub.self_unit_matches({}))
        with patch.object(hub,"service_info",return_value={"Id":hub.SELF_UNIT}),patch.object(hub,"self_restart_permission") as perm:
            status=hub.self_hub_status()
            self.assertFalse(status["managed_here"]);perm.assert_not_called()
    @unittest.skipIf(hub.IS_WINDOWS,"systemd Linux only")
    def test_only_own_active_root_managed_unit(self):
        info={"Id":hub.SELF_UNIT,"User":"pi","ActiveState":"active","MainPID":str(os.getpid()),"WorkingDirectory":str(hub.BASE),"FragmentPath":"/etc/systemd/system/ayla-hub-2027.service"}
        with patch.object(hub.os,"getuid",return_value=1000),patch.object(hub.pwd,"getpwuid",return_value=SimpleNamespace(pw_name="pi")),patch.object(hub.Path,"stat",return_value=SimpleNamespace(st_uid=0)),patch.object(hub.Path,"is_file",return_value=True),patch.object(hub.Path,"resolve",return_value=hub.BASE),patch.object(hub.os,"access",return_value=False):
            self.assertTrue(hub.self_unit_matches(info))
            for k,v in [("Id","ayla-hub.service"),("MainPID","1"),("ActiveState","inactive"),("User","root"),("FragmentPath","/tmp/ayla-hub-2027.service")]:
                self.assertFalse(hub.self_unit_matches({**info,k:v}),k)
            with patch.object(hub.os,"access",return_value=True):self.assertFalse(hub.self_unit_matches(info))
            with patch.object(hub.Path,"resolve",return_value=Path("/other")):self.assertFalse(hub.self_unit_matches(info))
    def test_reservation_requires_confirmation_permission_and_no_operations(self):
        with patch.object(hub,"service_info",return_value={}),patch.object(hub,"self_unit_matches",return_value=True),patch.object(hub,"self_restart_permission",return_value=False),patch.object(hub,"event") as event:
            with self.assertRaises(hub.HubError):hub.self_restart_reserve({"confirm":"ayla-hub.service"})
            with self.assertRaises(hub.HubError):hub.self_restart_reserve({"confirm":hub.SELF_UNIT})
            event.assert_not_called()
        with patch.object(hub,"service_info",return_value={}),patch.object(hub,"self_unit_matches",return_value=True),patch.object(hub,"self_restart_permission",return_value=True),patch.object(hub,"event"):
            hub.BUSY.add("project")
            with self.assertRaises(hub.HubError):hub.self_restart_reserve({"confirm":hub.SELF_UNIT})
            hub.BUSY.clear()
            hub.self_restart_reserve({"confirm":hub.SELF_UNIT})
            self.assertEqual(hub.self_restart_snapshot()["state"],"queued")
            with self.assertRaises(hub.HubError):hub.self_restart_reserve({"confirm":hub.SELF_UNIT})
            with self.assertRaises(hub.HubError):hub.guarded("p",lambda:None)
    def test_fixed_sudo_command_and_failure(self):
        with patch.object(hub,"run",return_value={"code":0,"output":""}) as run:
            self.assertTrue(hub.self_restart_permission())
            run.assert_called_once_with(["/usr/bin/sudo","-n","-l","/usr/bin/systemctl","--no-block","restart","ayla-hub-2027.service"],timeout=4)
        with patch.object(hub,"service_info",return_value={}),patch.object(hub,"self_unit_matches",return_value=True),patch.object(hub.time,"sleep"),patch.object(hub,"event") as event,patch.object(hub,"run",return_value={"code":1,"output":"sudo refused"}) as run:
            hub.self_restart_set("queued")
            hub.self_restart_worker()
            run.assert_called_once_with(["/usr/bin/sudo","-n","/usr/bin/systemctl","--no-block","restart","ayla-hub-2027.service"],timeout=8)
            self.assertEqual(hub.self_restart_snapshot()["state"],"failed")
            event.assert_called_once()
        with patch.object(hub,"service_info",return_value={}),patch.object(hub,"self_unit_matches",return_value=False),patch.object(hub.time,"sleep"),patch.object(hub,"event"),patch.object(hub,"run") as run:
            hub.self_restart_worker();run.assert_not_called()
    def test_surviving_instance_times_out(self):
        with patch.object(hub,"service_info",return_value={}),patch.object(hub,"self_unit_matches",return_value=True),patch.object(hub.time,"sleep"),patch.object(hub,"event"),patch.object(hub,"run",return_value={"code":0,"output":""}):
            hub.self_restart_set("queued");hub.self_restart_worker()
            self.assertEqual(hub.self_restart_snapshot()["state"],"failed")

if __name__=="__main__":unittest.main(verbosity=2)
