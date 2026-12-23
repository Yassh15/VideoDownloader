from __future__ import annotations

import ipaddress
import os
import re
import shutil
import socket
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from flask import Flask, Response, jsonify, request, send_file, send_from_directory
import yt_dlp

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"

app = Flask(__name__, static_folder=str(STATIC_DIR), static_url_path="")

ALLOWED_IG_HOSTS = {
    "instagram.com",
    "www.instagram.com",
    "m.instagram.com",
}
ALLOWED_YT_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "music.youtube.com",
    "youtu.be",
}

IG_PATH_RE = re.compile(
    r"^/(?:[A-Za-z0-9._-]+/)?(?:reel|reels|p|tv)/([A-Za-z0-9_-]+)/?$"
)
YT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
YT_PATH_ID_RE = re.compile(r"^/(?:shorts|live|embed)/([A-Za-z0-9_-]{11})/?$")
SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")
ALLOWED_OUTPUT_FORMATS = {"mp4", "mp3"}
VIDEO_QUALITY_PRESETS: dict[str, tuple[int, int, int, str]] = {
    # key: (short_side_px, max_fetch_height, crf, audio_bitrate)
    "1080": (1080, 1920, 20, "192k"),
    "720": (720, 1280, 22, "160k"),
    "480": (480, 854, 24, "128k"),
    "360": (360, 640, 26, "96k"),
}
AUDIO_QUALITY_PRESETS: dict[str, str] = {
    "320": "320k",
    "192": "192k",
    "128": "128k",
    "96": "96k",
}

ALLOWED_THUMB_SUFFIXES = (
    ".cdninstagram.com",
    ".fbcdn.net",
    ".ytimg.com",
    ".googleusercontent.com",
)
ALLOWED_THUMB_HOSTS = {
    "i.ytimg.com",
    "img.youtube.com",
}
MAX_THUMB_BYTES = 5 * 1024 * 1024  # 5 MB

TEMP_PREFIX = "reel_dl_"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)


def get_ffmpeg_exe() -> str | None:
    system_ffmpeg = shutil.which("ffmpeg")
    if system_ffmpeg:
        return system_ffmpeg
    try:
        import imageio_ffmpeg

        exe = imageio_ffmpeg.get_ffmpeg_exe()
        if exe and Path(exe).is_file():
            return exe
    except Exception:
        pass
    return None


def cleanup_stale_temp_dirs(max_age_seconds: int = 3600) -> None:
    """Best-effort cleanup for any temp dirs left behind on Windows."""
    tmp_root = Path(tempfile.gettempdir())
    now = time.time()
    for entry in tmp_root.glob(f"{TEMP_PREFIX}*"):
        try:
            if entry.is_dir() and (now - entry.stat().st_mtime) > max_age_seconds:
                shutil.rmtree(entry, ignore_errors=True)
        except OSError:
            pass


def normalize_media_url(raw_url: str) -> tuple[str, str, str]:
    """Validate and normalize an Instagram Reel/post or YouTube Video/Shorts URL.

    Returns (normalized_url, video_id, media_kind) where media_kind is one of:
    'instagram', 'youtube_short', 'youtube_video'.
    """
    if not isinstance(raw_url, str):
        raise ValueError("Please paste an Instagram or YouTube link.")

    url = raw_url.strip()
    if not url:
        raise ValueError("Please paste an Instagram or YouTube link.")

    if len(url) > 2048:
        raise ValueError("That link is too long. Please paste a valid URL.")

    if "://" not in url:
        url = f"https://{url}"

    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        raise ValueError("Only http/https links are supported.")

    hostname = (parsed.hostname or "").lower()

    if hostname in ALLOWED_IG_HOSTS:
        match = IG_PATH_RE.match(parsed.path)
        if not match:
            raise ValueError(
                "That doesn't look like an Instagram Reel or video post link."
            )
        shortcode = match.group(1)
        kind = "reel" if "/reel" in parsed.path.lower() else "p"
        if parsed.path.lower().startswith("/tv/"):
            kind = "tv"
        return f"https://www.instagram.com/{kind}/{shortcode}/", shortcode, "instagram"

    if hostname in ALLOWED_YT_HOSTS:
        if hostname == "youtu.be":
            video_id = parsed.path.strip("/").split("/")[0]
            if YT_ID_RE.match(video_id):
                return f"https://www.youtube.com/watch?v={video_id}", video_id, "youtube_video"
            raise ValueError("That doesn't look like a valid youtu.be link.")

        path_match = YT_PATH_ID_RE.match(parsed.path)
        if path_match:
            video_id = path_match.group(1)
            if parsed.path.lower().startswith("/shorts/"):
                return (
                    f"https://www.youtube.com/shorts/{video_id}",
                    video_id,
                    "youtube_short",
                )
            return f"https://www.youtube.com/watch?v={video_id}", video_id, "youtube_video"

        if parsed.path.rstrip("/") == "/watch":
            qs = urllib.parse.parse_qs(parsed.query)
            video_id = (qs.get("v") or [""])[0]
            if YT_ID_RE.match(video_id):
                return f"https://www.youtube.com/watch?v={video_id}", video_id, "youtube_video"

        raise ValueError(
            "That doesn't look like a valid YouTube Video or Shorts link."
        )

    raise ValueError(
        "Please paste a valid Instagram Reel, YouTube Video, or YouTube Shorts link."
    )


def classify_ytdlp_error(exc: Exception) -> tuple[int, str]:
    msg = str(exc).lower()
    if any(
        token in msg
        for token in (
            "login required",
            "sign in",
            "private",
            "cookies",
            "authentication",
            "not available for this user",
            "restricted",
            "members-only",
            "confirm your age",
        )
    ):
        return (
            403,
            "This video appears to be private, age-restricted, or requires a login.",
        )
    if any(
        token in msg
        for token in (
            "rate-limit",
            "rate limit",
            "429",
            "too many requests",
            "please wait a few minutes",
        )
    ):
        return (
            429,
            "Temporarily rate-limited. Please wait a minute and try again.",
        )
    if any(
        token in msg
        for token in (
            "404",
            "not found",
            "deleted",
            "does not exist",
            "unable to extract",
            "empty media response",
            "no video formats found",
            "video unavailable",
            "has been removed",
        )
    ):
        return (
            404,
            "Could not find a downloadable video at that link.",
        )
    if "timed out" in msg or "timeout" in msg or "connection" in msg:
        return (
            504,
            "Timed out connecting. Check your internet connection and try again.",
        )
    return (
        422,
        "Could not fetch this video. Try again shortly or update yt-dlp.",
    )


def format_duration(seconds: Any) -> str:
    if not isinstance(seconds, (int, float)) or seconds <= 0:
        return ""
    total = int(round(seconds))
    mins, secs = divmod(total, 60)
    hours, mins = divmod(mins, 60)
    if hours > 0:
        return f"{hours}:{mins:02d}:{secs:02d}"
    return f"{mins}:{secs:02d}"


def safe_download_name(
    media_kind: str, media_id: str, ext: str, quality_tag: str = ""
) -> str:
    clean_ext = ext.lstrip(".").lower()
    if clean_ext not in {"mp4", "mp3", "mkv", "webm", "mov", "m4a"}:
        clean_ext = "mp4"
    prefix_map = {
        "instagram": "reel",
        "youtube_short": "short",
        "youtube_video": "youtube",
    }
    parts = [prefix_map.get(media_kind, "video")]
    clean_id = SAFE_FILENAME_RE.sub("_", media_id).strip("_")[:32]
    if clean_id:
        parts.append(clean_id)
    if quality_tag:
        clean_q = SAFE_FILENAME_RE.sub("_", quality_tag.strip()).strip("_")[:16]
        if clean_q:
            parts.append(clean_q)
    return f"{'_'.join(parts)}.{clean_ext}"


def _is_allowed_thumb_host(host: str) -> bool:
    return host in ALLOWED_THUMB_HOSTS or any(
        host.endswith(suffix) for suffix in ALLOWED_THUMB_SUFFIXES
    )


def is_allowed_thumb_url(url: str) -> bool:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https":
        return False
    if parsed.username or parsed.password:
        return False
    if parsed.port not in (None, 443):
        return False
    host = (parsed.hostname or "").lower()
    if not _is_allowed_thumb_host(host):
        return False
    try:
        infos = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except socket.gaierror:
        return False
    if not infos:
        return False
    for info in infos:
        ip_str = info[4][0]
        ip_obj = ipaddress.ip_address(ip_str)
        if not ip_obj.is_global:
            return False
    return True


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not is_allowed_thumb_url(newurl):
            raise urllib.error.HTTPError(newurl, 403, "Blocked redirect host", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


@app.after_request
def add_security_headers(response: Response) -> Response:
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    return response


@app.get("/")
def index():
    return send_from_directory(STATIC_DIR, "index.html")


@app.get("/health")
def health():
    return jsonify(
        {
            "ok": True,
            "ffmpeg": get_ffmpeg_exe() is not None,
            "yt_dlp_version": yt_dlp.version.__version__,
        }
    )


def _build_base_ydl_opts(media_kind: str, socket_timeout: int) -> dict[str, Any]:
    opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "socket_timeout": socket_timeout,
    }
    if media_kind == "instagram":
        opts["http_headers"] = {"User-Agent": USER_AGENT}
    return opts


@app.post("/fetch")
def fetch_media():
    payload = request.get_json(silent=True) or {}
    try:
        url, media_id, media_kind = normalize_media_url(payload.get("url", ""))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    ydl_opts = _build_base_ydl_opts(media_kind, socket_timeout=20)
    ydl_opts["skip_download"] = True

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception as exc:
        status, message = classify_ytdlp_error(exc)
        return jsonify({"error": message}), status

    if not isinstance(info, dict):
        return jsonify({"error": "No media information was returned for that link."}), 404

    if info.get("_type") == "playlist" and info.get("entries"):
        entries = [e for e in info["entries"] if isinstance(e, dict)]
        if not entries:
            return jsonify({"error": "No video found at that link."}), 404
        info = entries[0]

    raw_thumb = info.get("thumbnail") or ""
    thumb_proxy = ""
    if isinstance(raw_thumb, str) and raw_thumb.startswith("https://"):
        parsed_thumb = urllib.parse.urlparse(raw_thumb)
        thumb_host = (parsed_thumb.hostname or "").lower()
        if _is_allowed_thumb_host(thumb_host):
            thumb_proxy = f"/thumbnail?src={urllib.parse.quote(raw_thumb, safe='')}"

    duration_sec = info.get("duration")

    source_short_side = None
    best_dims: tuple[int, int] | None = None
    for fmt in info.get("formats") or []:
        if fmt.get("vcodec") not in (None, "none"):
            w, h = fmt.get("width"), fmt.get("height")
            if isinstance(w, int) and isinstance(h, int) and w > 0 and h > 0:
                short = min(w, h)
                if not source_short_side or short > source_short_side:
                    source_short_side = short
                    best_dims = (w, h)
    if not source_short_side:
        w, h = info.get("width"), info.get("height")
        if isinstance(w, int) and isinstance(h, int) and w > 0 and h > 0:
            source_short_side = min(w, h)
            best_dims = (w, h)

    if media_kind in {"instagram", "youtube_short"}:
        orientation = "portrait"
    elif best_dims and best_dims[1] > best_dims[0]:
        orientation = "portrait"
    else:
        orientation = "landscape"

    return jsonify(
        {
            "id": str(info.get("id") or media_id),
            "url": url,
            "media_kind": media_kind,
            "orientation": orientation,
            "duration": duration_sec,
            "duration_label": format_duration(duration_sec),
            "thumbnail": thumb_proxy,
            "source_quality": f"{source_short_side}p" if source_short_side else None,
        }
    )


@app.get("/thumbnail")
def thumbnail():
    src = request.args.get("src", "")
    if not src or not is_allowed_thumb_url(src):
        return jsonify({"error": "Thumbnail URL not allowed."}), 400

    parsed_src = urllib.parse.urlparse(src)
    headers = {"User-Agent": USER_AGENT}
    if any((parsed_src.hostname or "").lower().endswith(s) for s in (".cdninstagram.com", ".fbcdn.net")):
        headers["Referer"] = "https://www.instagram.com/"
    req = urllib.request.Request(src, headers=headers)
    opener = urllib.request.build_opener(_SafeRedirectHandler)
    try:
        with opener.open(req, timeout=10) as resp:
            content_type = resp.headers.get("Content-Type", "").split(";")[0].strip().lower()
            if not content_type.startswith("image/"):
                return jsonify({"error": "Upstream response is not an image."}), 415
            data = resp.read(MAX_THUMB_BYTES + 1)
            if len(data) > MAX_THUMB_BYTES:
                return jsonify({"error": "Thumbnail too large."}), 413
            return Response(
                data,
                mimetype=content_type,
                headers={"Cache-Control": "public, max-age=300"},
            )
    except (urllib.error.URLError, TimeoutError, OSError):
        return jsonify({"error": "Could not load thumbnail."}), 502


def _convert_to_mp3(
    source_path: Path, output_path: Path, ffmpeg_exe: str, bitrate: str = "192k"
) -> None:
    proc = subprocess.run(
        [
            ffmpeg_exe,
            "-y",
            "-i",
            str(source_path),
            "-vn",
            "-c:a",
            "libmp3lame",
            "-b:a",
            bitrate,
            str(output_path),
        ],
        capture_output=True,
        text=True,
        timeout=120,
    )
    if proc.returncode != 0 or not output_path.is_file() or output_path.stat().st_size == 0:
        stderr_lower = (proc.stderr or "").lower()
        if "does not contain any stream" in stderr_lower or "output file is empty" in stderr_lower:
            raise ValueError("This Reel does not contain an audio track to convert to MP3.")
        raise RuntimeError("Failed to convert audio to MP3.")


def _convert_video_quality(
    source_path: Path,
    output_path: Path,
    ffmpeg_exe: str,
    short_side: int,
    crf: int,
    audio_bitrate: str,
) -> None:
    scale_filter = (
        f"scale=w=if(gte(iw\\,ih)\\,-2\\,{short_side})"
        f":h=if(gte(iw\\,ih)\\,{short_side}\\,-2)"
    )
    proc = subprocess.run(
        [
            ffmpeg_exe,
            "-y",
            "-i",
            str(source_path),
            "-vf",
            scale_filter,
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            str(crf),
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            "-c:a",
            "aac",
            "-b:a",
            audio_bitrate,
            "-ar",
            "48000",
            str(output_path),
        ],
        capture_output=True,
        text=True,
        timeout=180,
    )
    if proc.returncode != 0 or not output_path.is_file() or output_path.stat().st_size == 0:
        raise RuntimeError("Failed to convert video to the selected quality.")


@app.post("/download")
def download_media():
    cleanup_stale_temp_dirs()

    payload = request.get_json(silent=True) or {}
    try:
        url, media_id, media_kind = normalize_media_url(payload.get("url", ""))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    output_format = str(payload.get("output_format") or "mp4").strip().lower()
    if output_format not in ALLOWED_OUTPUT_FORMATS:
        return jsonify({"error": "Invalid format. Choose MP4 or MP3."}), 400

    raw_quality = str(payload.get("quality") or "").strip().lower()
    if output_format == "mp3":
        quality = raw_quality or "192"
        if quality not in AUDIO_QUALITY_PRESETS:
            return jsonify({"error": "Invalid MP3 quality selection."}), 400
    else:
        quality = raw_quality or "original"
        if quality != "original" and quality not in VIDEO_QUALITY_PRESETS:
            return jsonify({"error": "Invalid MP4 quality selection."}), 400

    ffmpeg_exe = get_ffmpeg_exe()
    needs_ffmpeg = output_format == "mp3" or (output_format == "mp4" and quality != "original")
    if needs_ffmpeg and not ffmpeg_exe:
        return (
            jsonify(
                {
                    "error": "Quality conversion requires ffmpeg. Install it with: pip install imageio-ffmpeg"
                }
            ),
            500,
        )

    tmpdir = Path(tempfile.mkdtemp(prefix=TEMP_PREFIX))
    if output_format == "mp3":
        format_spec = "bestaudio/best"
    elif quality != "original" and ffmpeg_exe:
        _, max_h, _, _ = VIDEO_QUALITY_PRESETS[quality]
        format_spec = (
            f"bestvideo[height<={max_h}][ext=mp4]+bestaudio[ext=m4a]"
            f"/bestvideo[height<={max_h}]+bestaudio"
            "/bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best"
        )
    else:
        format_spec = (
            "bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best"
            if ffmpeg_exe
            else "best[ext=mp4]/best"
        )

    ydl_opts = _build_base_ydl_opts(media_kind, socket_timeout=25)
    ydl_opts["format"] = format_spec
    ydl_opts["outtmpl"] = str(tmpdir / "%(id)s.%(ext)s")
    ydl_opts["restrictfilenames"] = True
    if ffmpeg_exe:
        ydl_opts["ffmpeg_location"] = ffmpeg_exe
        if output_format == "mp4":
            ydl_opts["merge_output_format"] = "mp4"

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=True)
    except Exception as exc:
        shutil.rmtree(tmpdir, ignore_errors=True)
        status, message = classify_ytdlp_error(exc)
        return jsonify({"error": message}), status

    if isinstance(info, dict) and info.get("_type") == "playlist" and info.get("entries"):
        entries = [e for e in info["entries"] if isinstance(e, dict)]
        info = entries[0] if entries else info

    files = [
        p
        for p in tmpdir.iterdir()
        if p.is_file() and p.suffix.lower() not in {".part", ".ytdl", ".temp"}
    ]
    if not files:
        shutil.rmtree(tmpdir, ignore_errors=True)
        return jsonify({"error": "Download completed without a media file. Please try again."}), 500

    files.sort(key=lambda p: p.stat().st_size, reverse=True)
    media_path = files[0]
    quality_tag = ""

    if output_format == "mp3":
        bitrate = AUDIO_QUALITY_PRESETS[quality]
        mp3_path = tmpdir / f"{media_path.stem}_{quality}kbps.mp3"
        try:
            _convert_to_mp3(media_path, mp3_path, ffmpeg_exe, bitrate=bitrate)  # type: ignore[arg-type]
        except ValueError as exc:
            shutil.rmtree(tmpdir, ignore_errors=True)
            return jsonify({"error": str(exc)}), 422
        except (RuntimeError, subprocess.TimeoutExpired):
            shutil.rmtree(tmpdir, ignore_errors=True)
            return jsonify({"error": "Failed to convert this audio to MP3."}), 500
        media_path = mp3_path
        ext = "mp3"
        mimetype = "audio/mpeg"
        quality_tag = f"{quality}kbps"
    elif quality != "original":
        short_side, _, crf, audio_bitrate = VIDEO_QUALITY_PRESETS[quality]
        converted_path = tmpdir / f"{media_path.stem}_{quality}p.mp4"
        try:
            _convert_video_quality(
                media_path,
                converted_path,
                ffmpeg_exe,  # type: ignore[arg-type]
                short_side=short_side,
                crf=crf,
                audio_bitrate=audio_bitrate,
            )
        except (RuntimeError, subprocess.TimeoutExpired):
            shutil.rmtree(tmpdir, ignore_errors=True)
            return jsonify({"error": f"Failed to convert this video to {quality}p."}), 500
        media_path = converted_path
        ext = "mp4"
        mimetype = "video/mp4"
        quality_tag = f"{quality}p"
    else:
        ext = media_path.suffix.lstrip(".").lower() or "mp4"
        mimetype = "video/mp4" if ext == "mp4" else "application/octet-stream"

    filename = safe_download_name(media_kind, media_id, ext, quality_tag=quality_tag)

    response = send_file(
        media_path,
        as_attachment=True,
        download_name=filename,
        mimetype=mimetype,
    )
    response.headers["X-Download-Filename"] = filename
    response.call_on_close(lambda: shutil.rmtree(tmpdir, ignore_errors=True))
    return response


if __name__ == "__main__":
    cleanup_stale_temp_dirs()
    port = int(os.environ.get("PORT", "5000"))
    print(f"Video Downloader running at http://127.0.0.1:{port}")
    app.run(host="127.0.0.1", port=port, debug=False)
