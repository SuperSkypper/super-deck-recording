import asyncio
import io
import json
import os
import pwd
import queue
import re
import select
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
from typing import Iterable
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
            "missing": True,
            "error": "Folder not found. Choose Create and Select to create it.",
        }
    except (OSError, RuntimeError):
        return {"success": False, "parent": parent, "error": "Could not open this folder."}
    return {"success": True, "dirs": dirs, "parent": parent, "current": str(directory)}


def check_output_folder(path):
    result = subprocess.run(["test", "-d", str(path), "-a", "-w", str(path), "-a", "-x", str(path)],
                            **deck_user(), timeout=5)
    if result.returncode:
        raise RuntimeError("Choose a folder the Steam Deck user can write to.")


def prepare_output_folder(path, create=False):
    if create:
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
REPLAY_MIN_MEMORY_MIB = 256
REPLAY_MAX_MEMORY_MIB = 1024
CAPTURE_BOX_BYTES = 64 * 1024 * 1024
FRAGMENT_FLAGS = "+empty_moov+frag_keyframe+default_base_moof"


ADVANCED_DEFAULTS = {
    "cqp": 22,
    "resolution": 0,
    "fps": 60,
    "keyframeSeconds": 2,
    "audioBitrate": 160,
    "audioSampleRate": 48000,
}
ADVANCED_CHOICES = {
    "cqp": range(14, 41),
    "resolution": (0, 720, 800, 1080),
    "fps": (30, 45, 60),
    "keyframeSeconds": (1, 2, 3, 4),
    "audioBitrate": (96, 128, 160, 192, 256),
    "audioSampleRate": (44100, 48000),
}


def valid_advanced_option(key, value):
    return isinstance(key, str) and type(value) is int and value in ADVANCED_CHOICES.get(key, ())


def advanced_settings(settings):
    saved = settings.get("advanced")
    if not isinstance(saved, dict):
        return dict(ADVANCED_DEFAULTS)
    return {key: saved[key] if valid_advanced_option(key, saved.get(key)) else default
            for key, default in ADVANCED_DEFAULTS.items()}


def replay_memory_mib(seconds):
    # Scale the byte limit with retention while keeping a ceiling for the Deck's shared RAM.
    return max(REPLAY_MIN_MEMORY_MIB, seconds * REPLAY_MAX_MEMORY_MIB // REPLAY_MAX_SECONDS)


def encoder_command(device, monitor, mic, audio_label, advanced):
    output_filter = "format=nv12,hwupload"
    if advanced["resolution"]:
        output_filter += f",scale_vaapi=w=-2:h={advanced['resolution']}"
    gop = advanced["fps"] * advanced["keyframeSeconds"]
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
        "-vf", output_filter, "-c:v", "h264_vaapi", "-rc_mode", "CQP",
        "-qp", str(advanced["cqp"]), "-g", str(gop),
        "-c:a", "aac", "-b:a", f"{advanced['audioBitrate']}k",
        "-ar", str(advanced["audioSampleRate"]), "-shortest",
        "-metadata:s:a:0", f"handler_name={audio_label} + microphone",
        "-metadata:s:a:1", f"handler_name={audio_label}",
        "-metadata:s:a:2", "handler_name=Microphone",
        "-disposition:a:0", "default", "-disposition:a:1", "0", "-disposition:a:2", "0",
        "-movflags", FRAGMENT_FLAGS, "-flush_packets", "1", "-f", "mp4", "pipe:1",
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


@dataclass
class ClipSnapshot:
    chunks: Iterable[bytes]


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
    """Read complete boxes from FFmpeg's shared capture output."""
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
        if not len(header) <= size <= CAPTURE_BOX_BYTES:
            raise RuntimeError("The encoder produced an unsupported MP4 box.")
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
        self.configure(seconds)

    def configure(self, seconds):
        with self.lock:
            self.seconds = seconds
            self.byte_limit = replay_memory_mib(seconds) * 1024 * 1024
            self._trim()

    def _end_time(self):
        latest = self.fragments[-1]
        duration = latest[1] or (latest[0] - self.fragments[-2][0] if len(self.fragments) > 1 else 0)
        return latest[0] + duration

    def _trim(self):
        if not self.fragments:
            return
        cutoff = self._end_time() - self.seconds * self.video[1]
        # Keep the fragment covering the cutoff unless the RAM limit requires eviction.
        while self.fragments and (
            self.bytes > self.byte_limit or (len(self.fragments) > 1 and self.fragments[1][0] <= cutoff)
        ):
            self.bytes -= self.fragments.popleft()[3]

    def add_fragment(self, header, video, timestamp, duration, chunks):
        size = sum(map(len, chunks))
        with self.lock:
            self.header, self.video = header, video
            self.fragments.append((timestamp, duration, chunks, size))
            self.bytes += size
            self._trim()

    def ready(self):
        with self.lock:
            return bool(self.fragments)

    def snapshot(self, seconds, elapsed):
        with self.lock:
            if not self.fragments:
                raise RuntimeError("The first video fragment is still being buffered. Try again in a few seconds.")
            target = self._end_time() + int((elapsed - seconds) * self.video[1])
            first = next((item[0] for item in reversed(self.fragments) if item[0] <= target), self.fragments[0][0])
            selected = tuple(item[2] for item in self.fragments if item[0] >= first)
            return ClipSnapshot(chain(self.header, chain.from_iterable(selected))), self.fragments[-1][0]

    def next_fragment(self, timestamp):
        with self.lock:
            return next((item[2] for item in self.fragments if item[0] > timestamp), None)


def start_muxer(options, log, output, hybrid=False, audio_label=None):
    flags = ["-movflags", "+hybrid_fragmented" + FRAGMENT_FLAGS] if hybrid else []
    if audio_label:
        flags += ["-metadata:s:a:0", f"handler_name={audio_label} + microphone",
                  "-metadata:s:a:1", f"handler_name={audio_label}"]
    return subprocess.Popen(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-n",
         "-f", "mp4", "-i", "pipe:0", "-map", "0:v:0", "-map", "0:a:0", "-map", "0:a:1",
         "-map", "0:a:2", "-c", "copy", *flags, "-f", "mp4", str(output)],
        **options, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=log,
    )


class IncompleteRecording(RuntimeError):
    pass


class DiskRecording:
    def __init__(self, capture, app_id, name, folder, skip_pending=False):
        self.capture = capture
        self.app_id, self.name = app_id, name
        self.started = datetime.now()
        stem = recording_stem(self.started, name, app_id)
        self.partial = folder / f"{stem}.{uuid4().hex[:10]}.partial.mp4"
        self.fragments = queue.Queue(maxsize=6)
        self.closing = threading.Event()
        self.queued_header = False
        self.skip_pending = skip_pending
        self.written = False
        self.error = ""
        with LOG.open("ab") as log:
            self.process = start_muxer(capture.options, log, self.partial, hybrid=True,
                                       audio_label="Game" if app_id is not None else "System Audio")
        self.writer = threading.Thread(target=self._write, name="recording-muxer", daemon=True)
        try:
            self.writer.start()
        except BaseException:
            self.process.kill()
            self.process.wait()
            self.process.stdin.close()
            raise

    def offer(self, header, fragment):
        if self.closing.is_set():
            return
        if self.skip_pending:
            # The first completed fragment may have begun before Record was pressed.
            self.skip_pending = False
            return
        try:
            self.fragments.put_nowait(fragment if self.queued_header else (*header, *fragment))
            self.queued_header = True
        except queue.Full:
            self.error = "The recording drive could not keep up. Replay Clip can continue."
            self.closing.set()

    def _write(self):
        try:
            with self.process.stdin as output:
                while not self.closing.is_set() or not self.fragments.empty():
                    try:
                        chunks = self.fragments.get(timeout=0.2)
                    except queue.Empty:
                        continue
                    pipe_clip(chunks, output, time.monotonic() + 6)
                    self.written = True
            if self.process.wait(timeout=12) and self.written:
                raise RuntimeError("FFmpeg could not finalize the recording. See capture.log.")
        except (OSError, RuntimeError, subprocess.SubprocessError) as error:
            decky.logger.warning("Disk recording muxer failed: %s", error)
            self.error = self.error or "Could not write the recording. See capture.log."
        finally:
            self.closing.set()
            if self.process.poll() is None:
                self.process.kill()
                self.process.wait()

    def finish(self, year):
        self.closing.set()
        self.writer.join(timeout=22)
        if self.writer.is_alive():
            self.process.kill()
            self.writer.join(timeout=3)
            raise RuntimeError("The recording muxer timed out. The partial file was kept.")
        if not self.written or self.process.returncode:
            if self.error:
                raise RuntimeError(self.error)
            if self.partial.is_file() and not self.written:
                self.partial.unlink()
            return None
        stem = recording_stem(self.started, self.name, self.app_id, year)
        if self.error:
            filename = self.capture.publish_file(self.partial, stem + " - Incomplete")
            raise IncompleteRecording(f"{self.error} Incomplete recording saved as {filename}")
        return self.capture.publish_file(self.partial, stem)


class Capture:
    def __init__(self, app_id, name, advanced):
        self.advanced = advanced
        self.replay = None
        self.disk = None
        self.lock = threading.Condition()
        self.reader = None
        self.fragment_count = 0
        self.last_fragment_at = 0
        self.error = ""
        self.app_id = app_id
        self.name = name
        self.options = deck_user()
        self.modules = []
        self.audio_loopback = None
        self.moved = {}
        self.video = None
        self.encoder = None
        self.started_at = None
        self.sink = f"super_deck_recording_{uuid4().hex[:10]}"

    def start_disk(self, app_id, name, folder, skip_pending=False):
        muxer = self.run("ffmpeg", "-hide_banner", "-h", "muxer=mp4")
        if "hybrid_fragmented" not in muxer:
            raise RuntimeError("The installed FFmpeg does not support hybrid fragmented MP4.")
        if folder == OUTPUT:
            self.run("mkdir", "-p", "--", str(folder))
        check_output_folder(folder)
        disk = DiskRecording(self, app_id, name, folder, skip_pending)
        with self.lock:
            self.disk = disk

    def detach_disk(self, wait_for_fragment=False):
        with self.lock:
            if wait_for_fragment and self.disk is not None and not self.disk.closing.is_set():
                # Save the last GOP without stopping the encoder used by the replay buffer.
                previous = self.fragment_count
                self.lock.wait_for(lambda: self.fragment_count != previous, timeout=2.5)
            disk, self.disk = self.disk, None
            if disk is not None:
                disk.closing.set()
            return disk

    def set_replay(self, seconds):
        with self.lock:
            self.replay = ReplayBuffer(seconds) if seconds is not None else None

    def consume(self, source):
        try:
            with source:
                init = header = ()
                video = pending = None
                for kind, box_header, body in stream_mp4_boxes(source):
                    if kind == b"ftyp":
                        init = (box_header, body)
                    elif kind == b"moov" and video is None:
                        video = mp4_video_track(io.BytesIO(body), 0, len(body))
                        header = (*init, box_header, body)
                    elif kind == b"moof" and video is not None:
                        timing = fragment_video_time(io.BytesIO(body), 0, len(body), video[0])
                        pending = (*timing, (box_header, body)) if timing else None
                    elif kind == b"mdat" and pending is not None:
                        timestamp, duration, fragment = pending
                        chunks = (*fragment, box_header, body)
                        pending = None
                        with self.lock:
                            self.fragment_count += 1
                            self.last_fragment_at = time.monotonic()
                            if self.replay is not None:
                                self.replay.add_fragment(header, video, timestamp, duration, chunks)
                            if self.disk is not None:
                                self.disk.offer(header, chunks)
                            self.lock.notify_all()
        except (OSError, ValueError, RuntimeError, IndexError, struct.error) as error:
            decky.logger.warning("Could not read capture fragments: %s", error)
            self.error = str(error)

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

    def restore_game_audio(self):
        if not self.moved:
            return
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
        finally:
            self.moved.clear()

    def set_context(self, app_id, name):
        if self.audio_loopback is not None and app_id == self.app_id:
            self.name = name
            return
        previous = self.app_id
        self.restore_game_audio()
        self.app_id, self.name = app_id, name
        if self.audio_loopback is None or (previous is None) != (app_id is None):
            if self.audio_loopback is not None:
                self.run("pactl", "unload-module", self.audio_loopback)
                self.modules.remove(self.audio_loopback)
                self.audio_loopback = None
            if app_id is None:
                # Duplicate system output for capture without moving Steam UI streams.
                source, sink = self.monitor_source(self.playback), self.sink
            else:
                source, sink = f"{self.sink}.monitor", self.playback
            self.audio_loopback = self.run(
                "pactl", "load-module", "module-loopback", f"source={source}", f"sink={sink}",
                "latency_msec=30", "source_dont_move=true", "sink_dont_move=true",
            )
            self.modules.append(self.audio_loopback)
        self.route_game()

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
        keepalive = ["keepalive-time=200"] if "keepalive-time" in pipewire_properties else []
        device = next((str(node) for node in sorted(Path("/dev/dri").glob("renderD*"))
                       if (Path("/sys/class/drm") / node.name / "device/vendor").read_text().strip() == "0x1002"), None)
        if not device:
            raise RuntimeError("The AMD GPU render device is unavailable.")

        mic = self.microphone_source()
        self.playback = self.run("pactl", "get-default-sink")
        self.modules.append(self.run("pactl", "load-module", "module-null-sink",
                                     f"sink_name={self.sink}", "rate=48000", "channels=2"))
        self.sink_index = next((sink["index"] for sink in self.pulse("sinks") if sink["name"] == self.sink), None)
        if self.sink_index is None:
            raise RuntimeError("The audio capture device is unavailable.")
        self.set_context(self.app_id, self.name)
        with LOG.open("wb") as log:
            self.video = subprocess.Popen(
                ["gst-launch-1.0", "-q", "pipewiresrc", "target-object=gamescope",
                 "do-timestamp=true", *keepalive, "!", "queue", "!", "videoconvert", "!", "videorate",
                 "!", f"video/x-raw,format=I420,framerate={self.advanced['fps']}/1", "!", "y4menc", "!",
                 "fdsink", "fd=1", "sync=false"],
                **self.options, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=log,
            )
            try:
                self.encoder = subprocess.Popen(
                    encoder_command(device, f"{self.sink}.monitor", mic,
                                    "Game" if self.app_id is not None else "System Audio", self.advanced),
                    **self.options, stdin=self.video.stdout, stdout=subprocess.PIPE, stderr=log,
                )
                self.reader = threading.Thread(
                    target=self.consume, args=(self.encoder.stdout,), name="capture-fragments", daemon=True,
                )
                self.reader.start()
            finally:
                self.video.stdout.close()
        self.started_at = time.monotonic()

    def status(self):
        if self.error:
            raise RuntimeError(self.error)
        if self.encoder.poll() is not None or self.video.poll() is not None:
            failed = "Gamescope capture" if self.video.poll() is not None else "FFmpeg encoder"
            raise RuntimeError(f"{failed} stopped unexpectedly. See capture.log for details.")
        if self.reader and not self.reader.is_alive():
            raise RuntimeError("The encoder stopped sending video fragments.")
        if self.fragment_count:
            return "Recording with AMD VA-API"
        if time.monotonic() - self.started_at > 20:
            if self.app_id is None:
                raise RuntimeError("Gamescope sent no frames from the Steam interface. See capture.log for details.")
            raise RuntimeError("Capture produced no video. See capture.log for details.")
        return "Starting capture…"

    def stop(self):
        try:
            if self.encoder and self.encoder.poll() is None:
                try:
                    self.encoder.send_signal(signal.SIGINT)
                    self.encoder.wait(timeout=6)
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
            if self.reader and self.reader.ident is not None:
                self.reader.join(timeout=3)
        finally:
            try:
                self.restore_game_audio()
            except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
                decky.logger.warning("Could not inspect game audio while stopping capture.")
            for module in reversed(self.modules):
                try:
                    self.run("pactl", "unload-module", module)
                except (OSError, RuntimeError, subprocess.SubprocessError):
                    decky.logger.warning("Could not unload audio module %s.", module)

    def publish_file(self, partial, stem):
        for number in range(1, 100):
            suffix = "" if number == 1 else f" ({number})"
            output = partial.parent / f"{stem}{suffix}.mp4"
            self.run("mv", "-n", "--", str(partial), str(output))
            if not partial.exists():
                return output.name
        raise RuntimeError("Could not choose an unused filename. The partial file was kept.")

    def snapshot_clip(self, seconds):
        with self.lock:
            replay = self.replay
            if replay is None:
                raise RuntimeError("Turn on Replay Clip before saving.")
            previous = self.fragment_count
            gop = self.advanced["keyframeSeconds"]
            elapsed = min(time.monotonic() - self.last_fragment_at, gop)
            prefix, timestamp = replay.snapshot(seconds, elapsed)
            # The MP4 fragment containing the save point closes at the next keyframe.
            self.lock.wait_for(lambda: self.fragment_count != previous or self.replay is not replay,
                               timeout=gop + 2)
            tail = replay.next_fragment(timestamp)
            if tail is None:
                raise RuntimeError("Could not finish the clip at the next keyframe. Try again.")
            return ClipSnapshot(chain(prefix.chunks, tail))

    def save_clip(self, snapshot, stem, folder):
        process = temporary = None
        try:
            if folder == OUTPUT:
                self.run("mkdir", "-p", "--", str(folder))
            check_output_folder(folder)
            with tempfile.TemporaryFile() as log:
                temporary = folder / f"{stem}.{uuid4().hex[:10]}.partial.mp4"
                process = start_muxer(self.options, log, temporary)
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
            await self._stop_all_capture()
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
        capture = self.capture
        replay = capture.replay if capture else None
        return {
            "enabled": self.settings.get("enabled", True),
            "advanced": advanced_settings(self.settings),
            "excluded": self.settings.get("excluded", {}),
            "current": self.current,
            "message": self.message,
            "captureError": self.capture_error,
            "replayError": self.replay_error,
            "recording": bool(capture and capture.disk) or self.switching,
            "switching": self.switching,
            "replayBuffer": replay is not None,
            "replayReady": replay.ready() if replay is not None else False,
            "replayDuration": self.replay_duration,
            "replayMemoryMiB": replay_memory_mib(self.replay_duration),
            "replayLimits": {
                "minSeconds": REPLAY_MIN_SECONDS,
                "maxSeconds": REPLAY_MAX_SECONDS,
                "minMemoryMiB": REPLAY_MIN_MEMORY_MIB,
                "maxMemoryMiB": REPLAY_MAX_MEMORY_MIB,
            },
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
            create = isinstance(path, dict) and path.get("create") is True
            if isinstance(path, dict):
                path = path.get("path")
            folder = folder_path(path)
            await asyncio.to_thread(prepare_output_folder, folder, create)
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

    async def set_advanced_option(self, key, value):
        if not valid_advanced_option(key, value):
            return {**await self.get_status(), "actionError": "Invalid advanced recording setting."}
        options = advanced_settings(self.settings)
        options[key] = value
        try:
            self.save({**self.settings, "advanced": options})
        except OSError:
            decky.logger.exception("Could not save advanced recording settings")
            return {**await self.get_status(), "actionError": "Could not save advanced settings."}
        return await self.get_status()

    async def set_enabled(self, enabled):
        if not isinstance(enabled, bool):
            raise ValueError("Invalid recording setting.")
        self.save({**self.settings, "enabled": enabled})
        return await self.get_status()

    async def set_excluded(self, app_id, excluded, name=None):
        if not isinstance(app_id, str) or not re.fullmatch(r"[0-9]{1,12}", app_id) or not isinstance(excluded, bool):
            raise ValueError("Invalid game exclusion.")
        games = dict(self.settings.get("excluded", {}))
        if excluded:
            label = name.strip()[:256] if isinstance(name, str) else ""
            games[app_id] = self.games.get(app_id) or label or f"Steam App {app_id}"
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
        async with self.capture_lock:
            if self.quitting or (self.capture and self.capture.disk):
                return await self.get_status()
            if legacy_installed():
                self.message = LEGACY_NOTICE
                return await self.get_status()
            await self._refresh_current_game()
            try:
                await self._start_disk(self.current, "manual")
            except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
                return await self._disk_start_failed(error)
            return await self.get_status()

    async def start_replay_buffer(self):
        return await self.set_replay_enabled(True)

    async def set_replay_enabled(self, enabled):
        if not isinstance(enabled, bool):
            raise ValueError("Invalid Replay Clip setting.")
        async with self.capture_lock:
            if self.quitting or legacy_installed():
                return await self.get_status()
            self.replay_error = ""
            if enabled:
                if self.capture and self.capture.replay is not None:
                    return await self.get_status()
                try:
                    if self.capture is None:
                        await self._refresh_current_game()
                        await self._ensure_capture(self.current, await self._capture_name(self.current, "Replay"))
                    self.capture.set_replay(self.replay_duration)
                except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
                    decky.logger.exception("Could not start replay")
                    self.replay_error = str(error)
                    return {**await self.get_status(), "actionError": str(error)}
            elif self.capture and self.capture.replay is not None:
                self.capture.set_replay(None)
                if self.capture.disk is None:
                    await self._stop_source()
                self.message = ""
            return await self.get_status()

    async def _notify_saved(self, filename):
        try:
            await decky.emit("recorder_saved", filename)
        except Exception as error:
            decky.logger.warning("Could not show save notification: %s", error)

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
                if not capture or capture.replay is None:
                    raise RuntimeError("Turn on Replay Clip before saving.")
                stem = recording_stem(datetime.now(), capture.name, capture.app_id,
                                      self.release_years.get(capture.app_id)) + " - Clip"
                folder = self.output_folder
                snapshot = await asyncio.to_thread(capture.snapshot_clip, seconds)
            self.last_clip = await asyncio.to_thread(capture.save_clip, snapshot, stem, folder)
            await self._notify_saved(self.last_clip)
        except (OSError, ValueError, RuntimeError, struct.error, subprocess.SubprocessError) as error:
            decky.logger.warning("Could not save recording clip: %s", error)
            message = str(error) if isinstance(error, RuntimeError) else "Could not save the clip."
            return {**await self.get_status(), "actionError": message, "clipping": False}
        finally:
            self.clipping = False
        return await self.get_status()

    async def stop_recording(self):
        async with self.capture_lock:
            if self.capture and self.capture.disk:
                # Suppress a restart of this game, while allowing the next game to record.
                await self._refresh_current_game()
                self.attempted = self.current
                try:
                    saved = await self._stop_disk(include_tail=True)
                    if not saved:
                        return {**await self.get_status(), "actionError": "No recording was saved."}
                except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
                    decky.logger.exception("Could not finalize recording")
                    self.capture_error = str(error)
                    return {**await self.get_status(), "actionError": str(error)}
            return await self.get_status()

    async def _capture_name(self, app_id, fallback="Manual Recording"):
        if app_id is None:
            return fallback
        if app_id not in self.games:
            self.games = await asyncio.to_thread(installed_games)
        return self.games.get(app_id, f"Steam App {app_id}")

    async def _ensure_capture(self, app_id, name):
        if self.capture:
            return
        capture = Capture(app_id, name, advanced_settings(self.settings))
        try:
            await asyncio.to_thread(capture.start)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
            try:
                await asyncio.to_thread(capture.stop)
            except (OSError, RuntimeError, subprocess.SubprocessError):
                decky.logger.exception("Could not clean up failed capture startup")
            raise
        self.capture = capture
        self.message = "Starting capture…"

    async def _start_disk(self, app_id, mode):
        self.capture_error = ""
        name = await self._capture_name(app_id)
        capture_was_running = self.capture is not None
        await self._ensure_capture(app_id, name)
        await asyncio.to_thread(self.capture.set_context, app_id, name)
        await asyncio.to_thread(self.capture.start_disk, app_id, name, self.output_folder, capture_was_running)
        self.mode = mode
        if app_id is not None and app_id not in self.release_years:
            self.year_task = asyncio.create_task(asyncio.to_thread(fetch_release_year, app_id))

    async def _disk_start_failed(self, error):
        decky.logger.exception("Could not start recording")
        if self.capture and self.capture.replay is None and self.capture.disk is None:
            try:
                await self._stop_source()
            except (OSError, RuntimeError, subprocess.SubprocessError):
                decky.logger.exception("Could not stop unused capture")
        self.capture_error = str(error)
        return {**await self.get_status(), "actionError": str(error)}

    async def _stop_source(self):
        capture, self.capture = self.capture, None
        self.message = ""
        if capture:
            await asyncio.to_thread(capture.stop)

    async def _finish_recording(self, disk, year_task):
        if year_task:
            year = await year_task
            if year:
                self.release_years[disk.app_id] = year
        try:
            filename = await asyncio.to_thread(disk.finish, self.release_years.get(disk.app_id))
        except IncompleteRecording as error:
            self.capture_error = str(error)
            try:
                await decky.emit("recorder_incomplete", str(error))
            except Exception:
                decky.logger.exception("Could not show incomplete recording notification")
            raise
        if filename:
            self.last_file = filename
            await self._notify_saved(filename)
        return filename

    async def _finish_switched_recording(self, disk, year_task):
        try:
            await self._finish_recording(disk, year_task)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
            decky.logger.exception("Could not finalize the previous recording")
            self.capture_error = str(error)

    async def _stop_disk(self, defer_finalize=False, keep_source=False, include_tail=False):
        capture = self.capture
        if not capture or not capture.disk:
            return None
        # When both outputs are stopping, drain the encoder's final fragment before detaching.
        if capture.replay is None and not keep_source:
            try:
                await self._stop_source()
            except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
                decky.logger.exception("Could not stop capture cleanly")
        disk = await asyncio.to_thread(capture.detach_disk, include_tail and capture.replay is not None)
        self.mode = None
        year_task, self.year_task = self.year_task, None
        if defer_finalize:
            task = asyncio.create_task(self._finish_switched_recording(disk, year_task))
            self.pending_recordings.add(task)
            task.add_done_callback(self.pending_recordings.discard)
            return None
        return await self._finish_recording(disk, year_task)

    async def _stop_all_capture(self):
        if self.capture:
            self.capture.set_replay(None)
            try:
                await self._stop_disk()
            finally:
                await self._stop_source()

    async def _switch_automatic_capture(self, app_id):
        self.switching = True
        try:
            await self._stop_disk(defer_finalize=True, keep_source=True)
            if not self.quitting:
                try:
                    await self._start_disk(app_id, "automatic")
                except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
                    await self._disk_start_failed(error)
        finally:
            self.switching = False

    async def _capture_failed(self, error):
        capture = self.capture
        decky.logger.exception("Capture failed")
        if capture and capture.replay is not None:
            self.replay_error = str(error)
        if capture and capture.disk:
            self.capture_error = str(error)
        try:
            await self._stop_all_capture()
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
            decky.logger.exception("Could not finalize recording")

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
        try:
            games = await asyncio.to_thread(running_games)
        except (OSError, subprocess.SubprocessError) as error:
            decky.logger.warning("Could not identify a running Steam game: %s", error)
            return
        launched = games - self.running_game_ids
        if launched:
            # Prefer the new game even if Steam is still closing the previous one.
            self.current = min(launched, key=int)
        elif self.current not in games:
            self.current = min(games, key=int, default=None)
        self.running_game_ids = games

    async def tick(self):
        if legacy_installed():
            await self._stop_all_capture()
            self.message = LEGACY_NOTICE
            return
        await self._refresh_current_game()
        if self.mode != "manual":
            excluded = self.settings.get("excluded", {})
            enabled = self.settings.get("enabled", True)
            allowed = self.current if enabled and self.current not in excluded else None
            if self.capture and self.capture.disk and self.capture.disk.app_id != allowed:
                self.attempted = allowed
                if allowed is not None:
                    await self._switch_automatic_capture(allowed)
                else:
                    await self._stop_disk(defer_finalize=True)
                return
            if allowed is None:
                self.attempted = None
            elif not (self.capture and self.capture.disk) and self.attempted != allowed:
                self.attempted = allowed
                try:
                    await self._start_disk(allowed, "automatic")
                except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
                    await self._disk_start_failed(error)
                return
        if self.capture:
            if self.capture.disk and self.capture.disk.error:
                self.capture_error = self.capture.disk.error
                self.attempted = self.current
                await self._stop_disk(defer_finalize=True)
            if self.capture:
                if self.current != self.capture.app_id:
                    name = await self._capture_name(self.current, "Steam")
                    await asyncio.to_thread(self.capture.set_context, self.current, name)
                else:
                    await asyncio.to_thread(self.capture.route_game)
                self.message = await asyncio.to_thread(self.capture.status)
