"""
Media File Validator - Validates media file integrity using ffprobe
Checks for audio/video streams, codec compatibility, duration, corruption.
"""

import subprocess
import json
import os
from pathlib import Path
from dataclasses import dataclass, field
from typing import Optional, List, Dict, Any
from enum import Enum


class ValidationStatus(Enum):
    VALID = "valid"
    INVALID = "invalid"
    WARNING = "warning"
    ERROR = "error"


@dataclass
class StreamInfo:
    """Information about a media stream"""
    index: int
    codec_type: str  # "video", "audio", "subtitle", "data"
    codec_name: str
    codec_long_name: str
    width: Optional[int] = None
    height: Optional[int] = None
    sample_rate: Optional[int] = None
    channels: Optional[int] = None
    channel_layout: Optional[str] = None
    bit_rate: Optional[int] = None
    duration: Optional[float] = None
    language: Optional[str] = None
    tags: Dict[str, str] = field(default_factory=dict)


@dataclass
class MediaValidationResult:
    """Result of media file validation"""
    file_path: str
    status: ValidationStatus
    has_video: bool = False
    has_audio: bool = False
    video_streams: List[StreamInfo] = field(default_factory=list)
    audio_streams: List[StreamInfo] = field(default_factory=list)
    duration: Optional[float] = None
    size_bytes: int = 0
    format_name: str = ""
    format_long_name: str = ""
    bit_rate: Optional[int] = None
    errors: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    details: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "file_path": self.file_path,
            "status": self.status.value,
            "has_video": self.has_video,
            "has_audio": self.has_audio,
            "duration": self.duration,
            "size_bytes": self.size_bytes,
            "format_name": self.format_name,
            "bit_rate": self.bit_rate,
            "errors": self.errors,
            "warnings": self.warnings,
            "video_streams": [
                {
                    "index": s.index,
                    "codec": s.codec_name,
                    "width": s.width,
                    "height": s.height,
                    "bit_rate": s.bit_rate,
                    "duration": s.duration,
                } for s in self.video_streams
            ],
            "audio_streams": [
                {
                    "index": s.index,
                    "codec": s.codec_name,
                    "sample_rate": s.sample_rate,
                    "channels": s.channels,
                    "bit_rate": s.bit_rate,
                    "duration": s.duration,
                } for s in self.audio_streams
            ],
        }

    @property
    def is_valid_for_video_output(self) -> bool:
        """Check if file is valid for final video output (has both audio and video)"""
        return self.status == ValidationStatus.VALID and self.has_video and self.has_audio

    @property
    def is_valid_audio_only(self) -> bool:
        """Check if file is valid as audio-only"""
        return self.status in (ValidationStatus.VALID, ValidationStatus.WARNING) and self.has_audio


class MediaValidator:
    """Validates media files using ffprobe"""

    def __init__(self, ffprobe_path: str = "ffprobe", ffmpeg_path: str = "ffmpeg"):
        self.ffprobe_path = ffprobe_path
        self.ffmpeg_path = ffmpeg_path
        self._verify_tools()

    def _verify_tools(self):
        """Verify ffprobe and ffmpeg are available"""
        for tool, path in [("ffprobe", self.ffprobe_path), ("ffmpeg", self.ffmpeg_path)]:
            try:
                subprocess.run([path, "-version"], capture_output=True, timeout=5)
            except (FileNotFoundError, subprocess.TimeoutExpired):
                raise RuntimeError(f"{tool} not found at {path}. Please install FFmpeg.")

    def validate(self, file_path: str, require_audio: bool = True, require_video: bool = True) -> MediaValidationResult:
        """
        Validate a media file.

        Args:
            file_path: Path to media file
            require_audio: Require audio stream for VALID status
            require_video: Require video stream for VALID status

        Returns:
            MediaValidationResult with validation details
        """
        result = MediaValidationResult(file_path=file_path, status=ValidationStatus.ERROR)

        # Check file exists
        path = Path(file_path)
        if not path.exists():
            result.errors.append(f"File not found: {file_path}")
            return result

        if not path.is_file():
            result.errors.append(f"Path is not a file: {file_path}")
            return result

        result.size_bytes = path.stat().st_size
        if result.size_bytes == 0:
            result.errors.append("File is empty (0 bytes)")
            return result

        # Run ffprobe
        try:
            probe_data = self._run_ffprobe(file_path)
        except subprocess.TimeoutExpired:
            result.errors.append("ffprobe timeout - file may be corrupted or too large")
            return result
        except Exception as e:
            result.errors.append(f"ffprobe failed: {e}")
            return result

        # Parse format info
        format_info = probe_data.get("format", {})
        result.format_name = format_info.get("format_name", "")
        result.format_long_name = format_info.get("format_long_name", "")
        result.duration = self._parse_duration(format_info.get("duration"))
        result.bit_rate = self._parse_int(format_info.get("bit_rate"))

        # Parse streams
        streams = probe_data.get("streams", [])
        for stream in streams:
            stream_info = self._parse_stream(stream)
            if stream_info.codec_type == "video":
                result.video_streams.append(stream_info)
                result.has_video = True
            elif stream_info.codec_type == "audio":
                result.audio_streams.append(stream_info)
                result.has_audio = True

        # Determine overall status
        result.status = self._determine_status(result, require_audio, require_video)

        return result

    def _run_ffprobe(self, file_path: str) -> dict:
        """Run ffprobe and return parsed JSON"""
        cmd = [
            self.ffprobe_path,
            "-v", "error",
            "-show_format",
            "-show_streams",
            "-of", "json",
            file_path,
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        if proc.returncode != 0:
            raise RuntimeError(f"ffprobe failed: {proc.stderr}")
        return json.loads(proc.stdout)

    def _parse_stream(self, stream: dict) -> StreamInfo:
        """Parse stream info from ffprobe output"""
        return StreamInfo(
            index=stream.get("index", 0),
            codec_type=stream.get("codec_type", "unknown"),
            codec_name=stream.get("codec_name", ""),
            codec_long_name=stream.get("codec_long_name", ""),
            width=stream.get("width"),
            height=stream.get("height"),
            sample_rate=self._parse_int(stream.get("sample_rate")),
            channels=stream.get("channels"),
            channel_layout=stream.get("channel_layout"),
            bit_rate=self._parse_int(stream.get("bit_rate")),
            duration=self._parse_duration(stream.get("duration")),
            language=stream.get("tags", {}).get("language"),
            tags=stream.get("tags", {}),
        )

    def _parse_duration(self, value: Any) -> Optional[float]:
        """Parse duration value"""
        if value is None:
            return None
        try:
            return float(value)
        except (ValueError, TypeError):
            return None

    def _parse_int(self, value: Any) -> Optional[int]:
        """Parse integer value"""
        if value is None:
            return None
        try:
            return int(value)
        except (ValueError, TypeError):
            return None

    def _determine_status(self, result: MediaValidationResult,
                          require_audio: bool, require_video: bool) -> ValidationStatus:
        """Determine overall validation status"""
        if result.errors:
            return ValidationStatus.ERROR

        # Check required streams
        missing = []
        if require_video and not result.has_video:
            missing.append("video")
        if require_audio and not result.has_audio:
            missing.append("audio")

        if missing:
            result.errors.append(f"Missing required stream(s): {', '.join(missing)}")
            return ValidationStatus.INVALID

        # Check for common issues
        if result.duration is not None and result.duration < 0.1:
            result.warnings.append("Very short duration (< 0.1s)")
            return ValidationStatus.WARNING

        # Check video stream validity
        for vs in result.video_streams:
            if vs.width is None or vs.height is None:
                result.warnings.append("Video stream missing dimensions")
                return ValidationStatus.WARNING
            if vs.width < 16 or vs.height < 16:
                result.warnings.append(f"Video resolution very low: {vs.width}x{vs.height}")
                return ValidationStatus.WARNING

        # Check audio stream validity
        for aus in result.audio_streams:
            if aus.sample_rate is None or aus.sample_rate < 8000:
                result.warnings.append(f"Audio sample rate low or missing: {aus.sample_rate}")
                return ValidationStatus.WARNING
            if aus.channels is None or aus.channels < 1:
                result.warnings.append("Audio channels missing or invalid")
                return ValidationStatus.WARNING

        return ValidationStatus.VALID

    def quick_check(self, file_path: str) -> tuple[bool, str]:
        """
        Quick validation - returns (is_valid, message)
        """
        result = self.validate(file_path)
        if result.status == ValidationStatus.VALID:
            return True, "OK"
        elif result.status == ValidationStatus.WARNING:
            return True, f"Warning: {', '.join(result.warnings)}"
        else:
            return False, f"Invalid: {', '.join(result.errors)}"

    def get_duration(self, file_path: str) -> Optional[float]:
        """Get media duration in seconds"""
        result = self.validate(file_path, require_audio=False, require_video=False)
        return result.duration

    def has_audio_stream(self, file_path: str) -> bool:
        """Quick check for audio stream"""
        result = self.validate(file_path, require_audio=True, require_video=False)
        return result.has_audio

    def has_video_stream(self, file_path: str) -> bool:
        """Quick check for video stream"""
        result = self.validate(file_path, require_audio=False, require_video=True)
        return result.has_video

    def get_streams_info(self, file_path: str) -> Dict[str, List[StreamInfo]]:
        """Get detailed stream information"""
        result = self.validate(file_path, require_audio=False, require_video=False)
        return {
            "video": result.video_streams,
            "audio": result.audio_streams,
        }


def validate_media_file(file_path: str, require_audio: bool = True, require_video: bool = True) -> MediaValidationResult:
    """Convenience function for quick validation"""
    validator = MediaValidator()
    return validator.validate(file_path, require_audio, require_video)


def quick_validate(file_path: str) -> tuple[bool, str]:
    """Convenience function for quick check"""
    validator = MediaValidator()
    return validator.quick_check(file_path)