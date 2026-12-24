"""Connects Claude Desktop (or another MCP client) on your computer to ClaimsOS.

Usage: python -m apps.mcp_server.stdio --url http://localhost:8000 --token cos_...
Needs only Python 3.9+; nothing has to be installed. The token can also be given as CLAIMSOS_TOKEN.
"""
import argparse
import json
import os
import sys
import urllib.error
import urllib.request


def forward(url, token, line):
    request = urllib.request.Request(  # noqa: S310
        url, data=line, headers={"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
                                 "Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(request, timeout=60) as response:  # noqa: S310
            return response.read()
    except urllib.error.HTTPError as exc:
        text = {401: "Token noto'g'ri yoki bekor qilingan", 429: "Juda ko'p so'rov"}.get(exc.code, f"Xato {exc.code}")
    except OSError:
        text = f"ClaimsOS bilan bog'lanib bo'lmadi: {url}"
    try:
        message = json.loads(line)
    except ValueError:
        message = None
    if not isinstance(message, dict) or "id" not in message:
        return b""
    return json.dumps({"jsonrpc": "2.0", "id": message["id"], "error": {"code": -32000, "message": text}}).encode()


def main():
    parser = argparse.ArgumentParser(description="ClaimsOS MCP")
    parser.add_argument("--url", default="http://localhost:8000")
    parser.add_argument("--token", default=os.environ.get("CLAIMSOS_TOKEN"))
    args = parser.parse_args()
    if not args.token:
        parser.error("--token yoki CLAIMSOS_TOKEN kerak")
    if not args.url.startswith(("http://", "https://")):
        parser.error("--url http:// yoki https:// bilan boshlanishi kerak")
    url = args.url.rstrip("/") + "/mcp"
    for line in sys.stdin.buffer:
        if line.strip():
            answer = forward(url, args.token, line)
            if answer.strip():
                # the MCP stdio transport is one JSON message per line
                sys.stdout.buffer.write(answer.replace(b"\n", b" ").strip() + b"\n")
                sys.stdout.buffer.flush()


if __name__ == "__main__":
    main()
