"""Domain errors that map cleanly to HTTP JSON responses."""
from __future__ import annotations


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, **extra):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.extra = extra

    def to_dict(self) -> dict:
        data = {"error": self.code, "message": self.message}
        data.update(self.extra)
        return data


def bad_request(message: str, code: str = "bad_request", **extra) -> ApiError:
    return ApiError(400, code, message, **extra)


def unauthorized(message: str = "Authentication required", code: str = "unauthorized") -> ApiError:
    return ApiError(401, code, message)


def forbidden(message: str = "You don't have permission to do that", code: str = "forbidden") -> ApiError:
    return ApiError(403, code, message)


def not_found(what: str = "Record", code: str = "not_found") -> ApiError:
    return ApiError(404, code, f"{what} not found")


def conflict(message: str, code: str = "conflict", **extra) -> ApiError:
    return ApiError(409, code, message, **extra)


def unprocessable(message: str, code: str = "unprocessable", **extra) -> ApiError:
    return ApiError(422, code, message, **extra)
