# Live Stream Recorder

A local live-stream recording app with a small web dashboard. Add Twitch channels or YouTube live URLs once, leave the app running, and it will periodically check offline sources and start recording when they go live.

The recorder uses [Streamlink](https://streamlink.github.io/) for live-stream access. Current Streamlink releases automatically filter Twitch embedded ad segments; older releases used `--twitch-disable-ads`, and this app detects that legacy flag if present. During Twitch ad breaks the output pauses, so the resulting recording should contain gaps rather than advert footage.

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

## Streamlink Updates

The app checks PyPI periodically for newer Streamlink releases and shows the result in the dashboard health panel. The default interval is 24 hours, with a one-hour minimum to avoid noisy update traffic. You can enable or disable the check, change the interval, or run a manual check from the settings panel.

Update checks are informational only. They do not install packages or interrupt active recordings.

## Streamlink Options

The settings panel exposes the main Streamlink recording knobs:

- Output file extension.
- FFmpeg output format via `--ffmpeg-fout`.
- Retry counts and stream/segment timeouts.
- HLS playlist reload attempts.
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

Docker configuration can be adjusted with environment variables:

- `TWITCH_RECORDER_HOST_PORT`: host port exposed by Compose, default `8765`.
- `TWITCH_RECORDER_CONTAINER_PORT`: app port inside the container, default `8765`.
- `TWITCH_RECORDER_HOST`: app bind host inside the container, default `0.0.0.0`.
- `TWITCH_RECORDER_DATA_DIR`: app state path inside the container, default `/app/data`.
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

- Streamlink must be installed and on `PATH`, or set a custom executable path in the dashboard.
- Twitch and YouTube can change stream delivery. Keeping Streamlink current is the best way to preserve reliable stream extraction and Twitch ad filtering.
- The default file extension is `.ts` because Streamlink writes the transport stream it receives. You can change the extension in settings if you prefer a different container label.
