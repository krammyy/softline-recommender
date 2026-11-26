from __future__ import annotations

import argparse
import json
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from recommender import DEMO_DATE, DEMO_FILE, MODES, Recommender, load_dataset


WEB_ROOT = Path(__file__).with_name("web")
ASSETS = {
    "/": ("index.html", "text/html"),
    "/app.css": ("app.css", "text/css"),
    "/app.js": ("app.js", "text/javascript"),
}
DEMO_CUSTOMERS = {"demo-b2b": "B2B · Первый заказ", "demo-b2c": "B2C · Первый заказ"}


def make_handler(engine: Recommender) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def send_body(self, status: int, body: bytes, mime: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", f"{mime}; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; base-uri 'none'")
            self.end_headers()
            self.wfile.write(body)

        def send_json(self, status: int, payload: dict) -> None:
            self.send_body(status, json.dumps(payload, ensure_ascii=False).encode(), "application/json")

        def do_GET(self) -> None:
            port = self.server.server_port
            hosts = {f"localhost:{port}", f"127.0.0.1:{port}"}
            if port == 80:
                hosts.update({"localhost", "127.0.0.1"})
            if self.headers.get("Host", "").lower() not in hosts:
                self.send_json(400, {"error": "Используйте локальный адрес сервера."})
                return

            request = urlsplit(self.path)
            if request.path in ASSETS:
                filename, mime = ASSETS[request.path]
                self.send_body(200, (WEB_ROOT / filename).read_bytes(), mime)
            elif request.path == "/health":
                self.send_json(200, {"status": "ok", "demo": engine.dataset.demo, "as_of": engine.at.isoformat()})
            elif request.path == "/api/config":
                scenarios = []
                if engine.dataset.demo:
                    scenarios = [
                        {"id": customer, "label": label}
                        for customer, label in DEMO_CUSTOMERS.items() if customer in engine.orders
                    ]
                self.send_json(200, {"demo": engine.dataset.demo, "scenarios": scenarios})
            elif request.path == "/api/recommendations":
                query = parse_qs(request.query)
                customer = query.get("customer", [""])[0].strip()
                mode = query.get("mode", ["hybrid"])[0]
                if not customer or mode not in MODES:
                    self.send_json(400, {"error": "Укажите ID клиента и корректный алгоритм."})
                    return
                try:
                    result = engine.recommend(customer, mode)
                except KeyError:
                    self.send_json(404, {"error": "У клиента нет заказов до выбранной даты."})
                    return
                self.send_json(200, result)
            else:
                self.send_json(404, {"error": "Страница не найдена."})

        def log_message(self, format: str, *args: object) -> None:
            # Query strings can contain customer identifiers.
            pass

    return Handler


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Serve the recommender on this PC.")
    parser.add_argument("--data", type=Path, default=DEMO_FILE)
    parser.add_argument("--as-of", type=date.fromisoformat)
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    dataset = load_dataset(args.data)
    engine = Recommender(dataset, args.as_of or (DEMO_DATE if dataset.demo else date.today()))
    with ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(engine)) as server:
        print(f"http://127.0.0.1:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
