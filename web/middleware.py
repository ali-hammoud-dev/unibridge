from django.db import OperationalError
from django.shortcuts import render
from pymongo.errors import ConnectionFailure

from sync.mappings import DatabasesNotReady


class DatabaseProblemMiddleware:
    """Show a helpful page when the databases are stopped or not prepared."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_exception(self, request, exception):
        not_ready = isinstance(exception, DatabasesNotReady)
        stopped = isinstance(exception, (ConnectionFailure, OperationalError)) or isinstance(
            exception.__cause__, ConnectionFailure
        )
        if not_ready or stopped:
            return render(request, "web/database_problem.html", {"not_ready": not_ready}, status=503)
        return None
