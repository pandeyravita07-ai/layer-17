# Android Control Center setup

The APK is the Android control UI. The Python Bridge remains a separate Termux process so its SQLite database, token, Studio uploads, and other local data survive APK reinstallations and UI updates.

## Start the local Bridge

From the root of the Bridge project in Termux:

```bash
python -m bridge.cli setup
python -m bridge.cli start
```

Run `setup` only once; it is safe to repeat. Keep the Bridge process running while using the APK. The default Bridge binds to `127.0.0.1:8787` and is intended for same-device access.

Copy the generated session token:

```bash
cat .bridge_data/bridge.token
```

In the APK, open **More → Connection settings**, keep the default URL `http://localhost:8787`, paste the token, and choose **Save & Connect**. Do not share the token.

## Android network policy

The APK uses an HTTP local origin so the WebView can reach the loopback Bridge and load isolated Studio previews. Android cleartext networking is denied by default and explicitly permitted only for the `localhost` host. The app uses `localhost` rather than an arbitrary LAN address for this local connection.

Do not change the Bridge bind address to `0.0.0.0` or expose the Bridge port to the public internet.

## Backend status

A connected local Bridge does not prove that the private Business Orchestrator is connected. The app will report the adapter/backend status separately. Real agent execution, model inference, and live worker recovery require the private backend adapter to be configured and verified.
