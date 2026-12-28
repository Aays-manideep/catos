"""
Errors the services raise. The web layer turns each into an HTTP status with the message,
so services never import FastAPI and can be tested on their own.
"""


class AppError(Exception):
    status = 400

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class BadRequest(AppError):
    status = 400


class Unauthorized(AppError):
    status = 401


class Forbidden(AppError):
    status = 403


class NotFound(AppError):
    status = 404


class Conflict(AppError):
    status = 409


class Unprocessable(AppError):
    status = 422


class UpstreamError(AppError):
    status = 502


class Unavailable(AppError):
    status = 503
