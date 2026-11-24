# Shared Windows installer

The same `OpenGuardKids-Setup.exe` is used by every family. Only public Supabase configuration, an independently pinned Ed25519 public key and HTTPS certificate fingerprint are bundled. Enrollment codes and device credentials are obtained after installation and never become installer build inputs.

## Build on Windows x64

Use the Agent virtual environment with its runtime requirements, then install `requirements-build.txt`. Install the official Inno Setup compiler; the project build uses `.tools/InnoSetup/ISCC.exe` or accepts `--compiler PATH`.

```powershell
.venv\Scripts\python.exe -m pip install -r requirements.txt -r packaging\requirements-build.txt
# From the React app folder first: npm run build
.venv\Scripts\python.exe packaging\build.py
```

The builder validates `release/public-config.json`, freezes three real EXEs, runs their diagnostics without host changes, bundles the existing React Child build and compiles Inno Setup. Output is `dist/0.1.0/OpenGuardKids-Setup.exe` with `release-manifest.json` and `SHA256SUMS.txt`. A passing build is not an installation test.

The output is currently **unsigned**. The official Inno Setup compiler download was Authenticode-verified; that does not sign the generated OpenGuard installer. SmartScreen reputation/signature acceptance must not be claimed. The fixed protected installation directory is `%ProgramFiles%\OpenGuardKids`.

## Runtime boundaries

- `OpenGuardKidsService.exe`: automatic LocalSystem SCM service, restart recovery at 60/120/300 seconds. It exits without management if unpaired and requires the verified visible companion after pairing.
- `OpenGuardKids.exe`: non-elevated GUI/Tray in the enrolled standard user's interactive desktop. It hosts Child web on loopback and opens its visible enrollment flow before pairing. Ordinary administrator accounts cannot be enrolled as the child.
- `OpenGuardKidsAdmin.exe`: explicit installation, enrollment, DNS selection/rollback and uninstallation commands. The graphical enrollment request uses UAC and prompts for the eight-character code. Code/token values do not enter process arguments or logs.
- `%ProgramData%\OpenGuardKids`: SYSTEM/Administrators-only writable data and machine-DPAPI-protected AES cache key. Tray and frontend do not read device tokens.

Installer registration creates the protected empty cache, SCM service and visible launcher at user logon. It does **not** change adapter DNS or begin monitoring. Enrollment adds the least-privileged task for the enrolled Windows SID. DNS is enabled only by the separate visible adapter-selection action after Tray/proxy health checks.

## Explicit authorized lab tests

Run the harness as Administrator only on a machine explicitly authorized for the experiment:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File packaging\test-installer-lab.ps1 -Action Install -ExpectedSha256 REVIEWED_HASH
# Perform the separately authorized enrollment/standard-user runtime tests.
powershell.exe -NoProfile -ExecutionPolicy Bypass -File packaging\test-installer-lab.ps1 -Action Uninstall
```

The install phase leaves the Agent installed and stopped before pairing. The uninstall phase first stops the service, restores saved DNS and stops the Tray task. It aborts deletion if DNS restoration fails. It removes only named OpenGuard runtime files; unknown data files are preserved. Online uninstall attempts to sign out the current device Auth session. Offline uninstall still erases local secrets; Parent should remove the device to revoke it remotely.

For explicit lab enrollment automation, the code can be supplied through redirected stdin, never a command-line value:

```text
OpenGuardKidsAdmin.exe enroll-cli --child-sid STANDARD_USER_SID --device-name Lab-PC --code-stdin --defer-start
```

`--defer-start` registers the enrolled user's task and lets the real interactive user launch Tray. All standard-account, independent-key and existing-enrollment checks remain active. Production users should use the graphical pairing flow.

The harness does not itself create user accounts, change adapter DNS, lock Windows, terminate applications or claim runtime enforcement. Installation and runtime acceptance results are maintained separately under `docs/testing/` in the parent application.
