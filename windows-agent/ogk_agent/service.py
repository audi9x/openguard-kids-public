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
from ogk_agent.config import Config, default_data_dir, installation_dir, public_release
from ogk_agent.installation import SERVICE_STOP_TIMEOUT_SECONDS
from ogk_agent.runtime import AgentRuntime
from ogk_agent.windows import DNSAdapters, load_cache_key
from ogk_agent.diagnostics import service_phase

WTS_SESSION_LOCK = 0x7
WTS_SESSION_UNLOCK = 0x8


class OpenGuardService(win32serviceutil.ServiceFramework):
    _svc_name_ = "OpenGuardKids"
    _svc_display_name_ = "OpenGuard Kids Companion Service"
    _svc_description_ = "Machine-wide DNS protection and enrolled-user app and time limits."

    def __init__(self, args):
        service_phase("service-constructor-enter")
        super().__init__(args)
        self.runtime = None
        self.stop_requested = threading.Event()
        service_phase("service-constructor-ready")

    def SvcStop(self):
        self.ReportServiceStatus(win32service.SERVICE_STOP_PENDING, waitHint=SERVICE_STOP_TIMEOUT_SECONDS * 1_000)
        self.stop_requested.set()
        runtime = self.runtime
        if runtime is not None:
            runtime.stop()
        service_phase("service-stop-requested")

    def GetAcceptedControls(self):
        return super().GetAcceptedControls() | win32service.SERVICE_ACCEPT_SESSIONCHANGE

    def SvcOtherEx(self, control, event_type, data):
        if control != win32service.SERVICE_CONTROL_SESSIONCHANGE:
            return super().SvcOtherEx(control, event_type, data)
        runtime = self.runtime
        if runtime is not None and data and event_type in (WTS_SESSION_LOCK, WTS_SESSION_UNLOCK):
            runtime.session_changed(data[0], event_type == WTS_SESSION_LOCK)

    def SvcDoRun(self):
        service_phase("service-run-enter")
        data_dir = default_data_dir()
        logging.basicConfig(handlers=[RotatingFileHandler(data_dir / "agent.log", maxBytes=1_048_576, backupCount=2, encoding="utf-8")],
                            level=logging.WARNING, format="%(asctime)s %(levelname)s %(message)s")
        logging.getLogger("openguard").setLevel(logging.INFO)
        while not self.stop_requested.is_set():
            if not self.run_configuration(data_dir):
                break

    def run_configuration(self, data_dir):
        """Return True only when a pre-enrollment proxy must adopt a committed configuration."""
        config_path = data_dir / "config.json"
        paired = config_path.is_file()
        cache = None
        runtime = None
        watcher = None
        watcher_done = threading.Event()
        configuration_published = threading.Event()
        try:
            if paired:
                config = Config.read(config_path)
            else:
                settings = public_release()
                config = Config(**{key: value for key, value in settings.items() if key != "version"}, child_sid="S-1-5-18")
            cache = Cache(data_dir / "cache.sqlite3", load_cache_key(data_dir / "cache-key.dpapi"))
            runtime = AgentRuntime(config, cache, ApiClient(config, cache) if paired else None, data_dir,
                                   pre_enrollment=not paired)
            self.runtime = runtime
            service_phase("runtime-created")
            if self.stop_requested.is_set():
                runtime.stop()
            if not paired:
                def wait_for_enrollment():
                    while not watcher_done.wait(.25) and not self.stop_requested.is_set():
                        # Enrollment writes a temporary file and atomically publishes config.json
                        # only after the cache already holds verified credentials and policy.
                        if config_path.is_file():
                            configuration_published.set()
                            runtime.stop()
                            return
                watcher = threading.Thread(target=wait_for_enrollment, daemon=True, name="OGK-Enrollment-Watcher")
                watcher.start()
            servicemanager.LogInfoMsg("OpenGuard Kids service started. DNS scope is machine-wide; app and time limits use the enrolled session.")
            runtime.run()
            service_phase("runtime-returned")
            return configuration_published.is_set() and not self.stop_requested.is_set()
        except BaseException:
            logging.exception("Service stopped after a recoverable management failure.")
            servicemanager.LogErrorMsg("OpenGuard Kids stopped. Review its protected diagnostic log and enrolled session worker.")
            raise
        finally:
            watcher_done.set()
            if watcher:
                watcher.join()
            if runtime is None or runtime.dns_shutdown_restored is not True:
                # Recover after early startup failure or an incomplete Runtime restore.
                if self.stop_requested.is_set():
                    self.ReportServiceStatus(win32service.SERVICE_STOP_PENDING,
                                             waitHint=SERVICE_STOP_TIMEOUT_SECONDS * 1_000)
                    service_phase("service-stop-fallback-dns-restore")
                try:
                    DNSAdapters(data_dir / "dns-adapters.json").restore(
                        preserve_ownership=runtime is None or not runtime.purged)
                except (OSError, ValueError, RuntimeError):
                    logging.exception("Machine DNS restoration requires administrator review.")
            elif self.stop_requested.is_set():
                service_phase("service-stop-dns-restored")
            if cache:
                cache.close()
            if self.runtime and self.runtime.purged:
                for name in ("config.json", "cache-key.dpapi"):
                    (data_dir / name).unlink(missing_ok=True)
                from ogk_agent.installation import clear_child_sid, tray_task
                clear_child_sid()
                tray_task("", remove=True)
            self.runtime = None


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
