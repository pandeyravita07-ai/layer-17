# PROJECT_STATE

## Current Phase
- **UI + Bridge reliability remediation:** IMPLEMENTED in the latest public build.
- **Android Debug APK:** BUILD SUCCESS (GitHub Actions run `52455462151`, commit `eb39a76d12c1c02dc364adb4aa71d2613fadf0ea`).
- **Bridge integration tests:** 22/22 PASS; `node --check ui/app.js` PASS.
- **Private Business Orchestrator integration:** NOT CONNECTED / NOT TESTED.

## Repository Boundary
- `layer-17` is public and must remain free of credentials, API keys, `.env`, runtime databases, user data, and proprietary private Orchestrator source.
- Keep private business logic and backend credentials in the private repository/runtime.
- Do not copy tokens into browser bundles or committed files.

## Architecture
- Runtime: Python 3.12 standard library; Termux/Ubuntu compatible.
- Bridge default bind: `127.0.0.1:8787`.
- Persistent local storage: SQLite under ignored `.bridge_data/`.
- Adapter: `LocalStubAdapter` is selected when `ORCHESTRATOR_BACKEND_URL` is unset. `HttpOrchestratorAdapter` is a starting point, not a verified production integration.
- UI uses a separate Bridge API and session token; the private backend is not merged into the public UI bundle.

## Verified UI / Bridge Fixes
- Bridge reachability is now shown separately from private Orchestrator connectivity.
- API helper checks HTTP status and API-level `ok:false` responses; failed actions no longer report false success.
- Studio preview now supports relative files from imported ZIP projects and runs page scripts in an isolated sandbox. The sandbox does not receive same-origin privileges and blocks network/API connections.
- Upload JSON limit increased to 28 MiB to support the Studio ZIP importer limits.
- Product ID and version input are validated before filesystem paths are created.
- Task action buttons are status-aware and show that actions currently update local Bridge task records only.
- Command Console only handles the documented command patterns; unsupported free-form text is not sent as arbitrary backend commands.
- Route selection is labelled as registry preview only; it does not issue an inference request.
- Added guarded refresh polling, persisted theme selection, and more usable mobile touch targets and preview sizing.
- UI DOM scan: 93 unique IDs; no duplicate IDs and no required JS element IDs missing.

## Important Functional Boundaries — Do Not Misrepresent
- `GET /api/v1/agents` currently reads local Bridge SQLite records; automatic sync from the private Orchestrator is not implemented.
- Task start/pause/resume/retry/cancel currently changes Bridge task records. It does not command real agent workers.
- Provider and model forms save registry metadata. They do not save API keys, test credentials, or send provider inference requests.
- Routing selects a model record from the registry; it is not an actual model/API call.
- Recovery diagnosis records a recommendation; live worker restart/fallback is not connected.
- Private backend health and API compatibility remain unverified until the private Orchestrator repo/API contract is attached and integrated.

## Verification
- GitHub Actions APK run: `52455462151` — SUCCESS.
- Validation step: `node --check ui/app.js` — PASS.
- Python integration suite: `Ran 22 tests` — `OK`.
- Capacitor / Gradle: `BUILD SUCCESSFUL`.
- APK artifact: `layer-17-debug-apk`, artifact ID `18118275032`, 3,393,215-byte ZIP; contains `app-debug.apk`.
- Gitleaks Secret Scan v3: run `52455671503` — SUCCESS.
- An earlier Gitleaks v2 run failed because that action version required a license env in this runner context; the workflow was upgraded to v3 and the subsequent scan succeeded.
- APK pipeline emits a Node 20 deprecation warning from some pinned build actions; it does not fail the current build. Upgrade those action versions after compatibility verification.

## Next Steps
1. Install the latest debug APK and perform real-device visual/touch QA on the target Android phone.
2. Capture any remaining broken screen or touch behavior with screenshots and exact action sequence; fix observed issues before backend connection.
3. Once UI acceptance is reached, attach the private Orchestrator API contract/repository and implement the real adapter, agent/task sync, worker controls, provider inference, and event streaming.
4. Preserve existing Bridge data and token; do not reset or delete `.bridge_data/` during UI/backend work.


## 2026-12-29 Follow-up Build Audit
- The previous green APK build did not verify device networking or Android Studio import interactions.
- Fixed the Studio paste validator by moving HTML document detection into a separately testable helper; common HTML5 doctype and HTML root tags are covered by Node tests.
- Android Capacitor origin is configured as `http://localhost` for local-only Termux Bridge access. Android cleartext policy is restricted to the `localhost` domain; remote cleartext HTTP remains denied.
- The APK contains the UI only. The Python Bridge deliberately remains a separate Termux process with persistent `.bridge_data/`; the Settings screen now explains setup and token retrieval.
- Import success now renders the just-created product immediately, even when a background refresh is already in progress.
- New tests cover the paste validator and generated Android network-security configuration. A successful APK build still does not prove that the private Business Orchestrator is connected; that remains unverified.
