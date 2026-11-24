"""SCM service entry point. No user-desktop API is called from session zero."""

from pathlib import Path
import logging
import sys
import threading
from logging.handlers import RotatingFileHandler

# pythonservice.exe can load this module by its registered absolute file path.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import servicemanager
import win32service
import win32serviceutil

from ogk_agent.cache import Cache
from ogk_agent.client import ApiClient
from ogk_agent.config import Config, default_data_dir, installation_dir
from ogk_agent.runtime import AgentRuntime
from ogk_agent.windows import DNSAdapters, load_cache_key
from ogk_agent.diagnostics import service_phase


class OpenGuardService(win32serviceutil.ServiceFramework):
    _svc_name_ = "OpenGuardKids"
    _svc_display_name_ = "OpenGuard Kids Companion Service"
    _svc_description_ = "Visible child-session companion with parent-configured time and DNS policies."

    def __init__(self, args):
        service_phase("service-constructor-enter")
        super().__init__(args)
        self.runtime = None
        self.stop_requested = threading.Event()
        service_phase("service-constructor-ready")

    def SvcStop(self):
        service_phase("service-stop-requested")
        self.ReportServiceStatus(win32service.SERVICE_STOP_PENDING)
        self.stop_requested.set()
        if self.runtime:
            self.runtime.stop()

    def SvcDoRun(self):
        service_phase("service-run-enter")
        data_dir = default_data_dir()
        if not (data_dir / "config.json").is_file():
            # A missing/corrupt pairing must not strand adapters on an absent proxy.
            DNSAdapters(data_dir / "dns-adapters.json").restore()
            servicemanager.LogInfoMsg("OpenGuard Kids is installed but not paired. Open the visible companion in the child's standard Windows account.")
            return
        logging.basicConfig(handlers=[RotatingFileHandler(data_dir / "agent.log", maxBytes=1_048_576, backupCount=2, encoding="utf-8")],
                            level=logging.WARNING, format="%(asctime)s %(levelname)s %(message)s")
        cache = None
        try:
            config = Config.read(data_dir / "config.json")
            cache = Cache(data_dir / "cache.sqlite3", load_cache_key(data_dir / "cache-key.dpapi"))
            self.runtime = AgentRuntime(config, cache, ApiClient(config, cache), data_dir)
            service_phase("runtime-created")
            if self.stop_requested.is_set():
                self.runtime.stop()
            servicemanager.LogInfoMsg("OpenGuard Kids service started. Management waits for the visible enrolled-session Tray.")
            self.runtime.run()
            service_phase("runtime-returned")
        except BaseException:
            logging.exception("Service stopped after a recoverable management failure.")
            servicemanager.LogErrorMsg("OpenGuard Kids stopped. Review its protected diagnostic log and verify the visible Tray.")
            raise
        finally:
            DNSAdapters(data_dir / "dns-adapters.json").restore()
            if cache:
                cache.close()
            if self.runtime and self.runtime.purged:
                for name in ("config.json", "cache-key.dpapi"):
                    (data_dir / name).unlink(missing_ok=True)
                from ogk_agent.installation import clear_child_sid, tray_task
                clear_child_sid()
                tray_task("", remove=True)


def main():
    if len(sys.argv) == 1 and getattr(sys, "frozen", False):
        service_phase("scm-initialize")
        servicemanager.Initialize()
        servicemanager.PrepareToHostSingle(OpenGuardService)
        service_phase("scm-dispatch")
        servicemanager.StartServiceCtrlDispatcher()
        service_phase("scm-dispatch-returned")
    else:
        if getattr(sys, "frozen", False):
            OpenGuardService._exe_name_ = str(installation_dir() / "OpenGuardKidsService.exe")
        win32serviceutil.HandleCommandLine(OpenGuardService)


if __name__ == "__main__":
    main()
