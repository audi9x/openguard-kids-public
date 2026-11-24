# Shared Windows installer

The same `OpenGuardKids-Setup.exe` is used by every family. Only public Supabase configuration, an independently pinned Ed25519 public key and HTTPS certificate fingerprint are bundled. Enrollment codes and device credentials are obtained after installation and never become installer build inputs.

## Build on Windows x64

Use the Agent virtual environment with its runtime requirements, then install `requirements-build.txt`. Install the official Inno Setup compiler; the project build uses `.tools/InnoSetup/ISCC.exe` or accepts `--compiler PATH`.

```powershell
.venv\Scripts\python.exe -m pip install -r requirements.txt -r packaging\requirements-build.txt
.venv\Scripts\python.exe packaging\build.py
```

The builder validates matching Python/resource/Inno versions, runs `npm run build` against the current React source, freezes three EXEs, runs their diagnostics without host changes, and compiles Inno Setup. Output is `dist/0.1.8/OpenGuardKids-Setup.exe` with `release-manifest.json`, `frontend-asset-manifest.json` and `SHA256SUMS.txt`. Older versioned release directories are preserved. Installation and machine DNS require separate Windows lab verification.

Use `packaging/build.py --candidate` to build a local test installer under `.build/candidate-<version>-<timestamp>` while retaining the release artifact of the same version.

The frontend manifest is also installed beside the EXEs. It records exact source-input and packaged file hashes; the build rejects source changes during compilation and stale frontend files. `--skip-freeze` is accepted only when the recorded Python freeze inputs still match current source. Child combobox/focus markers establish that those assets were bundled, not that browser interactions passed.

After an explicitly authorized installation or upgrade, compare the installed bytes without changing services, enrollment or DNS:

```powershell
.venv\Scripts\python.exe packaging\verify_installed_payload.py
```

The read-only verifier checks all frontend files, detects stale assets, and compares the installed EXE hashes and public version to the reviewed release. Defaults follow `ogk_agent.__version__` and save the receipt in the parent application's `docs/testing` directory. Pass explicit paths to inspect an older release. Actual Child browser rendering and request behavior require their separate acceptance test.

The output is currently **unsigned**. The official Inno Setup compiler download was Authenticode-verified; that does not sign the generated OpenGuard installer. SmartScreen reputation/signature acceptance must not be claimed. The fixed protected installation directory is `%ProgramFiles%\OpenGuardKids`.

## Runtime boundaries

The machine DNS build still requires installation, browser filtering, session switching and recovery verification on a separate authorized Windows machine before publication.

Opening UI is independent from child enforcement. Any unelevated account, including a filtered-token member of Administrators, can open the local read-only viewer from Desktop/Start Menu `--open-ui`. It publishes sanitized local version/Service/enrollment-present facts, no private child data or fabricated Cloud-online state. Viewer never starts Service, pulses, locks Windows or changes DNS; a disabled Service stays disabled. Pairing UAC is requested only after an eligible standard user explicitly chooses pairing.

The enforcing child must own the actual active WTS logon session and be a Standard User. A secondary `RunAs`/`CreateProcessWithLogonW` child token on a parent's desktop is refused for enforcement, including by the central workstation-lock wrapper. Lab start/restart helpers also refuse that arrangement before starting management. Do not use it for runtime acceptance: Windows locking acts on the interactive desktop. Never restart the disabled0.1.0 host lab as part of routine verification.

- `OpenGuardKidsService.exe`: automatic LocalSystem SCM service with restart delays of 1, 10 and 30 seconds. Setup starts the service and verifies the machine-wide DNS route. DNS is forwarded before enrollment and filtered by signed policy afterward. App and time limits require a verified child session and a visible Tray.
- `OpenGuardKids.exe`: unelevated GUI/Tray. Any account can view sanitized local status without enabling enforcement; a Standard User whose SID matches the active WTS owner and enrollment can use full Child UI. Before pairing it opens guidance, with UAC requested only by the explicit eligible pairing button. Administrators cannot be enrolled as the enforcing child.
- `OpenGuardKidsAdmin.exe`: protected installation, enrollment, exit and uninstall commands. Enrollment uses UAC and prompts for the eight-character code. Code/token values do not enter process arguments or logs.
- `%ProgramData%\OpenGuardKids`: SYSTEM/Administrators-only writable data and machine-DPAPI-protected AES cache key. Tray and frontend do not read device tokens.

Setup creates the protected cache, starts the Service and confirms Windows resolves through the proxy. DNS serves all Windows accounts. Installation and upgrade preserve previously enrolled devices. Rollback restores the previous adapter setup and leaves its original administrative pause in place. Application monitoring and enforcement run in the enrolled Standard User session.

The installer includes no Chrome extension or Native Messaging host. The Service measures time for Windows applications, including browsers, and collects domain query/block counts through the DNS Proxy. Browser-host settings and old installed payload files are retired during an in-place upgrade; cached and historical events are preserved.

The current app-window host requires an existing Google Chrome installation. It uses a dedicated profile plus `--disable-sync`; it does not modify personal browser settings, disable extensions/sandbox/TLS, fall back to Edge or install a browser. Edge-only machines are not accepted by this candidate. The local Bridge serves Vietnamese HTML with `translate="no"` and Google's `notranslate` meta before scripts; Parent web HTML is unchanged.

## Explicit authorized lab tests

Run the harness as Administrator only on a machine explicitly authorized for the experiment:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File packaging\test-installer-lab.ps1 -Action Install -InstallerPath C:\Path\To\OpenGuardKids-Setup-0.1.8-LAB.exe -ExpectedSha256 REVIEWED_HASH
# Perform the separately authorized enrollment/standard-user runtime tests.
powershell.exe -NoProfile -ExecutionPolicy Bypass -File packaging\test-installer-lab.ps1 -Action Uninstall
```

The install phase leaves the Service running in forwarding mode before pairing and verifies Setup reported a working Windows DNS path. Uninstall stops the Service and the Tray task, then restores saved DNS. It preserves the installation if DNS restoration fails. Online uninstall attempts to sign out the device Auth session. Offline uninstall erases local secrets. Parents can remove the device in Parent Web to revoke it remotely.

For explicit lab enrollment automation, the code can be supplied through redirected stdin, never a command-line value:

```text
OpenGuardKidsAdmin.exe enroll-cli --child-sid STANDARD_USER_SID --device-name Lab-PC --code-stdin --defer-start
```

`--defer-start` registers the enrolled user's task and lets the real interactive user launch Tray. All standard-account, independent-key and existing-enrollment checks remain active. Production users should use the graphical pairing flow.

The harness runs Setup and its DNS changes on an authorized test machine. The result covers installation and restoration. Browser blocking and child-session enforcement require separate tests.
