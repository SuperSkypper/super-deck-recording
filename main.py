import asyncio
import io
import json
import os
import pwd
import re
import select
import stat
import struct
import signal
import ssl
import subprocess
import tempfile
import threading
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime
from itertools import chain
from typing import BinaryIO, Iterable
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
PLUGIN_DIR = Path(__file__).resolve().parent
LEGACY_PLUGIN = PLUGIN_DIR.parent / LEGACY_NAME / "plugin.json"
LEGACY_NOTICE = "Uninstall Super Deck Recording in Decky before starting a recording."
LOG = Path(decky.DECKY_PLUGIN_LOG_DIR) / "capture.log"
LATEST_RELEASE_API = "https://api.github.com/repos/SuperSkypper/super-deck-recording/releases/latest"
RELEASE_DOWNLOAD = "https://github.com/SuperSkypper/super-deck-recording/releases/latest/download"
RELEASE_ASSET = "Super-Deck-Recorder.zip"
VERSION_PATTERN = re.compile(r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)")



def legacy_installed():
    return LEGACY_PLUGIN.parent != PLUGIN_DIR and LEGACY_PLUGIN.is_file()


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
    options = {
        "env": {
            "HOME": str(HOME), "USER": account.pw_name, "PATH": "/usr/bin:/bin",
            "XDG_RUNTIME_DIR": runtime, "DBUS_SESSION_BUS_ADDRESS": f"unix:path={runtime}/bus",
        },
        "cwd": str(HOME),
    }
    effective_uid = os.geteuid()
    if effective_uid == 0 and account.pw_uid != 0:
        options.update(user=account.pw_uid, group=account.pw_gid,
                       extra_groups=os.getgrouplist(account.pw_name, account.pw_gid))
    elif effective_uid != account.pw_uid:
        raise RuntimeError("Capture must run as the Steam Deck session user.")
    return options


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


def create_child_folder(parent, name):
    if not isinstance(name, str):
        raise ValueError("Enter a folder name.")
    name = name.strip()
    if not name or name in (".", "..") or any(ord(char) < 32 or char in "/\\" for char in name):
        raise ValueError("Enter a folder name without slashes.")
    path = parent / name
    result = subprocess.run(["mkdir", "--", str(path)], **deck_user(), capture_output=True, timeout=5)
    if result.returncode:
        if path.exists() or path.is_symlink():
            raise ValueError("A file or folder with that name already exists.")
        raise RuntimeError("Could not create the folder. Check that this location is writable.")
    return str(path)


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


REPLAY_DEFAULT_SECONDS = 5 * 60
REPLAY_MIN_SECONDS = 2
REPLAY_MAX_SECONDS = 10 * 60
REPLAY_BOX_BYTES = 32 * 1024 * 1024
FRAGMENT_FLAGS = "+empty_moov+frag_keyframe+default_base_moof"


def replay_memory_mib(seconds):
    # Scale the byte limit with retention while keeping a ceiling for the Deck's shared RAM.
    return max(256, seconds * 1024 // REPLAY_MAX_SECONDS)


def encoder_command(device, monitor, mic, output, audio_label="Game", replay=False):
    return [
        "ffmpeg", "-hide_banner", "-loglevel", "warning", "-nostdin", "-n",
        "-vaapi_device", device,
        # Y4M already declares the video format. Avoid waiting for extra frames while the Steam UI is idle.
        "-thread_queue_size", "64", "-fpsprobesize", "0", "-analyzeduration", "1",
        "-f", "yuv4mpegpipe", "-i", "pipe:0",
        "-thread_queue_size", "256", "-f", "pulse", "-i", monitor,
        "-thread_queue_size", "256", "-f", "pulse", "-i", mic,
        "-filter_complex", "[1:a][2:a]amix=inputs=2:duration=longest:normalize=1[mix]",
        "-map", "0:v:0", "-map", "[mix]", "-map", "1:a:0", "-map", "2:a:0",
        "-vf", "format=nv12,hwupload", "-c:v", "h264_vaapi", "-qp", "22", "-g", "120",
        "-c:a", "aac", "-b:a", "160k", "-shortest",
        "-metadata:s:a:0", f"handler_name={audio_label} + microphone",
        "-metadata:s:a:1", f"handler_name={audio_label}",
        "-metadata:s:a:2", "handler_name=Microphone",
        "-disposition:a:0", "default", "-disposition:a:1", "0", "-disposition:a:2", "0",
        "-movflags", FRAGMENT_FLAGS if replay else "+hybrid_fragmented" + FRAGMENT_FLAGS,
        *(["-flush_packets", "1"] if replay else []),
        "-f", "mp4", str(output),
    ]


def mp4_boxes(source, start, end):
    """Yield (type, offset, payload offset, end) for complete ISO BMFF boxes."""
    while start + 8 <= end:
        source.seek(start)
        size, kind = struct.unpack(">I4s", source.read(8))
        header_size = 8
        if size == 1:
            if start + 16 > end:
                break
            size = struct.unpack(">Q", source.read(8))[0]
            header_size = 16
        if size < header_size or start + size > end:
            break
        yield kind, start, start + header_size, start + size
        start += size


def mp4_video_track(source, start, end):
    for kind, _, payload, box_end in mp4_boxes(source, start, end):
        if kind != b"trak":
            continue
        track_id = timescale = handler = None
        for part, _, data, part_end in mp4_boxes(source, payload, box_end):
            if part == b"tkhd":
                source.seek(data)
                version = source.read(1)[0]
                source.seek(data + (20 if version else 12))
                track_id = struct.unpack(">I", source.read(4))[0]
            elif part == b"mdia":
                for child, _, leaf, _ in mp4_boxes(source, data, part_end):
                    if child == b"hdlr":
                        source.seek(leaf + 8)
                        handler = source.read(4)
                    elif child == b"mdhd":
                        source.seek(leaf)
                        version = source.read(1)[0]
                        source.seek(leaf + (20 if version else 12))
                        timescale = struct.unpack(">I", source.read(4))[0]
        if handler == b"vide" and track_id and timescale:
            return track_id, timescale
    raise RuntimeError("The recording does not have an initialized video track yet.")


def fragment_video_time(source, start, end, video_id):
    for kind, _, payload, box_end in mp4_boxes(source, start, end):
        if kind != b"traf":
            continue
        track_id = decode_time = None
        default_duration = 0
        runs = []
        for part, _, data, part_end in mp4_boxes(source, payload, box_end):
            source.seek(data)
            if part == b"tfhd":
                flags, track_id = struct.unpack(">II", source.read(8))
                if track_id != video_id:
                    break
                # Clip fragments must be independently relocatable in the stream.
                if flags & 1 or not flags & 0x020000:
                    raise RuntimeError("This recording's MP4 fragments cannot be copied independently.")
                source.seek((4 if flags & 2 else 0), os.SEEK_CUR)
                if flags & 8:
                    default_duration = struct.unpack(">I", source.read(4))[0]
            elif part == b"tfdt":
                version = source.read(4)[0]
                decode_time = int.from_bytes(source.read(8 if version else 4), "big")
            elif part == b"trun":
                runs.append((data, part_end))
        if track_id != video_id or decode_time is None:
            continue
        duration = 0
        for data, part_end in runs:
            source.seek(data)
            flags, count = struct.unpack(">II", source.read(8))
            start_samples = data + 8 + (4 if flags & 1 else 0) + (4 if flags & 4 else 0)
            if flags & 0x100:
                stride = 4 * (1 + sum(bool(flags & mask) for mask in (0x200, 0x400, 0x800)))
                if start_samples + count * stride > part_end:
                    raise RuntimeError("The recording has an incomplete video fragment.")
                source.seek(start_samples)
                samples = source.read(count * stride)
                duration += sum(struct.unpack_from(">I", samples, offset)[0]
                                for offset in range(0, len(samples), stride))
            else:
                duration += default_duration * count
        return decode_time, duration
    return None


def clip_ranges(source, size, seconds):
    init_end = video = pending = None
    fragments = []
    for kind, offset, payload, end in mp4_boxes(source, 0, size):
        if kind == b"moov" and video is None:
            video = mp4_video_track(source, payload, end)
            init_end = end
        elif kind == b"moof" and video is not None:
            time_range = fragment_video_time(source, payload, end, video[0])
            pending = (offset, *time_range) if time_range else None
        elif kind == b"mdat" and pending is not None:
            start, decode_time, duration = pending
            fragments.append((start, end, decode_time, duration))
            pending = None
    if not fragments:
        raise RuntimeError("The first video fragment is still being written. Try again in a few seconds.")
    last = fragments[-1]
    duration = last[3] or (last[2] - fragments[-2][2] if len(fragments) > 1 else 0)
    target = last[2] + duration - seconds * video[1]
    first = next((fragment for fragment in reversed(fragments) if fragment[2] <= target), fragments[0])
    return [(0, init_end), (first[0], last[1])]


@dataclass
class ClipSnapshot:
    chunks: Iterable[bytes]
    file: BinaryIO | None = None

    def close(self):
        if self.file is not None:
            self.file.close()


def disk_clip_chunks(source, header, media_range):
    yield header
    start, end = media_range
    source.seek(start)
    while start < end:
        chunk = source.read(min(256 * 1024, end - start))
        if not chunk:
            raise RuntimeError("The recording changed before the clip could be saved.")
        yield chunk
        start += len(chunk)


def pipe_clip(chunks, output, deadline):
    fd = output.fileno()
    os.set_blocking(fd, False)
    for chunk in chunks:
        remaining = memoryview(chunk)
        while remaining:
            timeout = deadline - time.monotonic()
            if timeout <= 0 or not select.select([], [fd], [], timeout)[1]:
                raise RuntimeError("Saving the clip took too long.")
            try:
                remaining = remaining[os.write(fd, remaining):]
            except BlockingIOError:
                continue


def stream_mp4_boxes(source):
    """Read complete boxes from FFmpeg's non-seekable replay output."""
    while header := source.read(8):
        if len(header) != 8:
            return
        size, kind = struct.unpack(">I4s", header)
        if size == 1:
            extended = source.read(8)
            if len(extended) != 8:
                return
            size = struct.unpack(">Q", extended)[0]
            header += extended
        if not len(header) <= size <= REPLAY_BOX_BYTES:
            raise RuntimeError("The replay buffer received an unsupported MP4 box.")
        body = source.read(size - len(header))
        if len(body) != size - len(header):
            return
        yield kind, header, body


class ReplayBuffer:
    def __init__(self, seconds=REPLAY_DEFAULT_SECONDS):
        self.lock = threading.Lock()
        self.fragments = deque()
        self.header = ()
        self.video = None
        self.bytes = 0
        self.error = ""
        self.configure(seconds)

    def configure(self, seconds):
        with self.lock:
            self.seconds = seconds
            self.byte_limit = replay_memory_mib(seconds) * 1024 * 1024
            self._trim()

    def _trim(self):
        if not self.fragments:
            return
        latest = self.fragments[-1]
        cutoff = latest[0] + latest[1] - self.seconds * self.video[1]
        while self.fragments and (
            self.bytes > self.byte_limit or (len(self.fragments) > 1 and self.fragments[0][0] < cutoff)
        ):
            self.bytes -= self.fragments.popleft()[3]

    def _append(self, timestamp, duration, chunks):
        size = sum(map(len, chunks))
        with self.lock:
            self.fragments.append((timestamp, duration, chunks, size))
            self.bytes += size
            self._trim()

    def consume(self, source):
        try:
            with source:
                init = []
                pending = None
                for kind, header, body in stream_mp4_boxes(source):
                    if kind == b"ftyp":
                        init = [header, body]
                    elif kind == b"moov" and self.video is None:
                        video = mp4_video_track(io.BytesIO(body), 0, len(body))
                        with self.lock:
                            self.header = (*init, header, body)
                            self.video = video
                    elif kind == b"moof" and self.video is not None:
                        timing = fragment_video_time(io.BytesIO(body), 0, len(body), self.video[0])
                        pending = (*timing, (header, body)) if timing else None
                    elif kind == b"mdat" and pending is not None:
                        timestamp, duration, fragment = pending
                        self._append(timestamp, duration, (*fragment, header, body))
                        pending = None
        except (OSError, ValueError, RuntimeError, IndexError, struct.error) as error:
            decky.logger.warning("Could not read replay fragments: %s", error)
            with self.lock:
                self.error = str(error)

    def status(self):
        with self.lock:
            if self.error:
                raise RuntimeError(self.error)
            return bool(self.fragments)

    def snapshot(self, seconds):
        with self.lock:
            if not self.fragments:
                raise RuntimeError("The first video fragment is still being buffered. Try again in a few seconds.")
            last = self.fragments[-1]
            duration = last[1] or (last[0] - self.fragments[-2][0] if len(self.fragments) > 1 else 0)
            target = last[0] + duration - seconds * self.video[1]
            first = next((item[0] for item in reversed(self.fragments) if item[0] <= target), self.fragments[0][0])
            selected = tuple(item[2] for item in self.fragments if item[0] >= first)
            return ClipSnapshot(chain(self.header, chain.from_iterable(selected)))


class Capture:
    def __init__(self, app_id, name, folder, replay_seconds=None):
        self.replay = ReplayBuffer(replay_seconds) if replay_seconds is not None else None
        self.replay_reader = None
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

    def microphone_source(self):
        default = self.run("pactl", "get-default-source")
        if not default or default.endswith(".monitor"):
            raise RuntimeError("No microphone input is selected in Steam audio settings.")
        return default

    def monitor_source(self, sink_name):
        sink = next((item for item in self.pulse("sinks") if item.get("name") == sink_name), {})
        monitor = sink.get("monitor_source_name") or sink.get("monitor_source")
        if isinstance(monitor, str) and monitor and not monitor.isdecimal():
            return monitor
        # pactl can identify the monitor by index. FFmpeg's PulseAudio input needs its name.
        sink_index = sink.get("index")
        for source in self.pulse("sources"):
            source_index = source.get("index")
            if (monitor is not None and source_index is not None and str(source_index) == str(monitor)) or (
                source.get("monitor_source") == sink_name or
                (sink_index is not None and str(source.get("monitor_of_sink")) == str(sink_index))
            ):
                return source["name"]
        raise RuntimeError("The Steam Deck audio output has no capture monitor.")

    def start(self):
        if self.replay is None:
            muxer = self.run("ffmpeg", "-hide_banner", "-h", "muxer=mp4")
            if "hybrid_fragmented" not in muxer:
                raise RuntimeError("The installed FFmpeg does not support hybrid fragmented MP4.")
        graph = json.loads(self.run("pw-dump"))
        if not any(node.get("info", {}).get("props", {}).get("node.name") == "gamescope"
                   for node in graph if node.get("type") == "PipeWire:Interface:Node"):
            raise RuntimeError("Gamescope capture is unavailable. Switch to Gaming Mode.")
        try:
            pipewire_properties = self.run("gst-inspect-1.0", "pipewiresrc")
            self.run("gst-inspect-1.0", "y4menc")
        except (OSError, RuntimeError) as error:
            raise RuntimeError(f"GStreamer capture is unavailable: {error}") from error
        # A static Steam menu doesn't produce frames at the same rate as a game.
        keepalive = ["keepalive-time=200"] if self.app_id is None and "keepalive-time" in pipewire_properties else []
        device = next((str(node) for node in sorted(Path("/dev/dri").glob("renderD*"))
                       if (Path("/sys/class/drm") / node.name / "device/vendor").read_text().strip() == "0x1002"), None)
        if not device:
            raise RuntimeError("The AMD GPU render device is unavailable.")

        mic = self.microphone_source()
        self.playback = self.run("pactl", "get-default-sink")
        if self.replay is None:
            if self.folder == OUTPUT:
                self.run("mkdir", "-p", "--", str(self.folder))
            check_output_folder(self.folder)
        if self.app_id is None:
            # Capture Steam UI and system playback without redirecting any apps.
            audio_monitor = self.monitor_source(self.playback)
        else:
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
                 "do-timestamp=true", *keepalive, "!", "queue", "!", "videoconvert", "!", "videorate",
                 "!", "video/x-raw,format=I420,framerate=60/1", "!", "y4menc", "!",
                 "fdsink", "fd=1", "sync=false"],
                **self.options, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=log,
            )
            try:
                self.encoder = subprocess.Popen(
                    encoder_command(device, audio_monitor, mic, "pipe:1" if self.replay else self.partial,
                                    "Game" if self.app_id is not None else "System Audio",
                                    replay=self.replay is not None),
                    **self.options, stdin=self.video.stdout, stdout=subprocess.PIPE if self.replay else log, stderr=log,
                )
                if self.replay is not None:
                    self.replay_reader = threading.Thread(
                        target=self.replay.consume, args=(self.encoder.stdout,), name="replay-buffer", daemon=True,
                    )
                    self.replay_reader.start()
            finally:
                self.video.stdout.close()
        self.started_at = time.monotonic()

    def status(self):
        ready = self.replay.status() if self.replay is not None else False
        if self.encoder.poll() is not None or self.video.poll() is not None:
            failed = "Gamescope capture" if self.video.poll() is not None else "FFmpeg encoder"
            raise RuntimeError(f"{failed} stopped unexpectedly. See capture.log for details.")
        if self.replay is not None:
            if self.replay_reader and not self.replay_reader.is_alive():
                raise RuntimeError("The replay buffer stopped receiving video.")
            if ready:
                return "Replay buffer is active."
        elif self.partial.is_file() and self.partial.stat().st_size:
            return "Recording with AMD VA-API"
        if time.monotonic() - self.started_at > 20:
            if self.app_id is None:
                raise RuntimeError("Gamescope sent no frames from the Steam interface. See capture.log for details.")
            raise RuntimeError("Capture produced no video. See capture.log for details.")
        return "Starting captureâ€¦"

    def stop(self):
        encoder_status = self.encoder.poll() if self.encoder else None
        graceful = encoder_status == 0
        try:
            if self.encoder and encoder_status is None:
                try:
                    self.encoder.send_signal(signal.SIGINT)
                    graceful = self.encoder.wait(timeout=6) in (0, 255)
                except ProcessLookupError:
                    graceful = self.encoder.poll() == 0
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
        if self.replay_reader and self.replay_reader.ident is not None:
            self.replay_reader.join(timeout=3)
        return self.replay is None and graceful and self.partial.is_file() and self.partial.stat().st_size > 0

    def publish_file(self, partial, stem):
        for number in range(1, 100):
            suffix = "" if number == 1 else f" ({number})"
            output = self.folder / f"{stem}{suffix}.mp4"
            self.run("mv", "-n", "--", str(partial), str(output))
            if not partial.exists():
                return output.name
        raise RuntimeError("Could not choose an unused filename. The partial file was kept.")

    def finalize(self, year):
        stem = recording_stem(self.started, self.name, self.app_id, year)
        return self.publish_file(self.partial, stem)

    def snapshot_clip(self, seconds):
        if self.replay is not None:
            return self.replay.snapshot(seconds)
        try:
            fd = os.open(self.partial, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except FileNotFoundError as error:
            raise RuntimeError("The recording is still starting. Try again in a few seconds.") from error
        recording = os.fdopen(fd, "rb")
        try:
            source_stat = os.fstat(recording.fileno())
            if not stat.S_ISREG(source_stat.st_mode) or source_stat.st_uid != self.options.get("user", os.geteuid()):
                raise RuntimeError("Could not open the current recording.")
            (_, header_end), media_range = clip_ranges(recording, source_stat.st_size, seconds)
            # Hybrid MP4 rewrites its leading boxes on finalization. Keep the old header and
            # an open handle to the complete fragments so even Stop Record need not wait.
            recording.seek(0)
            header = recording.read(header_end)
            return ClipSnapshot(disk_clip_chunks(recording, header, media_range), recording)
        except BaseException:
            recording.close()
            raise

    def save_clip(self, snapshot, year):
        process = temporary = None
        try:
            if self.folder == OUTPUT:
                self.run("mkdir", "-p", "--", str(self.folder))
            check_output_folder(self.folder)
            with tempfile.TemporaryFile() as log:
                stem = recording_stem(datetime.now(), self.name, self.app_id, year) + " - Clip"
                temporary = self.folder / f"{stem}.{uuid4().hex[:10]}.partial.mp4"
                process = subprocess.Popen(
                    ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-n",
                     "-f", "mp4", "-i", "pipe:0", "-map", "0:v:0",
                     "-map", "0:a:0", "-map", "0:a:1", "-map", "0:a:2",
                     "-c", "copy", "-f", "mp4", str(temporary)],
                    **self.options, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=log,
                )
                deadline = time.monotonic() + 120
                try:
                    with process.stdin:
                        pipe_clip(snapshot.chunks, process.stdin, deadline)
                    if process.wait(timeout=max(1, deadline - time.monotonic())):
                        raise RuntimeError("FFmpeg could not save the clip.")
                except (BrokenPipeError, OSError, RuntimeError, subprocess.TimeoutExpired):
                    log.seek(0)
                    detail = log.read(4096).decode(errors="replace").strip()
                    if detail:
                        decky.logger.warning("Clip remux failed: %s", detail)
                    raise
            return self.publish_file(temporary, stem)
        finally:
            snapshot.close()
            if process is not None and process.poll() is None:
                process.kill()
                process.wait()
            if temporary is not None:
                temporary.unlink(missing_ok=True)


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
        self.running_game_ids = set()
        self.current = None
        self.capture = None
        self.switching = False
        self.pending_recordings = set()
        self.mode = None
        self.capture_lock = asyncio.Lock()
        self.year_task = None
        self.release_years = {}
        self.attempted = None
        self.skip_next_automatic = False
        self.message = LEGACY_NOTICE if legacy_installed() else ""
        self.capture_error = ""
        self.replay_error = ""
        self.last_file = None
        self.last_clip = None
        self.clipping = False
        self.quitting = False
        self.task = asyncio.create_task(self.monitor())

    async def _unload(self):
        self.quitting = True
        await self.task
        async with self.capture_lock:
            await self._stop_capture()
        await asyncio.gather(*self.pending_recordings)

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
            "captureError": self.capture_error,
            "replayError": self.replay_error,
            "recording": self.capture is not None or self.switching,
            "switching": self.switching,
            "replayBuffer": self.mode == "replay",
            "replayDuration": self.replay_duration,
            "replayMemoryMiB": replay_memory_mib(self.replay_duration),
            "legacyInstalled": legacy_installed(),
            "folder": str(self.output_folder),
            "home": str(HOME),
            "lastFile": self.last_file,
            "lastClip": self.last_clip,
            "clipping": self.clipping,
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

    async def create_recording_folder(self, request):
        try:
            if not isinstance(request, dict):
                raise ValueError("Choose a parent folder and enter a folder name.")
            parent = folder_path(request.get("parent"))
            path = await asyncio.to_thread(create_child_folder, parent, request.get("name"))
            return {"path": path}
        except (ValueError, RuntimeError) as error:
            return {"error": str(error)}
        except (OSError, subprocess.SubprocessError):
            return {"error": "Could not create the folder. Check that this location is writable."}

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

    @property
    def replay_duration(self):
        seconds = self.settings.get("replay_duration")
        if type(seconds) is int and REPLAY_MIN_SECONDS <= seconds <= REPLAY_MAX_SECONDS:
            return seconds
        return REPLAY_DEFAULT_SECONDS

    async def set_replay_duration(self, seconds):
        if type(seconds) is not int or not REPLAY_MIN_SECONDS <= seconds <= REPLAY_MAX_SECONDS:
            return {**await self.get_status(), "actionError": "Enter a duration from 2 to 600 seconds."}
        async with self.capture_lock:
            self.save({**self.settings, "replay_duration": seconds})
            if self.capture and self.capture.replay is not None:
                self.capture.replay.configure(seconds)
            return await self.get_status()

    async def start_manual_recording(self):
        return await self._start_requested_capture("manual")

    async def start_replay_buffer(self):
        return await self._start_requested_capture("replay")

    async def set_replay_enabled(self, enabled):
        if not isinstance(enabled, bool):
            raise ValueError("Invalid replay buffer setting.")
        if enabled:
            return await self.start_replay_buffer()
        return await self._stop_requested_capture(replay_only=True)

    async def _start_requested_capture(self, mode):
        async with self.capture_lock:
            if self.quitting or self.capture:
                return await self.get_status()
            if legacy_installed():
                self.message = LEGACY_NOTICE
                return await self.get_status()
            try:
                try:
                    await self._refresh_current_game()
                except (OSError, subprocess.SubprocessError) as error:
                    decky.logger.warning("Could not identify a running Steam game: %s", error)
                    self.current = None
                await self._start_capture(self.current, mode)
            except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
                await self._capture_failed(error, mode)
                return {**await self.get_status(), "actionError": str(error)}
            return await self.get_status()

    async def save_recording_clip(self, seconds):
        if type(seconds) is not int or not 1 <= seconds <= 9007199254740991:
            return {**await self.get_status(), "actionError": "Enter a positive duration in seconds."}
        if self.quitting:
            return {**await self.get_status(), "actionError": "The recorder is shutting down."}
        if self.clipping:
            return {**await self.get_status(), "actionError": "A clip is already being saved."}
        self.clipping = True
        try:
            async with self.capture_lock:
                capture = self.capture
                if not capture:
                    raise RuntimeError("Start recording before saving a clip.")
                year = self.release_years.get(capture.app_id)
                snapshot = await asyncio.to_thread(capture.snapshot_clip, seconds)
            self.last_clip = await asyncio.to_thread(capture.save_clip, snapshot, year)
        except (OSError, ValueError, RuntimeError, struct.error, subprocess.SubprocessError) as error:
            decky.logger.warning("Could not save recording clip: %s", error)
            message = str(error) if isinstance(error, RuntimeError) else "Could not save the clip."
            return {**await self.get_status(), "actionError": message, "clipping": False}
        finally:
            self.clipping = False
        return await self.get_status()

    async def stop_recording(self):
        return await self._stop_requested_capture()

    async def _stop_requested_capture(self, replay_only=False):
        async with self.capture_lock:
            if self.capture and (not replay_only or self.mode == "replay"):
                replay = self.mode == "replay"
                # Keep the current game from immediately starting another automatic recording.
                self.skip_next_automatic = True
                try:
                    saved = await self._stop_capture()
                    if replay:
                        self.message = "Replay buffer stopped."
                    else:
                        self.message = "Recording saved." if saved else "Recording could not be finalized."
                except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
                    await self._capture_failed(error, "replay" if replay else "manual")
                    return {**await self.get_status(), "actionError": str(error)}
                if not saved and not replay:
                    return {**await self.get_status(), "actionError": self.message}
            return await self.get_status()

    async def _start_capture(self, app_id, mode):
        if mode == "replay":
            self.replay_error = ""
        else:
            self.capture_error = ""
        name = "Replay" if mode == "replay" else "Manual Recording"
        if app_id is not None:
            self.games = await asyncio.to_thread(installed_games)
            name = self.games.get(app_id, f"Steam App {app_id}")
        replay_seconds = self.replay_duration if mode == "replay" else None
        self.capture = Capture(app_id, name, self.output_folder, replay_seconds=replay_seconds)
        self.mode = mode
        self.message = "Starting capture…"
        await asyncio.to_thread(self.capture.start)
        if app_id is not None and app_id not in self.release_years:
            self.year_task = asyncio.create_task(asyncio.to_thread(fetch_release_year, app_id))

    async def _stop_capture(self, defer_finalize=False):
        if not self.capture:
            return False
        capture, self.capture = self.capture, None
        self.mode = None
        self.message = "Finishing recording…"
        year_task, self.year_task = self.year_task, None
        try:
            saved = await asyncio.to_thread(capture.stop)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
            if year_task and not year_task.done():
                year_task.cancel()
            raise
        if defer_finalize:
            # The encoder has stopped. Start the next file without waiting on Steam metadata.
            task = asyncio.create_task(self._finish_switched_recording(capture, year_task, saved))
            self.pending_recordings.add(task)
            task.add_done_callback(self.pending_recordings.discard)
        else:
            await self._finish_recording(capture, year_task, saved)
        return saved

    async def _finish_recording(self, capture, year_task, saved):
        if year_task:
            year = await year_task
            if year:
                self.release_years[capture.app_id] = year
        if saved:
            self.last_file = await asyncio.to_thread(capture.finalize, self.release_years.get(capture.app_id))

    async def _finish_switched_recording(self, capture, year_task, saved):
        try:
            await self._finish_recording(capture, year_task, saved)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
            decky.logger.exception("Could not finalize the previous recording")
            self.capture_error = str(error)

    async def _switch_automatic_capture(self, app_id):
        self.switching = True
        try:
            await self._stop_capture(defer_finalize=True)
            if not self.quitting:
                await self._start_capture(app_id, "automatic")
        finally:
            self.switching = False

    async def _capture_failed(self, error, mode=None):
        mode = mode or self.mode
        decky.logger.exception("Capture failed")
        try:
            await self._stop_capture()
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
            decky.logger.exception("Could not finalize recording")
        self.message = ""
        if mode == "replay":
            self.replay_error = str(error)
        else:
            self.capture_error = str(error)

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
        launched = games - self.running_game_ids
        if launched:
            # Prefer the new game even if Steam is still closing the previous one.
            self.current = min(launched, key=int)
        elif self.current not in games:
            self.current = min(games, key=int, default=None)
        self.running_game_ids = games

    async def tick(self):
        if legacy_installed():
            await self._stop_capture()
            self.message = LEGACY_NOTICE
            return
        if self.mode not in ("manual", "replay"):
            await self._refresh_current_game()
            excluded = self.settings.get("excluded", {})
            enabled = self.settings.get("enabled", True)
            allowed = self.current if enabled and self.current not in excluded else None
            if self.skip_next_automatic:
                self.attempted = allowed
                self.skip_next_automatic = False
            if self.capture and self.capture.app_id != allowed:
                self.attempted = allowed
                if allowed is not None:
                    await self._switch_automatic_capture(allowed)
                    return
                await self._stop_capture(defer_finalize=True)
            if allowed is None:
                self.attempted = None
                self.message = ""
                return
            if not self.capture and self.attempted != allowed:
                self.attempted = allowed
                await self._start_capture(allowed, "automatic")
                return
        if self.capture:
            self.message = await asyncio.to_thread(self.capture.status)
            await asyncio.to_thread(self.capture.route_game)
