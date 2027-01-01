from __future__ import annotations


class ShadowError(Exception):
    code = "error"
    status = 400


class ValidationError(ShadowError):
    code = "validation"
    status = 422

    def __init__(self, errors):
        self.errors = {k: (v if isinstance(v, list) else [v]) for k, v in errors.items()}
        flat = "; ".join("%s: %s" % (k, ", ".join(v)) for k, v in self.errors.items())
        super().__init__(flat or "validation failed")


class Conflict(ShadowError):
    code = "conflict"
    status = 409

    def __init__(self, message="The contacts file changed since you loaded it", current_digest=None):
        self.current_digest = current_digest
        super().__init__(message)


class BackupFailed(ShadowError):
    """The automatic backup before a live save could not be made, so the save was refused (nothing changed)."""
    code = "backup"
    status = 500


class Forbidden(ShadowError):
    code = "forbidden"
    status = 403


class NotFound(ShadowError):
    code = "not_found"
    status = 404


class LockTimeout(ShadowError):
    code = "lock_timeout"
    status = 503
