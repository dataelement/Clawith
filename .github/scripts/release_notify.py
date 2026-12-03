#!/usr/bin/env python3
"""Validate release notification configuration or send one Feishu text message.

Usage: python3 .github/scripts/release_notify.py {check,success,failure}
Configuration: FEISHU_DEPLOY_WEBHOOK; message metadata: DRONE_TAG,
DRONE_BUILD_LINK, DRONE_COMMIT. No redirects or retries are performed.
"""

import argparse
from http.client import HTTPException
import json
import os
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

TIMEOUT_SECONDS = 10
MAX_RESPONSE_BYTES = 65536


class NotificationError(Exception):
    """A diagnostic safe to print without disclosing webhook credentials."""


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # A redirect must never replay a notification or forward its credentials.
        return None


def validate_webhook(environ):
    webhook = environ.get("FEISHU_DEPLOY_WEBHOOK", "")
    if not webhook.strip():
        raise NotificationError("FEISHU_DEPLOY_WEBHOOK is required and must not be empty")
    try:
        url = urlsplit(webhook)
        valid = (
            url.scheme in ("http", "https")
            and bool(url.hostname)
            and url.username is None
            and url.password is None
            and not url.fragment
            and not any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in webhook)
        )
        # Accessing port validates malformed and out-of-range port numbers.
        port = url.port
        valid = valid and (port is None or port > 0)
        webhook.encode("ascii")
    except (ValueError, UnicodeError):
        valid = False
    if not valid:
        raise NotificationError(
            "FEISHU_DEPLOY_WEBHOOK must be a valid HTTP(S) URL with a host, "
            "without credentials, whitespace, or a fragment"
        )
    return webhook


def build_payload(outcome, environ):
    if outcome not in ("success", "failure"):
        raise ValueError("outcome must be success or failure")
    text = "\n".join((
        f"Clawith release deployment: {outcome}",
        f"Tag: {environ.get('DRONE_TAG') or '(not provided)'}",
        f"Build: {environ.get('DRONE_BUILD_LINK') or '(not provided)'}",
        f"Commit: {environ.get('DRONE_COMMIT') or '(not provided)'}",
    ))
    return json.dumps({"msg_type": "text", "content": {"text": text}}, ensure_ascii=False).encode("utf-8")


def send_notification(webhook, payload):
    try:
        request = Request(webhook, data=payload, headers={"Content-Type": "application/json; charset=utf-8"}, method="POST")
        with build_opener(NoRedirects()).open(request, timeout=TIMEOUT_SECONDS) as response:
            if not 200 <= response.status < 300:
                raise NotificationError("Feishu webhook returned a non-success HTTP status")
            body = response.read(MAX_RESPONSE_BYTES + 1)
    except HTTPError as error:
        # Do not print the exception: its URL/reason/body may contain the secret.
        error.close()
        raise NotificationError(f"Feishu webhook returned HTTP {error.code}; notification was not retried") from None
    except (URLError, OSError, HTTPException, ValueError):
        raise NotificationError("Feishu webhook request failed (network, timeout, or transport error); notification was not retried") from None
    if len(body) > MAX_RESPONSE_BYTES:
        raise NotificationError("Feishu webhook response exceeded the size limit")
    try:
        result = json.loads(body)
    except (ValueError, UnicodeError):
        raise NotificationError("Feishu webhook returned invalid JSON") from None
    if not isinstance(result, dict) or type(result.get("code")) is not int:
        raise NotificationError("Feishu webhook response must contain an integer code")
    if result["code"] != 0:
        # API message fields are untrusted and can echo credentials.
        raise NotificationError(f"Feishu webhook rejected notification (code {result['code']})")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("outcome", choices=("check", "success", "failure"))
    args = parser.parse_args(argv)
    try:
        webhook = validate_webhook(os.environ)
        if args.outcome == "check":
            print("Release notification configuration is valid (no message sent)")
            return 0
        send_notification(webhook, build_payload(args.outcome, os.environ))
    except NotificationError as error:
        print(f"Release notification error: {error}", file=sys.stderr)
        return 1
    print("Release notification accepted by Feishu")
    return 0


if __name__ == "__main__":
    sys.exit(main())
