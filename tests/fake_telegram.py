"""A small HTTP server that behaves like the Telegram Bot API, so the real client code is tested."""
import json
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TOKEN = "123456:fake-token-for-tests-0123456789abcdef"
BOT_FLAGS = (
    "can_join_groups", "can_read_all_group_messages", "supports_guest_queries", "supports_inline_queries",
    "needs_inline_query_location", "can_connect_to_business", "has_main_web_app", "has_topics_enabled",
    "allows_users_to_create_topics", "has_topic_sidebar", "can_manage_bots", "supports_join_request_queries",
)


class FakeTelegram:
    def __init__(self):
        self.calls, self.updates, self.files, self.fail = [], [], {}, {}
        self.update_id = 0
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                self.handle_call(body)

            def do_GET(self):
                m = re.fullmatch(r"/file/bot([^/]+)/(.+)", self.path)
                if m and m[2] in outer.files:
                    self.answer(200, outer.files[m[2]], "application/octet-stream")
                else:
                    self.handle_call(b"")

            def answer(self, status, data, kind="application/json"):
                data = data if isinstance(data, bytes) else json.dumps(data).encode()
                self.send_response(status)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def handle_call(self, body):
                m = re.fullmatch(r"/bot([^/]+)/(\w+)", self.path)
                params = self.params(body)
                if m is None or m[1] != TOKEN:
                    return self.answer(401, {"ok": False, "error_code": 401, "description": "Unauthorized"})
                method = m[2]
                if method != "getUpdates":
                    outer.calls.append((method, params))
                if method in outer.fail:
                    code = outer.fail[method]
                    return self.answer(code, {"ok": False, "error_code": code, "description": "test"})
                self.answer(200, {"ok": True, "result": outer.result(method, params)})

            def params(self, body):
                kind = self.headers.get("Content-Type", "")
                if "json" in kind:
                    return json.loads(body)
                if "multipart" in kind:
                    from email import message_from_bytes

                    msg = message_from_bytes(f"Content-Type: {kind}\r\n\r\n".encode() + body)
                    return {p.get_param("name", header="content-disposition"): p.get_payload(decode=True).decode()
                            for p in msg.get_payload()}
                from urllib.parse import parse_qsl

                return dict(parse_qsl(body.decode()))

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def result(self, method, params):
        if method == "getMe":
            return {"id": 123456, "is_bot": True, "first_name": "Sinov", "username": "sinov_bot",
                    **dict.fromkeys(BOT_FLAGS, False)}
        if method == "getUpdates":
            offset, deadline = int(params.get("offset") or 0), time.time() + 1
            while time.time() < deadline:
                waiting = [u for u in self.updates if u["update_id"] >= offset]
                if waiting:
                    return waiting
                time.sleep(0.02)
            return []
        if method == "sendMessage":
            return {"message_id": len(self.calls), "date": 1, "chat": {"id": int(params["chat_id"]), "type": "private"},
                    "text": params["text"]}
        if method == "getFile":
            return {"file_id": params["file_id"], "file_unique_id": "u", "file_path": f"photos/{params['file_id']}"}
        return True

    # --- what a person does -----------------------------------------------------------------------------------
    def message(self, chat, **content):
        self.update_id += 1
        update = {"update_id": self.update_id, "message": {
            "message_id": self.update_id, "date": 1, "chat": {"id": chat, "type": "private"},
            "from": {"id": chat, "is_bot": False, "first_name": "Lola"}, **content}}
        self.updates.append(update)
        return update

    def press(self, chat, data):
        self.update_id += 1
        self.updates.append({"update_id": self.update_id, "callback_query": {
            "id": str(self.update_id), "from": {"id": chat, "is_bot": False, "first_name": "Lola"},
            "chat_instance": "1", "data": data, "message": {
                "message_id": 1, "date": 1, "chat": {"id": chat, "type": "private"}, "text": "x"}}})

    def photo(self, chat, name, data):
        self.files[f"photos/{name}"] = data
        return self.message(chat, photo=[{"file_id": name, "file_unique_id": name, "width": 9, "height": 9,
                                          "file_size": len(data)}])

    def sent(self, chat=None):
        return [p for m, p in self.calls if m == "sendMessage" and chat in (None, int(p["chat_id"]))]

    def close(self):
        self.server.shutdown()
        self.server.server_close()
