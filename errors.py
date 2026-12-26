class WorkspaceError(Exception):
    """Base error that maps cleanly to an API response."""

    status = 400

    def __init__(self, message, status=None):
        super().__init__(message)
        self.message = message
        if status is not None:
            self.status = status


class ValidationError(WorkspaceError):
    status = 400


class AuthError(WorkspaceError):
    status = 401


class ForbiddenError(WorkspaceError):
    status = 403


class NotFoundError(WorkspaceError):
    status = 404


class ConflictError(WorkspaceError):
    status = 409


class ConfigurationError(WorkspaceError):
    status = 503
