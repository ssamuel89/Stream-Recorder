const sourcesBody = document.querySelector("#sourcesBody");
const recordingsList = document.querySelector("#recordingsList");
const dependencyEl = document.querySelector("#dependency");
const settingsForm = document.querySelector("#settingsForm");
const addSourceForm = document.querySelector("#addSourceForm");
const serverTime = document.querySelector("#serverTime");
const checkStreamlinkUpdate = document.querySelector("#checkStreamlinkUpdate");
const cleanupRecordings = document.querySelector("#cleanupRecordings");
const recordingsCleanupMessage = document.querySelector("#recordingsCleanupMessage");
const twitchAuthStatus = document.querySelector("#twitchAuthStatus");
const networkProxyStatus = document.querySelector("#networkProxyStatus");

let currentSettings = null;

async function api(path, options = {}) {
  const response = await fetch(path, {
    ...options,
    headers: {
      "Content-Type": "application/json",
      ...(options.headers || {}),
    },
  });
  const payload = await response.json();
  if (!response.ok) {
    throw new Error(payload.error || "Request failed.");
  }
  return payload;
}

function bytes(value) {
  const number = Number(value || 0);
  if (number < 1024) return `${number} B`;
  if (number < 1024 * 1024) return `${(number / 1024).toFixed(1)} KB`;
  if (number < 1024 * 1024 * 1024) return `${(number / 1024 / 1024).toFixed(1)} MB`;
  return `${(number / 1024 / 1024 / 1024).toFixed(2)} GB`;
}

function statusClass(status) {
  if (["recording", "retrying", "checking", "error", "disabled"].includes(status)) {
    return status;
  }
  return "";
}

function renderDependency(info, update, install) {
  const state = info.available ? "Ready" : "Missing";
  const updateText = update
    ? `${escapeHtml(update.message)}${update.next_check_at ? `<br>Next check: ${escapeHtml(update.next_check_at)}` : ""}`
    : "";
  const installText = install ? escapeHtml(install.message) : "";
  dependencyEl.innerHTML = `
    <strong>${state}</strong>
    <span>${escapeHtml(info.message)}</span>
    <span>${escapeHtml(info.version || info.executable)} | ads: ${escapeHtml(info.ad_filtering_mode)}</span>
    ${installText ? `<div class="update-status ${escapeHtml(install.status)}">${installText}</div>` : ""}
    ${updateText ? `<div class="update-status ${escapeHtml(update.status)}">${updateText}</div>` : ""}
  `;
}

function renderSettings(settings) {
  if (JSON.stringify(settings) === JSON.stringify(currentSettings)) return;
  currentSettings = settings;
  settingsForm.streamlink_path.value = settings.streamlink_path;
  settingsForm.recordings_dir.value = settings.recordings_dir;
  settingsForm.recording_extension.value = settings.recording_extension;
  settingsForm.streamlink_ffmpeg_fout.value = settings.streamlink_ffmpeg_fout || "";
  settingsForm.probe_timeout_seconds.value = settings.probe_timeout_seconds;
  settingsForm.streamlink_retry_open.value = settings.streamlink_retry_open;
  settingsForm.streamlink_retry_streams.value = settings.streamlink_retry_streams;
  settingsForm.streamlink_retry_max.value = settings.streamlink_retry_max;
  settingsForm.streamlink_stream_segment_attempts.value = settings.streamlink_stream_segment_attempts;
  settingsForm.streamlink_stream_segment_timeout_seconds.value =
    settings.streamlink_stream_segment_timeout_seconds;
  settingsForm.streamlink_stream_timeout_seconds.value = settings.streamlink_stream_timeout_seconds;
  settingsForm.streamlink_hls_playlist_reload_attempts.value =
    settings.streamlink_hls_playlist_reload_attempts;
  settingsForm.streamlink_extra_args.value = (settings.streamlink_extra_args || []).join("\n");
  settingsForm.streamlink_update_check_enabled.checked = settings.streamlink_update_check_enabled;
  settingsForm.streamlink_auto_install_enabled.checked = settings.streamlink_auto_install_enabled;
  settingsForm.streamlink_proxy_enabled.checked = settings.streamlink_proxy_enabled;
  settingsForm.streamlink_proxy_apply_to.value = settings.streamlink_proxy_apply_to || "twitch";
  settingsForm.streamlink_proxy_url.value = settings.streamlink_proxy_url || "";
  settingsForm.streamlink_update_check_interval_hours.value = Math.max(
    1,
    Math.round(settings.streamlink_update_check_interval_seconds / 3600)
  );
  settingsForm.twitch_auth_token_env.value = settings.twitch_auth_token_env || "";
  settingsForm.twitch_auth_token_file.value = settings.twitch_auth_token_file || "";
}

function renderNetworkProxy(proxy) {
  if (!proxy) {
    networkProxyStatus.innerHTML = "";
    return;
  }
  const state = proxy.enabled ? (proxy.configured ? "Enabled" : "Issue") : "Disabled";
  const level = proxy.enabled ? (proxy.configured ? "recording" : "error") : "disabled";
  networkProxyStatus.innerHTML = `
    <span class="badge ${level}">${escapeHtml(state)}</span>
    <span>${escapeHtml(proxy.message || "")}</span>
  `;
}

function renderTwitchAuth(auth) {
  if (!auth) {
    twitchAuthStatus.innerHTML = "";
    return;
  }
  const state = auth.configured ? "Configured" : auth.error ? "Issue" : "Not configured";
  const level = auth.configured ? "recording" : auth.error ? "error" : "disabled";
  twitchAuthStatus.innerHTML = `
    <span class="badge ${level}">${escapeHtml(state)}</span>
    <span>${escapeHtml(auth.message || "")}</span>
  `;
}

function providerLabel(source) {
  return source.provider === "youtube" ? "YouTube" : "Twitch";
}

function renderSources(sources) {
  sourcesBody.innerHTML = "";
  if (!sources.length) {
    sourcesBody.append(document.querySelector("#emptySourcesTemplate").content.cloneNode(true));
    return;
  }

  for (const source of sources) {
    const runtime = source.runtime || {};
    const status = runtime.status || (source.enabled ? "waiting" : "disabled");
    const row = document.createElement("tr");
    row.innerHTML = `
      <td>
        <div class="channel-name">${escapeHtml(source.display_name || source.target)}</div>
        <span class="provider-badge ${escapeHtml(source.provider)}">${escapeHtml(providerLabel(source))}</span>
        <div class="message">${escapeHtml(source.target)}</div>
        <label class="toggle">
          <input type="checkbox" ${source.enabled ? "checked" : ""} data-action="enabled">
          Enabled
        </label>
      </td>
      <td>
        <span class="badge ${statusClass(status)}">${escapeHtml(status)}</span>
        <div class="message">${escapeHtml(runtime.message || "")}</div>
      </td>
      <td>${escapeHtml(source.quality)}</td>
      <td>${escapeHtml(runtime.next_check_at || "now")}</td>
      <td>${bytes(runtime.size_bytes)}</td>
      <td>
        <div class="controls">
          <button class="secondary" data-action="check" title="Check now">Check</button>
          <button class="secondary" data-action="stop" title="Stop recording" ${status !== "recording" ? "disabled" : ""}>Stop</button>
          <button class="danger" data-action="remove" title="Remove source">Remove</button>
        </div>
      </td>
    `;

    row.querySelector('[data-action="enabled"]').addEventListener("change", async (event) => {
      await api(`/api/sources/${source.source_id}`, {
        method: "PATCH",
        body: JSON.stringify({ enabled: event.target.checked }),
      });
      await refresh();
    });
    row.querySelector('[data-action="check"]').addEventListener("click", async () => {
      await api(`/api/sources/${source.source_id}/check`, { method: "POST", body: "{}" });
      await refresh();
    });
    row.querySelector('[data-action="stop"]').addEventListener("click", async () => {
      await api(`/api/sources/${source.source_id}/stop`, { method: "POST", body: "{}" });
      await refresh();
    });
    row.querySelector('[data-action="remove"]').addEventListener("click", async () => {
      await api(`/api/sources/${source.source_id}`, { method: "DELETE" });
      await refresh();
    });

    sourcesBody.append(row);
  }
}

function renderRecordings(recordings) {
  recordingsList.innerHTML = "";
  if (!recordings.length) {
    recordingsList.innerHTML = '<p class="subtle">No recordings yet.</p>';
    return;
  }
  for (const recording of recordings.slice(0, 12)) {
    const node = document.createElement("div");
    node.className = "recording";
    node.innerHTML = `
      <strong>${escapeHtml(recording.display_name || recording.channel)} | ${escapeHtml(recording.status)}</strong>
      <span>${escapeHtml(recording.started_at || "")}</span>
      <span>${escapeHtml(recording.provider || "twitch")} | ${bytes(recording.size_bytes)} | ${escapeHtml(recording.message || "")}</span>
      <span>${escapeHtml(recording.path || "")}</span>
    `;
    recordingsList.append(node);
  }
}

function setRecordingsCleanupMessage(message, level = "") {
  recordingsCleanupMessage.textContent = message;
  recordingsCleanupMessage.className = `feedback ${level}`.trim();
}

function escapeHtml(value) {
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

async function refresh() {
  const status = await api("/api/status");
  serverTime.textContent = status.server_time;
  renderDependency(status.dependency, status.streamlink_update, status.streamlink_install);
  renderSettings(status.settings);
  renderNetworkProxy(status.network_proxy);
  renderTwitchAuth(status.twitch_auth);
  renderSources(status.sources || status.channels || []);
  renderRecordings(status.recordings);
}

addSourceForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = new FormData(addSourceForm);
  await api("/api/sources", {
    method: "POST",
    body: JSON.stringify({
      target: form.get("target"),
      quality: form.get("quality") || "best",
    }),
  });
  addSourceForm.reset();
  addSourceForm.quality.value = "best";
  await refresh();
});

settingsForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = new FormData(settingsForm);
  const proxyUrl = String(form.get("streamlink_proxy_url") || "").trim();
  const payload = {
    streamlink_path: form.get("streamlink_path"),
    recordings_dir: form.get("recordings_dir"),
    recording_extension: form.get("recording_extension"),
    streamlink_ffmpeg_fout: form.get("streamlink_ffmpeg_fout"),
    probe_timeout_seconds: Number(form.get("probe_timeout_seconds")),
    streamlink_retry_open: Number(form.get("streamlink_retry_open")),
    streamlink_retry_streams: Number(form.get("streamlink_retry_streams")),
    streamlink_retry_max: Number(form.get("streamlink_retry_max")),
    streamlink_stream_segment_attempts: Number(form.get("streamlink_stream_segment_attempts")),
    streamlink_stream_segment_timeout_seconds: Number(
      form.get("streamlink_stream_segment_timeout_seconds")
    ),
    streamlink_stream_timeout_seconds: Number(form.get("streamlink_stream_timeout_seconds")),
    streamlink_hls_playlist_reload_attempts: Number(
      form.get("streamlink_hls_playlist_reload_attempts")
    ),
    streamlink_extra_args: String(form.get("streamlink_extra_args") || "")
      .split("\n")
      .map((line) => line.trim())
      .filter(Boolean),
    streamlink_proxy_enabled: settingsForm.streamlink_proxy_enabled.checked,
    streamlink_proxy_apply_to: form.get("streamlink_proxy_apply_to"),
    twitch_auth_token_env: form.get("twitch_auth_token_env"),
    twitch_auth_token_file: form.get("twitch_auth_token_file"),
    streamlink_update_check_enabled: settingsForm.streamlink_update_check_enabled.checked,
    streamlink_auto_install_enabled: settingsForm.streamlink_auto_install_enabled.checked,
    streamlink_update_check_interval_seconds:
      Number(form.get("streamlink_update_check_interval_hours")) * 3600,
  };
  if (!proxyUrl.includes("****")) {
    payload.streamlink_proxy_url = proxyUrl;
  }
  await api("/api/settings", {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
  currentSettings = null;
  await refresh();
});

checkStreamlinkUpdate.addEventListener("click", async () => {
  await api("/api/streamlink/check-update", { method: "POST", body: "{}" });
  await refresh();
});

cleanupRecordings.addEventListener("click", async () => {
  const confirmed = window.confirm(
    "Clean up stale recording entries and empty failed files? Completed recordings will not be removed."
  );
  if (!confirmed) return;

  cleanupRecordings.disabled = true;
  setRecordingsCleanupMessage("Cleaning up...");
  try {
    const result = await api("/api/recordings/cleanup", { method: "POST", body: "{}" });
    setRecordingsCleanupMessage(
      `Removed ${result.removed_entries} stale entries and deleted ${result.deleted_files} empty files.`,
      result.errors ? "error" : "success"
    );
    await refresh();
  } catch (error) {
    setRecordingsCleanupMessage(error.message, "error");
  } finally {
    cleanupRecordings.disabled = false;
  }
});

refresh().catch((error) => {
  dependencyEl.textContent = error.message;
});
setInterval(() => refresh().catch(() => {}), 2500);
