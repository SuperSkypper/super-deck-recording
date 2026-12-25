import asyncio
import json
import os
import pwd
import re
import signal
import ssl
import subprocess
import tempfile
import time
from datetime import datetime
from pathlib import Path
from urllib.request import Request, urlopen
from uuid import uuid4

import decky

HOME = Path(decky.DECKY_USER_HOME)
STEAMAPPS = HOME / ".local/share/Steam/steamapps"
OUTPUT = HOME / "Videos/Super Deck Recording"
SETTINGS = Path(decky.DECKY_PLUGIN_SETTINGS_DIR) / "settings.json"
LEGACY_NAME = "Super Deck Recording"
LEGACY_SETTINGS = SETTINGS.parent.parent / LEGACY_NAME / SETTINGS.name
LEGACY_PLUGIN = Path(__file__).resolve().parent.parent / LEGACY_NAME / "plugin.json"
LEGACY_NOTICE = "Uninstall Super Deck Recording in Decky before starting a recording."
LOG = Path(decky.DECKY_PLUGIN_LOG_DIR) / "capture.log"
LATEST_RELEASE_API = "https://api.github.com/repos/SuperSkypper/super-deck-recording/releases/latest"
RELEASE_DOWNLOAD = "https://github.com/SuperSkypper/super-deck-recording/releases/latest/download"
RELEASE_ASSET = "Super-Deck-Recorder.zip"
VERSION_PATTERN = re.compile(r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)")


def version_parts(version):
    if not isinstance(version, str) or not VERSION_PATTERN.fullmatch(version):
        raise ValueError("Invalid release version.")
    return tuple(map(int, version.split(".")))


def release_status(installed, release):
    if release.get("draft") or release.get("prerelease"):
        raise ValueError("Expected a stable release.")
    latest = release["tag_name"]
    available = version_parts(latest) > version_parts(installed)
    if not any(asset.get("name") == RELEASE_ASSET and asset.get("state") == "uploaded"
               and asset.get("size", 0) > 0
               for asset in release.get("assets", [])):
        raise ValueError("The latest release is missing its installable ZIP.")
    result = {"installed": installed, "latest": latest, "available": available}
    if available:
        result["url"] = f"{RELEASE_DOWNLOAD}/{RELEASE_ASSET}"
    return result


def steam_os_tls():
    # Decky can run under a bundled Python. Prefer the SteamOS system CA bundle.
    bundle = Path("/etc/ssl/certs/ca-certificates.crt")
    return ssl.create_default_context(cafile=str(bundle) if bundle.is_file() else None)


def fetch_release_year(app_id):
    request = Request(
        f"https://store.steampowered.com/api/appdetails?appids={app_id}&filters=release_date",
        headers={"User-Agent": "Super-Deck-Recorder"},
    )
    try:
        with urlopen(request, timeout=5, context=steam_os_tls()) as response:
            details = json.load(response).get(app_id, {})
        date = details.get("data", {}).get("release_date", {}).get("date", "")
        year = re.search(r"\b(?:19|20)[0-9]{2}\b", date)
        return year[0] if year else None
    except (OSError, ValueError, TypeError, AttributeError) as error:
        decky.logger.warning("Could not look up release year for Steam app %s: %s", app_id, error)
        return None


def recording_stem(started, name, app_id, year=None):
    safe_name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).split()
    safe_name = " ".join(safe_name).encode("utf-8")[:160].decode("utf-8", errors="ignore").strip(" .")
    year_suffix = f" ({year})" if year else ""
    return f"{{{started:%y%m%d-%H%M%S}}} {safe_name or app_id}{year_suffix} {{SD}}"


def deck_user():
    account = pwd.getpwuid(HOME.stat().st_uid)
    runtime = f"/run/user/{account.pw_uid}"
    return {
        "user": account.pw_uid,
        "group": account.pw_gid,
        "extra_groups": os.getgrouplist(account.pw_name, account.pw_gid),
        "env": {
            "HOME": str(HOME), "USER": account.pw_name, "PATH": "/usr/bin:/bin",
            "XDG_RUNTIME_DIR": runtime, "DBUS_SESSION_BUS_ADDRESS": f"unix:path={runtime}/bus",
        },
        "cwd": str(HOME),
    }


def folder_path(path):
    if not isinstance(path, str) or not Path(path).is_absolute() or "\0" in path:
        raise ValueError("Choose an absolute folder path.")
    return Path(path)


def inspect_folder(path):
    directory = path.resolve()
    parent = str(directory.parent) if directory.parent != directory else None
    try:
        # Match Super Deck Logs: read folders directly, without a subprocess.
        dirs = sorted(entry.name for entry in directory.iterdir() if entry.is_dir())
    except FileNotFoundError:
        return {
            "success": False,
            "parent": parent,
            "error": "This folder does not exist yet. Select it to create it.",
        }
    return {"success": True, "dirs": dirs, "parent": parent, "current": str(directory)}


def check_output_folder(path):
    result = subprocess.run(["test", "-d", str(path), "-a", "-w", str(path), "-a", "-x", str(path)],
                            **deck_user(), timeout=5)
    if result.returncode:
        raise RuntimeError("Choose a folder the Steam Deck user can write to.")


def prepare_output_folder(path):
    subprocess.run(["mkdir", "-p", "--", str(path)], **deck_user(), capture_output=True,
                   check=True, timeout=5)
    check_output_folder(path)


def check_latest_release():
    installed = json.loads(Path(__file__).with_name("plugin.json").read_text(encoding="utf-8"))["version"]
    request = Request(LATEST_RELEASE_API, headers={
        "Accept": "application/vnd.github+json",
        "User-Agent": "Super-Deck-Recorder",
    })
    with urlopen(request, timeout=8, context=steam_os_tls()) as response:
        return release_status(installed, json.load(response))


def installed_games():
    libraries = [STEAMAPPS]
    folders = STEAMAPPS / "libraryfolders.vdf"
    if folders.is_file():
        libraries.extend(Path(folder) / "steamapps" for folder in re.findall(
            r'"path"\s+"([^"]+)"', folders.read_text(encoding="utf-8", errors="replace")
        ))
    games = {}
    for library in dict.fromkeys(libraries):
        for manifest in library.glob("appmanifest_*.acf"):
            app_id = manifest.stem.removeprefix("appmanifest_")
            name = re.search(r'"name"\s+"([^"]+)"', manifest.read_text(encoding="utf-8", errors="replace"))
            if app_id.isdecimal() and name:
                games[app_id] = name[1]
    return games


def running_games():
    # Deck Logs: the waitforexitandrun wrapper distinguishes play from updates.
    result = subprocess.run(["ps", "-e", "-o", "args="], check=True,
                            capture_output=True, text=True, errors="replace", timeout=3)
    return set(re.findall(
        r"(?m)^[ \t]*(?:\S*/)?reaper\s+SteamLaunch\s+AppId=([0-9]+)\s+.*\bwaitforexitandrun\b",
        result.stdout,
    ))


def game_stream(properties, app_id):
    try:
        pid = int(properties.get("application.process.id", "0"))
        if pid <= 0:
            return False
        environment = Path(f"/proc/{pid}/environ").read_bytes().split(b"\0")
    except (ValueError, OSError):
        return False
    return any(f"{key}={app_id}".encode() in environment for key in ("SteamAppId", "SteamGameId"))


def encoder_command(device, monitor, mic, output, audio_label="Game"):
    return [
        "ffmpeg", "-hide_banner", "-loglevel", "warning", "-nostdin", "-n",
        "-vaapi_device", device,
        "-thread_queue_size", "64", "-f", "yuv4mpegpipe", "-i", "pipe:0",
        "-thread_queue_size", "256", "-f", "pulse", "-i", monitor,
        "-thread_queue_size", "256", "-f", "pulse", "-i", mic,
        "-filter_complex", "[1:a][2:a]amix=inputs=2:duration=longest:normalize=1[mix]",
        "-map", "0:v:0", "-map", "[mix]", "-map", "1:a:0", "-map", "2:a:0",
        "-vf", "format=nv12,hwupload", "-c:v", "h264_vaapi", "-qp", "22", "-g", "120",
        "-c:a", "aac", "-b:a", "160k", "-shortest",
        "-metadata:s:a:0", f"handler_name={audio_label} + microphone",
        "-metadata:s:a:1", f"handler_name={audio_label}",
        "-metadata:s:a:2", "handler_name=Steam Deck microphone",
        "-disposition:a:0", "default", "-disposition:a:1", "0", "-disposition:a:2", "0",
        "-movflags", "+hybrid_fragmented+frag_keyframe",
        "-f", "mp4", str(output),
    ]


class Capture:
    def __init__(self, app_id, name, folder):
        self.app_id = app_id
        self.name = name
        self.folder = folder
        self.started = datetime.now()
        self.options = deck_user()
        self.modules = []
        self.moved = {}
        self.video = None
        self.encoder = None
        self.started_at = None
        self.sink = f"super_deck_recording_{uuid4().hex[:10]}"
        stem = recording_stem(self.started, name, app_id)
        self.partial = folder / f"{stem}.{self.sink[-10:]}.partial.mp4"

    def run(self, *args):
        result = subprocess.run(args, **self.options, capture_output=True,
                                text=True, errors="replace", timeout=5)
        if result.returncode:
            raise RuntimeError(result.stderr.strip() or f"{args[0]} failed.")
        return result.stdout.strip()

    def pulse(self, kind):
        return json.loads(self.run("pactl", "--format=json", "list", kind))

    def route_game(self):
        if self.app_id is None:
            return
        for stream in self.pulse("sink-inputs"):
            props = stream.get("properties", {})
            index = stream["index"]
            if stream["sink"] != self.sink_index and game_stream(props, self.app_id):
                try:
                    self.run("pactl", "move-sink-input", str(index), self.sink)
                except RuntimeError:
                    continue  # The game can close a stream while we are moving it.
                self.moved[index] = (stream["sink"], props.get("application.process.id"))

    def internal_mic(self):
        for source in self.pulse("sources"):
            name = source["name"]
            port = source.get("active_port")
            if isinstance(port, dict):
                port = port.get("name")
            if name.endswith(".monitor"):
                continue
            if port == "analog-input-internal-mic" or (port and
                    ("internal-mic" in port.lower() or "digital-mic" in port.lower())):
                return name
        raise RuntimeError("Select the Steam Deck internal microphone in Steam audio settings.")

    def start(self):
        muxer = self.run("ffmpeg", "-hide_banner", "-h", "muxer=mp4")
        if "hybrid_fragmented" not in muxer:
            raise RuntimeError("The installed FFmpeg does not support hybrid fragmented MP4.")
        graph = json.loads(self.run("pw-dump"))
        if not any(node.get("info", {}).get("props", {}).get("node.name") == "gamescope"
                   for node in graph if node.get("type") == "PipeWire:Interface:Node"):
            raise RuntimeError("Gamescope capture is unavailable. Switch to Gaming Mode.")
        for element in ("pipewiresrc", "y4menc"):
            try:
                self.run("gst-inspect-1.0", element)
            except (OSError, RuntimeError) as error:
                raise RuntimeError(f"Required GStreamer element is unavailable: {element}.") from error
        device = next((str(node) for node in sorted(Path("/dev/dri").glob("renderD*"))
                       if (Path("/sys/class/drm") / node.name / "device/vendor").read_text().strip() == "0x1002"), None)
        if not device:
            raise RuntimeError("The AMD GPU render device is unavailable.")

        mic = self.internal_mic()
        self.playback = self.run("pactl", "get-default-sink")
        if self.folder == OUTPUT:
            self.run("mkdir", "-p", "--", str(self.folder))
        check_output_folder(self.folder)
        audio_monitor = f"{self.playback}.monitor"
        if self.app_id is not None:
            self.modules.append(self.run("pactl", "load-module", "module-null-sink",
                                         f"sink_name={self.sink}", "rate=48000", "channels=2"))
            self.sink_index = next((sink["index"] for sink in self.pulse("sinks") if sink["name"] == self.sink), None)
            if self.sink_index is None:
                raise RuntimeError("The game audio capture device is unavailable.")
            self.modules.append(self.run("pactl", "load-module", "module-loopback",
                                         f"source={self.sink}.monitor", f"sink={self.playback}", "latency_msec=30",
                                         "source_dont_move=true", "sink_dont_move=true"))
            # Explicit game streams only. The loopback keeps them audible on the Deck.
            self.route_game()
            audio_monitor = f"{self.sink}.monitor"
        with LOG.open("wb") as log:
            self.video = subprocess.Popen(
                ["gst-launch-1.0", "-q", "pipewiresrc", "target-object=gamescope",
                 "do-timestamp=true", "!", "queue", "!", "videoconvert", "!", "videorate",
                 "!", "video/x-raw,format=I420,framerate=60/1", "!", "y4menc", "!",
                 "fdsink", "fd=1", "sync=false"],
                **self.options, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=log,
            )
            try:
                self.encoder = subprocess.Popen(
                    encoder_command(device, audio_monitor, mic, self.partial,
                                    "Game" if self.app_id is not None else "System Audio"),
                    **self.options, stdin=self.video.stdout, stdout=log, stderr=log,
                )
            finally:
                self.video.stdout.close()
        self.started_at = time.monotonic()

    def status(self):
        if self.encoder.poll() is not None or self.video.poll() is not None:
            return "Capture stopped unexpectedly. See capture.log for GPU/PipeWire details."
        if self.partial.is_file() and self.partial.stat().st_size:
            return "Recording with AMD VA-API"
        if time.monotonic() - self.started_at > 20:
            raise RuntimeError("Capture produced no video. See capture.log for details.")
        return "Starting captureâ€¦"

    def stop(self):
        graceful = False
        try:
            if self.encoder and self.encoder.poll() is None:
                try:
                    self.encoder.send_signal(signal.SIGINT)
                    graceful = self.encoder.wait(timeout=6) in (0, 255)
                except ProcessLookupError:
                    pass
                except subprocess.TimeoutExpired:
                    self.encoder.kill()
                    self.encoder.wait()
            if self.video and self.video.poll() is None:
                self.video.terminate()
                try:
                    self.video.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    self.video.kill()
                    self.video.wait()
        finally:
            if self.moved:
                try:
                    for stream in self.pulse("sink-inputs"):
                        previous = self.moved.get(stream["index"])
                        if previous and stream["sink"] == self.sink_index and previous[1] == stream.get(
                            "properties", {}
                        ).get("application.process.id"):
                            try:
                                self.run("pactl", "move-sink-input", str(stream["index"]), str(previous[0]))
                            except (OSError, RuntimeError, subprocess.SubprocessError):
                                decky.logger.warning("Could not restore a game audio stream.")
                except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
                    decky.logger.warning("Could not inspect game audio while stopping capture.")
            for module in reversed(self.modules):
                try:
                    self.run("pactl", "unload-module", module)
                except (OSError, RuntimeError, subprocess.SubprocessError):
                    decky.logger.warning("Could not unload audio module %s.", module)
        return graceful and self.partial.is_file() and self.partial.stat().st_size > 0

    def finalize(self, year):
        stem = recording_stem(self.started, self.name, self.app_id, year)
        for number in range(1, 100):
            suffix = "" if number == 1 else f" ({number})"
            output = self.folder / f"{stem}{suffix}.mp4"
            self.run("mv", "-n", "--", str(self.partial), str(output))
            if not self.partial.exists():
                return output.name
        raise RuntimeError("Could not choose an unused filename. The partial recording was kept.")


class Plugin:
    async def _main(self):
        try:
            self.settings = json.loads(SETTINGS.read_text(encoding="utf-8"))
        except FileNotFoundError:
            self.settings = {}
            try:
                previous = json.loads(LEGACY_SETTINGS.read_text(encoding="utf-8"))
                if isinstance(previous, dict):
                    self.save(previous)
            except FileNotFoundError:
                pass
            except (OSError, ValueError):
                decky.logger.exception("Could not migrate the previous recorder settings.")
        self.games = {}
        self.current = None
        self.capture = None
        self.mode = None
        self.capture_lock = asyncio.Lock()
        self.year_task = None
        self.release_years = {}
        self.attempted = None
        self.skip_next_automatic = False
        self.message = LEGACY_NOTICE if LEGACY_PLUGIN.is_file() else "Waiting for a game"
        self.last_file = None
        self.quitting = False
        self.task = asyncio.create_task(self.monitor())

    async def _unload(self):
        self.quitting = True
        await self.task
        async with self.capture_lock:
            await self._stop_capture()

    async def check_for_update(self):
        try:
            return await asyncio.to_thread(check_latest_release)
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as error:
            decky.logger.warning("Could not check for a plugin update: %s", error)
            return {"error": "Could not check for updates."}

    async def get_games(self):
        self.games = await asyncio.to_thread(installed_games)
        return self.games

    async def get_status(self):
        return {
            "enabled": self.settings.get("enabled", True),
            "excluded": self.settings.get("excluded", {}),
            "current": self.current,
            "message": self.message,
            "recording": self.capture is not None,
            "legacyInstalled": LEGACY_PLUGIN.is_file(),
            "folder": str(self.output_folder),
            "home": str(HOME),
            "lastFile": self.last_file,
        }

    @property
    def output_folder(self):
        return Path(self.settings.get("output_folder", str(OUTPUT)))

    async def list_recording_folders(self, path):
        try:
            if isinstance(path, dict):
                path = path.get("path")
            return await asyncio.to_thread(inspect_folder, folder_path(path))
        except (OSError, ValueError, RuntimeError) as error:
            decky.logger.warning("Could not list recording folders: %s", error)
            return {"success": False, "error": "Could not open this folder. Choose another folder."}

    async def set_output_folder(self, path):
        try:
            if isinstance(path, dict):
                path = path.get("path")
            folder = folder_path(path)
            await asyncio.to_thread(prepare_output_folder, folder)
            self.save({**self.settings, "output_folder": str(folder)})
            return await self.get_status()
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
            return {"error": "Could not create or save this folder. Choose a writable location."}

    def save(self, new_settings):
        SETTINGS.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=SETTINGS.parent,
                                         delete=False) as config:
            temporary = Path(config.name)
            try:
                json.dump(new_settings, config)
                config.close()
                temporary.replace(SETTINGS)
            finally:
                temporary.unlink(missing_ok=True)
        self.settings = new_settings

    async def set_enabled(self, enabled):
        if not isinstance(enabled, bool):
            raise ValueError("Invalid recording setting.")
        self.save({**self.settings, "enabled": enabled})
        return await self.get_status()

    async def set_excluded(self, app_id, excluded):
        if not isinstance(app_id, str) or not re.fullmatch(r"[0-9]{1,12}", app_id) or not isinstance(excluded, bool):
            raise ValueError("Invalid game exclusion.")
        games = dict(self.settings.get("excluded", {}))
        if excluded:
            games[app_id] = self.games.get(app_id, f"Steam App {app_id}")
        else:
            games.pop(app_id, None)
        self.save({**self.settings, "excluded": games})
        return await self.get_status()

    async def start_manual_recording(self):
        async with self.capture_lock:
            if self.quitting or self.capture:
                return await self.get_status()
            if LEGACY_PLUGIN.is_file():
                self.message = LEGACY_NOTICE
                return await self.get_status()
            try:
                await self._refresh_current_game()
                await self._start_capture(self.current, "manual")
            except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
                await self._capture_failed(error)
                return {**await self.get_status(), "actionError": str(error)}
            return await self.get_status()

    async def stop_recording(self):
        async with self.capture_lock:
            if self.capture:
                # Keep the current game from immediately starting another automatic recording.
                self.skip_next_automatic = True
                try:
                    saved = await self._stop_capture()
                    self.message = "Recording saved." if saved else "Recording could not be finalized."
                except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
                    await self._capture_failed(error)
                    return {**await self.get_status(), "actionError": str(error)}
                if not saved:
                    return {**await self.get_status(), "actionError": self.message}
            return await self.get_status()

    async def _start_capture(self, app_id, mode):
        name = "Manual Recording"
        if app_id is not None:
            self.games = await asyncio.to_thread(installed_games)
            name = self.games.get(app_id, f"Steam App {app_id}")
        self.capture = Capture(app_id, name, self.output_folder)
        self.mode = mode
        self.message = "Starting capture…"
        await asyncio.to_thread(self.capture.start)
        if app_id is not None and app_id not in self.release_years:
            self.year_task = asyncio.create_task(asyncio.to_thread(fetch_release_year, app_id))

    async def _stop_capture(self):
        if not self.capture:
            return False
        capture, self.capture = self.capture, None
        self.mode = None
        self.message = "Finishing recording…"
        year_task, self.year_task = self.year_task, None
        try:
            saved = await asyncio.to_thread(capture.stop)
        finally:
            if year_task:
                year = await year_task
                if year:
                    self.release_years[capture.app_id] = year
        if saved:
            self.last_file = await asyncio.to_thread(capture.finalize, self.release_years.get(capture.app_id))
        return saved

    async def _capture_failed(self, error):
        decky.logger.exception("Recording failed")
        try:
            await self._stop_capture()
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
            decky.logger.exception("Could not finalize recording")
        self.message = str(error)

    async def monitor(self):
        while not self.quitting:
            async with self.capture_lock:
                if self.quitting:
                    break
                try:
                    await self.tick()
                except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
                    await self._capture_failed(error)
            await asyncio.sleep(1)

    async def _refresh_current_game(self):
        games = await asyncio.to_thread(running_games)
        if self.current not in games:
            self.current = min(games, default=None)

    async def tick(self):
        if LEGACY_PLUGIN.is_file():
            await self._stop_capture()
            self.message = LEGACY_NOTICE
            return
        if self.mode != "manual":
            await self._refresh_current_game()
            excluded = self.settings.get("excluded", {})
            enabled = self.settings.get("enabled", True)
            allowed = self.current if enabled and self.current not in excluded else None
            if self.skip_next_automatic:
                self.attempted = allowed
                self.skip_next_automatic = False
            if self.capture and self.capture.app_id != allowed:
                await self._stop_capture()
                self.attempted = None
            if allowed is None:
                self.attempted = None
                self.message = ("Automatic recording is off" if not enabled else
                                "Game excluded from recording" if self.current else "Waiting for a game")
                return
            if not self.capture and self.attempted != allowed:
                self.attempted = allowed
                await self._start_capture(allowed, "automatic")
                return
        if self.capture:
            self.message = await asyncio.to_thread(self.capture.status)
            if self.capture.encoder.poll() is not None or self.capture.video.poll() is not None:
                error = self.message
                await self._stop_capture()
                self.message = error
            else:
                await asyncio.to_thread(self.capture.route_game)
