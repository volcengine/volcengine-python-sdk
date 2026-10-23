# coding=utf-8
"""Shared token cache protocol (used by ve CLI and the SDKs in every language).

- OAuth refreshes are not locked; signin / SSO refreshes do not revoke the old
  refresh_token or previously issued STS, so concurrent refreshes only cost a
  few extra calls.
- An explicit refresh writes back while holding ``<cache>.lock`` (created
  atomically with O_EXCL; only the owner removes it). If the lock exists and is
  not older than _LOCK_STALE_AFTER (by mtime) the write-back is skipped;
  otherwise it is treated as stale, removed, and acquisition is retried once.
  Two processes removing a stale lock at the same time may both write back;
  every write is an atomic whole-file replacement of valid credentials, so this
  is harmless.
- The cache is re-read under the lock: a missing file (logged out) is not
  recreated; if any baseline field read before the refresh has changed (another
  process refreshed or re-logged in) the write-back is abandoned. Right before
  the rename the lock must still be ours and the cache byte-identical to the
  re-read content, otherwise (login / logout ran meanwhile) the write-back is
  skipped and the temp file removed.
- The write-back patches the latest JSON on disk, only overwriting refreshed
  fields and keeping every other field verbatim, then atomically replaces the
  file via a temp file in the same directory + rename. Any failure only skips
  the write-back.
- login / logout take priority: remove ``<cache>.lock`` first, then write or
  delete the cache without waiting.
"""
import binascii
import errno
import io
import json
import os
import socket
import sys
import tempfile
import time
from collections import OrderedDict

_LOCK_SUFFIX = ".lock"
# Age after which a lock file is considered stale (a write-back takes ms).
_LOCK_STALE_AFTER = 10.0
# Upper bound for retrying rename on Windows when the target is briefly open.
_RENAME_RETRY_WAIT = 1.0
_RETRY_PERIOD = 0.01

_JSON_WHITESPACE = " \t\n\r"


class _TokenCacheSkip(Exception):
    """Base class for conditions where the write-back is skipped silently."""


class _TokenCacheLockBusy(_TokenCacheSkip):
    """The token cache is locked by another process."""


class _TokenCacheGone(_TokenCacheSkip):
    """The token cache no longer exists (logged out)."""


class _TokenCacheChanged(_TokenCacheSkip):
    """The token cache was updated by another process."""


def _token_cache_lock_path(cache_path):
    return cache_path + _LOCK_SUFFIX


class _TokenCacheLock(object):
    def __init__(self, path, token):
        self.path = path
        self.token = token

    def is_held(self):
        """Return True if the lock file still exists and carries our token
        (login / logout remove it; a stale-lock takeover replaces it)."""
        try:
            with io.open(self.path, "r", encoding="utf-8") as f:
                content = json.loads(f.read())
        except (IOError, OSError, ValueError):
            return False
        return isinstance(content, dict) and content.get("token") == self.token

    def release(self):
        """Remove the lock file only if it is still ours."""
        if self.is_held():
            _remove_quietly(self.path)


def _acquire_token_cache_lock(cache_path):
    """Create the lock file with O_EXCL without waiting.

    Raises _TokenCacheLockBusy when a lock not older than _LOCK_STALE_AFTER
    exists; a stale lock is removed and acquisition is retried once.
    """
    lock_path = _token_cache_lock_path(cache_path)
    try:
        return _create_token_cache_lock(lock_path)
    except _TokenCacheLockBusy:
        pass
    try:
        mtime = os.stat(lock_path).st_mtime
    except OSError:
        mtime = None
    if mtime is not None and time.time() - mtime <= _LOCK_STALE_AFTER:
        raise _TokenCacheLockBusy()
    # Stale (or just released) lock: remove and retry once; concurrent removal
    # by another process is harmless.
    _remove_quietly(lock_path)
    return _create_token_cache_lock(lock_path)


def _create_token_cache_lock(lock_path):
    token = binascii.hexlify(os.urandom(16)).decode("ascii")
    content = json.dumps({
        "token": token,
        "pid": os.getpid(),
        "host": socket.gethostname(),
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }).encode("utf-8")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    try:
        fd = os.open(lock_path, flags, 0o600)
    except OSError as e:
        # On Windows a lock file being deleted may briefly report access denied.
        if e.errno == errno.EEXIST or (os.name == "nt" and e.errno == errno.EACCES):
            raise _TokenCacheLockBusy()
        raise
    try:
        _write_all(fd, content)
    except Exception:
        os.close(fd)
        _remove_quietly(lock_path)
        raise
    os.close(fd)
    return _TokenCacheLock(lock_path, token)


def _read_bytes(path):
    with open(path, "rb") as f:
        return f.read()


def _check_still_owned(path, lock, raw):
    """Raise a _TokenCacheSkip unless the lock is still ours and the cache is
    byte-identical to ``raw`` (re-read under the lock).

    Called right before the rename so a login / logout that ran after the
    re-read (it removes the lock without waiting) is not overwritten or
    undone.
    """
    if not lock.is_held():
        raise _TokenCacheChanged()
    try:
        now = _read_bytes(path)
    except (IOError, OSError) as e:
        if e.errno == errno.ENOENT:
            raise _TokenCacheGone()
        raise
    if now != raw:
        raise _TokenCacheChanged()


def _skip_json_whitespace(text, idx):
    n = len(text)
    while idx < n and text[idx] in _JSON_WHITESPACE:
        idx += 1
    return idx


def _split_json_object(text):
    """Split a JSON object into an ordered mapping of key -> raw value text.

    Values are kept verbatim (large integers, number formatting and nested
    objects are never round-tripped through Python types).
    """
    decoder = json.JSONDecoder()
    n = len(text)
    i = _skip_json_whitespace(text, 0)
    if i >= n or text[i] != "{":
        raise ValueError("token cache is not a JSON object")
    result = OrderedDict()
    i = _skip_json_whitespace(text, i + 1)
    if i < n and text[i] == "}":
        end = i + 1
    else:
        while True:
            if i >= n or text[i] != '"':
                raise ValueError("invalid JSON object key at offset {}".format(i))
            key, i = decoder.raw_decode(text, i)
            i = _skip_json_whitespace(text, i)
            if i >= n or text[i] != ":":
                raise ValueError("expected ':' at offset {}".format(i))
            i = _skip_json_whitespace(text, i + 1)
            _, value_end = decoder.raw_decode(text, i)
            result.pop(key, None)
            result[key] = text[i:value_end]
            i = _skip_json_whitespace(text, value_end)
            if i < n and text[i] == ",":
                i = _skip_json_whitespace(text, i + 1)
                continue
            if i < n and text[i] == "}":
                end = i + 1
                break
            raise ValueError("expected ',' or '}}' at offset {}".format(i))
    if _skip_json_whitespace(text, end) != n:
        raise ValueError("extra data after JSON object")
    return result


def _format_json_object(obj):
    if not obj:
        return u"{}\n"
    lines = [u"  {}: {}".format(json.dumps(k), v) for k, v in obj.items()]
    return u"{\n" + u",\n".join(lines) + u"\n}\n"


def _json_value_equal(a, b):
    """Compare two raw JSON values semantically (ignoring whitespace)."""
    if a is None or b is None:
        return a is None and b is None
    try:
        return _canonical_json(a) == _canonical_json(b)
    except ValueError:
        return a == b


def _canonical_json(raw):
    return json.dumps(json.loads(raw), sort_keys=True, separators=(",", ":"))


def _commit_token_cache_refresh(path, baseline, baseline_keys, patch):
    """Write refreshed fields back to the token cache while holding its lock.

    ``baseline`` / ``patch`` map keys to raw JSON value text. Raises
    _TokenCacheChanged if any baseline key changed on disk, _TokenCacheGone if
    the cache no longer exists and _TokenCacheLockBusy if another process
    holds the lock.
    """
    lock = _acquire_token_cache_lock(path)
    try:
        try:
            raw = _read_bytes(path)
        except (IOError, OSError) as e:
            if e.errno == errno.ENOENT:
                raise _TokenCacheGone()
            raise
        current = _split_json_object(raw.decode("utf-8"))
        for key in baseline_keys:
            if not _json_value_equal(baseline.get(key), current.get(key)):
                raise _TokenCacheChanged()
        for key, value in patch.items():
            current[key] = value
        _write_file_atomic(path, _format_json_object(current).encode("utf-8"),
                           before_replace=lambda: _check_still_owned(path, lock, raw))
    finally:
        lock.release()


def _persist_refreshed_token(path, baseline, baseline_keys, patch, provider_name):
    """Persist a refreshed token; returns (persisted, persist_error).

    Lock busy, cache deleted or updated by another process is not an error.
    Any other failure is returned as persist_error and never raised, so the
    already obtained credentials stay usable.
    """
    try:
        _commit_token_cache_refresh(path, baseline, baseline_keys, patch)
        return True, None
    except _TokenCacheSkip:
        return False, None
    except Exception as e:
        return False, RuntimeError(
            "{}: refreshed token could not be saved to '{}': {}".format(provider_name, path, e)
        )


def _write_all(fd, data):
    view = memoryview(data)
    while view:
        written = os.write(fd, view)
        view = view[written:]


def _write_file_atomic(path, data, before_replace=None):
    """Replace ``path`` with ``data`` via a temp file in the same directory and
    rename, with permission 0600. The target is never removed first.

    ``before_replace`` runs right before the rename; if it raises, the temp
    file is removed and the target is left untouched."""
    directory = os.path.dirname(path) or "."
    fd, tmp_path = tempfile.mkstemp(
        dir=directory, prefix="." + os.path.basename(path) + ".tmp-"
    )
    done = False
    try:
        try:
            os.chmod(tmp_path, 0o600)
        except OSError:
            if os.name != "nt":
                raise
        _write_all(fd, data)
        if hasattr(os, "fsync"):
            os.fsync(fd)
        os.close(fd)
        fd = None
        if before_replace is not None:
            before_replace()
        _replace_with_retry(tmp_path, path)
        done = True
    finally:
        if fd is not None:
            os.close(fd)
        if not done:
            _remove_quietly(tmp_path)
    # The rename is in effect; a failed directory sync only affects durability
    # on power loss.
    _sync_dir(directory)


def _replace_with_retry(src, dst):
    """Rename src over dst; on Windows retry briefly when dst is held open."""
    deadline = time.time() + _RENAME_RETRY_WAIT
    while True:
        try:
            _replace_file(src, dst)
            return
        except OSError:
            if os.name != "nt" or time.time() >= deadline:
                raise
        time.sleep(_RETRY_PERIOD)


def _replace_file(src, dst):
    if hasattr(os, "replace"):
        os.replace(src, dst)
    elif os.name != "nt":
        os.rename(src, dst)
    else:
        # Python 2 on Windows: os.rename does not overwrite; use MoveFileExW.
        import ctypes
        movefile_replace_existing = 0x1
        movefile_write_through = 0x8
        if not ctypes.windll.kernel32.MoveFileExW(
                _to_text_path(src), _to_text_path(dst),
                movefile_replace_existing | movefile_write_through):
            raise ctypes.WinError()


def _to_text_path(path):
    if isinstance(path, bytes):
        return path.decode(sys.getfilesystemencoding() or "utf-8")
    return path


def _sync_dir(directory):
    if os.name == "nt":
        return
    try:
        fd = os.open(directory, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def _remove_quietly(path):
    try:
        os.remove(path)
    except OSError:
        pass


def save_token_cache_file(path, data):
    """Write a token cache file (for ve login and similar writers).

    login takes priority: the cache lock is removed first, then the cache file
    is atomically replaced without waiting for other processes. ``data`` must
    be a complete JSON object: a dict, or JSON text as str / bytes. The cache
    directory is created with permission 0700 when missing.
    """
    if isinstance(data, dict):
        text = json.dumps(data, indent=2)
    else:
        text = data.decode("utf-8") if isinstance(data, bytes) else data
        try:
            obj = json.loads(text)
        except ValueError as e:
            raise ValueError("token cache data for '{}' is not valid JSON: {}".format(path, e))
        if not isinstance(obj, dict):
            raise ValueError("token cache data for '{}' is not a JSON object".format(path))
    directory = os.path.dirname(path)
    if directory and not os.path.isdir(directory):
        try:
            os.makedirs(directory, 0o700)
        except OSError as e:
            if e.errno != errno.EEXIST or not os.path.isdir(directory):
                raise
    _remove_quietly(_token_cache_lock_path(path))
    if not isinstance(text, bytes):
        text = text.encode("utf-8")
    _write_file_atomic(path, text)


def remove_token_cache_file(path):
    """Delete a token cache file (for logout).

    logout takes priority: the cache lock is removed first, then the cache file.
    A missing file is treated as success.
    """
    _remove_quietly(_token_cache_lock_path(path))
    try:
        os.remove(path)
    except OSError as e:
        if e.errno != errno.ENOENT:
            raise
