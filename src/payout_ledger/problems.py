"""Errors that a caller can do something about."""


class Problem(Exception):
    status = 422

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail


class NotFound(Problem):
    status = 404


class Conflict(Problem):
    status = 409
