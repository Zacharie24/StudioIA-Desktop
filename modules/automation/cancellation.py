"""
CancellationToken Pattern - Cooperative Cancellation for Long-Running Operations
Thread-safe cancellation tokens with job tracking and FFmpeg process management.
"""

import threading
import time
import subprocess
import weakref
from typing import Dict, Optional, Set, Callable, Any
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
import uuid


class CancellationReason(Enum):
    USER_REQUESTED = "user_requested"
    TIMEOUT = "timeout"
    ERROR = "error"
    ORPHAN_RECOVERY = "orphan_recovery"
    SYSTEM_SHUTDOWN = "system_shutdown"


@dataclass
class CancellationToken:
    """
    Cooperative cancellation token - checked by long-running operations.
    Thread-safe with optional callback on cancellation.
    """
    job_id: str
    reason: CancellationReason = CancellationReason.USER_REQUESTED
    _cancelled: bool = field(default=False, init=False)
    _lock: threading.RLock = field(default_factory=threading.RLock, init=False)
    _callbacks: list = field(default_factory=list, init=False)
    _created_at: datetime = field(default_factory=datetime.now, init=False)
    _cancelled_at: Optional[datetime] = field(default=None, init=False)

    def request_cancel(self, reason: CancellationReason = None) -> bool:
        """Request cancellation. Returns True if this call triggered the cancellation."""
        with self._lock:
            if self._cancelled:
                return False
            self._cancelled = True
            self._cancelled_at = datetime.now()
            if reason:
                self.reason = reason
            # Execute callbacks
            for callback in self._callbacks:
                try:
                    callback(self)
                except Exception:
                    pass  # Ignore callback errors
            return True

    @property
    def is_cancelled(self) -> bool:
        """Check if cancellation has been requested"""
        with self._lock:
            return self._cancelled

    def throw_if_cancelled(self):
        """Raise OperationCancelledError if cancelled"""
        if self.is_cancelled:
            raise OperationCancelledError(self.job_id, self.reason)

    def add_callback(self, callback: Callable[['CancellationToken'], None]):
        """Add callback to be called on cancellation"""
        with self._lock:
            self._callbacks.append(callback)

    def remove_callback(self, callback: Callable):
        """Remove callback"""
        with self._lock:
            if callback in self._callbacks:
                self._callbacks.remove(callback)

    @property
    def cancelled_at(self) -> Optional[datetime]:
        with self._lock:
            return self._cancelled_at

    @property
    def elapsed_since_cancel(self) -> Optional[float]:
        """Seconds since cancellation was requested"""
        with self._lock:
            if self._cancelled_at:
                return (datetime.now() - self._cancelled_at).total_seconds()
            return None


class OperationCancelledError(Exception):
    """Raised when operation is cancelled cooperatively"""
    def __init__(self, job_id: str, reason: CancellationReason = CancellationReason.USER_REQUESTED):
        self.job_id = job_id
        self.reason = reason
        super().__init__(f"Operation cancelled for job {job_id} (reason: {reason.value})")


# Global token registry
_token_registry: Dict[str, CancellationToken] = {}
_registry_lock = threading.RLock()

# FFmpeg process tracking
_ffmpeg_processes: Dict[str, subprocess.Popen] = {}
_ffmpeg_lock = threading.RLock()


def get_cancellation_token(job_id: str, create: bool = True) -> Optional[CancellationToken]:
    """Get or create cancellation token for a job"""
    with _registry_lock:
        if job_id in _token_registry:
            return _token_registry[job_id]
        if create:
            token = CancellationToken(job_id)
            _token_registry[job_id] = token
            return token
        return None


def create_cancellation_token(job_id: str = None) -> CancellationToken:
    """Create new cancellation token"""
    if job_id is None:
        job_id = str(uuid.uuid4())[:8]
    with _registry_lock:
        token = CancellationToken(job_id)
        _token_registry[job_id] = token
        return token


def remove_cancellation_token(job_id: str) -> bool:
    """Remove token from registry"""
    with _registry_lock:
        if job_id in _token_registry:
            del _token_registry[job_id]
            return True
        return False


def cancel_job(job_id: str, reason: CancellationReason = CancellationReason.USER_REQUESTED) -> bool:
    """Request cancellation for a job"""
    token = get_cancellation_token(job_id, create=False)
    if token:
        return token.request_cancel(reason)
    return False


def is_job_cancelled(job_id: str) -> bool:
    """Check if job is cancelled"""
    token = get_cancellation_token(job_id, create=False)
    return token.is_cancelled if token else False


def register_ffmpeg_process(job_id: str, proc: subprocess.Popen):
    """Register an FFmpeg process for a job"""
    with _ffmpeg_lock:
        if job_id not in _ffmpeg_processes:
            _ffmpeg_processes[job_id] = []
        _ffmpeg_processes[job_id].append(proc)

        # Add callback to clean up on cancellation
        token = get_cancellation_token(job_id)
        if token:
            token.add_callback(lambda t: _terminate_ffmpeg_for_job(job_id))


def unregister_ffmpeg_process(job_id: str, proc: subprocess.Popen):
    """Unregister an FFmpeg process"""
    with _ffmpeg_lock:
        if job_id in _ffmpeg_processes:
            try:
                _ffmpeg_processes[job_id].remove(proc)
                if not _ffmpeg_processes[job_id]:
                    del _ffmpeg_processes[job_id]
            except ValueError:
                pass


def _terminate_ffmpeg_for_job(job_id: str):
    """Terminate all FFmpeg processes for a job"""
    with _ffmpeg_lock:
        if job_id in _ffmpeg_processes:
            for proc in _ffmpeg_processes[job_id]:
                try:
                    if proc.poll() is None:  # Still running
                        proc.terminate()
                        # Give it a moment to terminate gracefully
                        try:
                            proc.wait(timeout=3)
                        except subprocess.TimeoutExpired:
                            proc.kill()
                            proc.wait(timeout=1)
                except Exception:
                    pass
            del _ffmpeg_processes[job_id]


def cancel_ffmpeg_processes(job_id: str) -> int:
    """Manually cancel FFmpeg processes for a job. Returns count terminated."""
    with _ffmpeg_lock:
        count = 0
        if job_id in _ffmpeg_processes:
            for proc in _ffmpeg_processes[job_id]:
                try:
                    if proc.poll() is None:
                        proc.terminate()
                        try:
                            proc.wait(timeout=3)
                        except subprocess.TimeoutExpired:
                            proc.kill()
                            proc.wait(timeout=1)
                        count += 1
                except Exception:
                    pass
            del _ffmpeg_processes[job_id]
        return count


def get_active_ffmpeg_count(job_id: str) -> int:
    """Get number of active FFmpeg processes for a job"""
    with _ffmpeg_lock:
        if job_id in _ffmpeg_processes:
            return sum(1 for p in _ffmpeg_processes[job_id] if p.poll() is None)
        return 0


def get_all_active_jobs() -> Dict[str, Dict[str, Any]]:
    """Get info about all jobs with active tokens"""
    with _registry_lock:
        result = {}
        for job_id, token in _token_registry.items():
            result[job_id] = {
                "job_id": job_id,
                "is_cancelled": token.is_cancelled,
                "reason": token.reason.value if token.is_cancelled else None,
                "created_at": token._created_at.isoformat(),
                "cancelled_at": token._cancelled_at.isoformat() if token._cancelled_at else None,
                "active_ffmpeg": get_active_ffmpeg_count(job_id),
            }
        return result


def cleanup_completed_jobs(max_age_hours: int = 24):
    """Remove tokens for completed/old jobs"""
    with _registry_lock:
        now = datetime.now()
        to_remove = []
        for job_id, token in _token_registry.items():
            age = (now - token._created_at).total_seconds() / 3600
            if age > max_age_hours:
                to_remove.append(job_id)
        for job_id in to_remove:
            del _token_registry[job_id]


# Context manager for automatic cancellation handling
class CancellationContext:
    """Context manager for operations that should respect cancellation"""

    def __init__(self, job_id: str, check_interval: float = 1.0):
        self.job_id = job_id
        self.token = get_cancellation_token(job_id)
        self.check_interval = check_interval
        self._last_check = 0

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        # Clean up token if operation completed normally
        if exc_type is None:
            remove_cancellation_token(self.job_id)
        return False

    def check(self):
        """Check for cancellation, raise if cancelled"""
        if self.token:
            self.token.throw_if_cancelled()

    def periodic_check(self, force: bool = False) -> bool:
        """Check periodically based on interval. Returns True if cancelled."""
        now = time.time()
        if force or (now - self._last_check) >= self.check_interval:
            self._last_check = now
            self.check()
            return True
        return False


# Decorator for cancellable functions
def cancellable(job_id_param: str = "job_id"):
    """Decorator to make a function cancellable"""
    def decorator(func):
        def wrapper(*args, **kwargs):
            job_id = kwargs.get(job_id_param)
            if not job_id and args:
                # Try to get from first arg if it's a dict/object with job_id
                if hasattr(args[0], 'get'):
                    job_id = args[0].get(job_id_param)
                elif hasattr(args[0], 'job_id'):
                    job_id = args[0].job_id

            if job_id:
                token = get_cancellation_token(job_id)
                if token and token.is_cancelled:
                    raise OperationCancelledError(job_id)
            return func(*args, **kwargs)
        return wrapper
    return decorator