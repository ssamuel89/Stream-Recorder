# Live Stream Recorder

A local live-stream recording app with a small web dashboard. Add Twitch channels or YouTube live URLs once, leave the app running, and it will periodically check offline sources and start recording when they go live.

The recorder uses [Streamlink](https://streamlink.github.io/) for live-stream access. Current Streamlink releases automatically filter Twitch embedded ad segments; older releases used `--twitch-disable-ads`, and this app detects that legacy flag if present. During Twitch ad breaks the output pauses, so the resulting recording should contain gaps rather than advert footage. Twitch auth can optionally be passed to Streamlink for accounts with ad-free entitlements such as Turbo or channel subscriptions.

## Setup

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install --upgrade pip
.\.venv\Scripts\python -m pip install -r requirements.txt
```

## Run

```powershell
.\.venv\Scripts\python -m twitch_recorder --host 127.0.0.1 --port 8765
```

Open `http://127.0.0.1:8765`.

Recordings are written to `recordings/<provider>/<source>/<yyyy-mm-dd>/` by default. App state is stored in `data/state.json`.

## Recording Behavior

- Sources can be enabled or disabled from the dashboard.
- Offline sources are checked on their configured interval.
- Live sources are recorded immediately after a successful probe.
- Streamlink is launched with conservative retry and timeout settings for live HLS streams.
- If a stream ends normally or the source goes offline, the app returns to waiting.
- If Streamlink exits because of a transient network or stream issue, the source is retried with capped exponential backoff.
- Long Twitch ad pauses are tolerated with a larger stream timeout, and current Streamlink Twitch ad filtering keeps Twitch ad segments out of the output.

## Supported Sources

- Twitch channels by name or `twitch.tv/<channel>` URL.
- YouTube live URLs in these forms: `youtube.com/watch?v=...`, `youtu.be/...`, `youtube.com/@handle/live`, and `youtube.com/channel/.../live`.
- YouTube support is live-only. Finished YouTube videos, protected videos, and VOD/archive downloads are outside this app's current Streamlink-based scope.
- YouTube ads and creator-baked sponsorships are not separately removed by this app.

## Twitch Authentication

The app can pass a user-owned Twitch OAuth token to Streamlink for Twitch sources only. If the Twitch account has Turbo or channel-specific ad-free access, Twitch may serve an ad-free stream and avoid the recording gaps that happen when embedded ads are filtered. This is not guaranteed, and it does not remove creator-baked sponsorships or content that is part of the stream.

The token value is never stored in `data/state.json` or returned by `/api/status`. The dashboard stores only where to read it from:

- `Token Env Var`: environment variable name, default `TWITCH_RECORDER_TWITCH_OAUTH_TOKEN`.
- `Token File`: optional path to a file containing only the token.

Environment variable examples:

```powershell
$env:TWITCH_RECORDER_TWITCH_OAUTH_TOKEN = "your-token"
.\.venv\Scripts\python -m twitch_recorder --host 127.0.0.1 --port 8765
```

```bash
export TWITCH_RECORDER_TWITCH_OAUTH_TOKEN="your-token"
python -m twitch_recorder --host 127.0.0.1 --port 8765
```

Token file example:

```bash
printf '%s' 'your-token' > ./secrets/twitch_oauth_token
export TWITCH_RECORDER_TWITCH_OAUTH_TOKEN_FILE="$PWD/secrets/twitch_oauth_token"
python -m twitch_recorder --host 127.0.0.1 --port 8765
```

For Docker, pass the token directly or mount a token file:

```bash
docker run --rm \
  -p 8765:8765 \
  -e TWITCH_RECORDER_TWITCH_OAUTH_TOKEN \
  -v "$PWD/data:/app/data" \
  -v "$PWD/recordings:/app/recordings" \
  twitch-recorder:local
```

```bash
docker run --rm \
  -p 8765:8765 \
  -e TWITCH_RECORDER_TWITCH_OAUTH_TOKEN_FILE=/run/secrets/twitch_oauth_token \
  -v "$PWD/secrets/twitch_oauth_token:/run/secrets/twitch_oauth_token:ro" \
  -v "$PWD/data:/app/data" \
  -v "$PWD/recordings:/app/recordings" \
  twitch-recorder:local
```

Treat the token like a password. Revoke it from your Twitch account if it is exposed.

## Network Routing

The dashboard can route Streamlink traffic through a proxy from **Settings -> Network**. This is useful when you have a SOCKS or HTTP proxy endpoint in a region where Twitch does not serve ads to your account or channel.

Supported proxy URL examples:

```text
socks5h://user:pass@pl.example-vpn.net:1080
http://user:pass@proxy.example:8080
```

Use `socks5h://` when available so DNS lookups are routed through the proxy as well. The default scope is `Twitch only`, so YouTube sources stay direct unless you change `Apply To` to `All sources`.

Proxy credentials can be stored in `data/state.json`, so treat that file as sensitive if your proxy URL includes a username or password. API responses and the dashboard redact proxy passwords as `:****@`.

## Streamlink Install and Updates

The app checks PyPI periodically for newer Streamlink releases and shows the result in the dashboard health panel. The default interval is 24 hours, with a one-hour minimum to avoid noisy update traffic. You can enable or disable the check, change the interval, or run a manual check from the settings panel.

If Streamlink is missing or does not report a version, the app can automatically install the latest Streamlink package into the same Python environment that is running the dashboard. This only runs for missing/unverifiable Streamlink installs; existing versions are not automatically upgraded. The setting is enabled by default and can be disabled from the Advanced settings panel.

Version update checks are informational only. They do not install updates or interrupt active recordings.

## Streamlink Options

The settings panel exposes the main Streamlink recording knobs:

- Output file extension.
- FFmpeg output format via `--ffmpeg-fout`.
- Retry counts and stream/segment timeouts.
- HLS playlist reload attempts.
- Optional Streamlink proxy routing via `--http-proxy`.
- Automatic install for missing Streamlink.
- Advanced extra Streamlink arguments.

Streamlink's `--ffmpeg-fout` only applies when Streamlink is muxing streams, such as separate audio/video inputs. For direct HLS outputs, the file extension may be only a filename label unless the stream requires muxing.

## Docker

Build and run the image directly:

```bash
docker build -t twitch-recorder:local .
docker run --rm \
  -p 8765:8765 \
  -v "$PWD/data:/app/data" \
  -v "$PWD/recordings:/app/recordings" \
  twitch-recorder:local
```

PowerShell equivalent:

```powershell
docker build -t twitch-recorder:local .
docker run --rm `
  -p 8765:8765 `
  -v "${PWD}/data:/app/data" `
  -v "${PWD}/recordings:/app/recordings" `
  twitch-recorder:local
```

### Docker Compose Dev Workflow

Compose is the recommended Docker workflow while changing the app. It bind-mounts this checkout into `/app`, so edits to `twitch_recorder/`, `tests/`, or static assets stay on your machine and are visible inside the container.

```bash
docker compose up --build
```

Windows helper:

```powershell
.\scripts\docker\dev.ps1
```

Linux helper:

```bash
bash scripts/docker/dev.sh
```

After changing Python code, restart the container so the process reloads the module:

```bash
docker compose restart twitch-recorder
```

Run tests inside the container:

```bash
docker compose run --rm --no-deps twitch-recorder python -W default -m unittest discover -s tests
```

Or use the helpers:

```powershell
.\scripts\docker\test.ps1
```

```bash
bash scripts/docker/test.sh
```

Stop the container:

```bash
docker compose down
```

### Docker VPN Sidecar

For full-container VPN routing, use the standalone VPN compose file. It runs the recorder through a Gluetun network namespace while still bind-mounting this checkout into `/app`, so code and UI changes remain editable on the host.

```bash
cp .env.vpn.example .env.vpn
# Edit .env.vpn with your provider details and WireGuard values.
docker compose --env-file .env.vpn -f compose.vpn.yaml up --build
```

The dashboard is still published on `TWITCH_RECORDER_HOST_PORT`, default `8765`, but the recorder's outbound traffic exits through the VPN container. The sample defaults `SERVER_COUNTRIES` to `Poland`; your VPN provider must support the region and variables you configure.

Docker configuration can be adjusted with environment variables:

- `TWITCH_RECORDER_HOST_PORT`: host port exposed by Compose, default `8765`.
- `TWITCH_RECORDER_CONTAINER_PORT`: app port inside the container, default `8765`.
- `TWITCH_RECORDER_HOST`: app bind host inside the container, default `0.0.0.0`.
- `TWITCH_RECORDER_DATA_DIR`: app state path inside the container, default `/app/data`.
- `TWITCH_RECORDER_STREAMLINK_PROXY_ENABLED`: optional default for proxy routing, `true` or `false`.
- `TWITCH_RECORDER_STREAMLINK_PROXY_URL`: optional default Streamlink proxy URL.
- `TWITCH_RECORDER_STREAMLINK_PROXY_APPLY_TO`: optional proxy scope, `twitch` or `all`.
- `TWITCH_RECORDER_TWITCH_OAUTH_TOKEN`: optional Twitch OAuth token passed to Streamlink for Twitch sources.
- `TWITCH_RECORDER_TWITCH_OAUTH_TOKEN_FILE`: optional token file path inside the container.
- `TWITCH_RECORDER_TWITCH_OAUTH_TOKEN_ENV`: optional name of the env var the app should read, default `TWITCH_RECORDER_TWITCH_OAUTH_TOKEN`.
- `UID` and `GID`: Linux file ownership for bind-mounted recordings, default `1000`.

## Wrapper Scripts

### Windows Foreground Run

```powershell
.\scripts\windows\install.ps1
.\scripts\windows\run.ps1 -HostName 127.0.0.1 -Port 8765
```

Use `-HostName 0.0.0.0` only if you want the dashboard reachable from other machines on the network.

### Windows Service With NSSM

Windows services need a service wrapper because this app is a normal Python process. The included script uses [NSSM](https://nssm.cc/usage).

Run PowerShell as Administrator:

```powershell
.\scripts\windows\install.ps1
.\scripts\windows\install-service-nssm.ps1 -NssmPath C:\Tools\nssm\nssm.exe -Start
```

Manage the service:

```powershell
Get-Service TwitchRecorder
nssm status TwitchRecorder
nssm restart TwitchRecorder
nssm stop TwitchRecorder
.\scripts\windows\uninstall-service-nssm.ps1 -NssmPath C:\Tools\nssm\nssm.exe
```

If the project lives under a user profile or OneDrive folder, configure the service to log on as that user in `services.msc` or install the app somewhere the service account can read and write. Service logs are written to `logs/`.

### Linux Foreground Run

```bash
bash scripts/linux/install.sh
HOST=127.0.0.1 PORT=8765 bash scripts/linux/run.sh
```

Use `HOST=0.0.0.0` only if you want the dashboard reachable from other machines on the network.

### Linux systemd Service

Install dependencies, then create and start a system-level `systemd` service:

```bash
bash scripts/linux/install.sh
sudo SERVICE_USER="$USER" APP_DIR="$PWD" bash scripts/linux/install-systemd.sh
```

Customize host, port, data location, or service name:

```bash
sudo SERVICE_USER="$USER" \
  APP_DIR="$PWD" \
  SERVICE_NAME=twitch-recorder \
  HOST=127.0.0.1 \
  PORT=8765 \
  DATA_DIR="$PWD/data" \
  bash scripts/linux/install-systemd.sh
```

Manage the service:

```bash
sudo systemctl status twitch-recorder
sudo journalctl -u twitch-recorder -f
sudo systemctl restart twitch-recorder
sudo systemctl stop twitch-recorder
sudo bash scripts/linux/uninstall-systemd.sh
```

The generated unit uses `Restart=always` and `RestartSec=10`, so the OS will restart the dashboard if the process exits unexpectedly. The app still manages source-specific stream retries internally.

## Notes

- Streamlink is installed automatically if it is missing and auto-install is enabled. You can still install it yourself or set a custom executable path in the dashboard.
- Twitch and YouTube can change stream delivery. Keeping Streamlink current is the best way to preserve reliable stream extraction and Twitch ad filtering.
- The default file extension is `.ts` because Streamlink writes the transport stream it receives. You can change the extension in settings if you prefer a different container label.
