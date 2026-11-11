"""LexITanon - Python client for the REST API of LexITanon (Server edition).

LexITanon pseudonymizes and redacts legal documents (judgments, decisions, pleadings) entirely on your
own server - no cloud. https://lexitanon.com

    from lexitanon import Client

    lx = Client("http://lexitanon-server:8471")
    r = lx.redact_text("Herr Max Mustermann, geboren am 3. Mai 1980, wohnt in Berlin.")
    print(r.redacted)        # Herr [NAME], geboren am [DATUM], wohnt in [ORT].
    lx.redact_file("Urteil.pdf", "Urteil_pseudonymisiert.pdf")
"""
from .client import Client, Job
from .errors import (BadRequest, Busy, ConnectionFailed, FileTooLarge, Forbidden, JobFailed, LexITanonError,
                     LicenceRequired, NoTextLayer, NotFound, NotReady, SessionOnly, Timeout, UnsupportedFile)
from .models import Finding, Group, JobStatus, Result

__version__ = "0.2.0"

__all__ = ["Client", "Job", "Result", "Finding", "Group", "JobStatus", "LexITanonError", "ConnectionFailed",
           "BadRequest", "SessionOnly", "LicenceRequired", "Forbidden", "NotFound", "NotReady", "FileTooLarge",
           "UnsupportedFile", "NoTextLayer", "Busy", "JobFailed", "Timeout", "__version__"]
