"""Exercise the operator HTTP handlers and real C++ workers without a network listener."""
import io
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "console"))
from server import Broker, handler, page, public_origin


class Stream:
    def __init__(self, packet):
        self.packet = packet
        self.output = bytearray()

    def makefile(self, *args):
        return io.BytesIO(self.packet)

    def sendall(self, data):
        self.output.extend(data)


def check():
    with tempfile.TemporaryDirectory() as folder:
        broker = Broker(Path(folder) / "broker.db", "Alice", demo=True)
        broker.seed()
        serve = handler(broker, "test-session")
        authority = "127.0.0.1:12345"

        def request(method, path, data=None, token="test-session", origin=None, host=authority,
                    extra_headers=()):
            body = b"" if data is None else json.dumps(data).encode()
            headers = [f"{method} {path} HTTP/1.0", f"Host: {host}", f"X-Console-Token: {token}",
                       f"Origin: {origin or 'http://' + authority}", f"Content-Length: {len(body)}"]
            stream = Stream(("\r\n".join([*headers, *extra_headers]) + "\r\n\r\n").encode() + body)
            serve(stream, ("127.0.0.1", 54321), SimpleNamespace(server_port=12345))
            meta, result = bytes(stream.output).split(b"\r\n\r\n", 1)
            status = int(meta.split()[1])
            return status, result.decode()

        def action(command, expected=200, **args):
            status, payload = request("POST", "/api/action", dict(action=command, **args))
            assert status == expected, (status, payload)
            return json.loads(payload)

        def snapshot():
            status, data = request("GET", "/api/state")
            assert status == 200
            return json.loads(data)

        assert request("GET", "/api/state", token="")[0] == 403
        assert request("GET", "/api/state", host="invalid.local")[0] == 403
        assert request("POST", "/api/action", {}, origin="https://invalid.local")[0] == 403
        assert request("POST", "/api/action", {}, token="missing")[0] == 403
        assert request("GET", "/api/state", extra_headers=("X-Console-Token: other",))[0] == 403
        assert request("POST", "/api/action", {}, extra_headers=("Content-Length: 2",))[0] == 400
        assert request("POST", "/api/action", [], extra_headers=("Transfer-Encoding: chunked",))[0] == 400
        assert request("POST", "/api/action", [1])[0] == 400
        assert action("result", id=True, expected=400)["error"] == "Invalid lease ID."
        assert action("result", id=2**64, expected=400)["error"] == "Invalid lease ID."
        html = request("GET", "/")[1]
        assert "/* APP */" not in html and "Content-Security-Policy" in html
        state = snapshot()
        assert sorted(p["used"] for p in state["pools"]) == [1, 2, 3]
        assert len([a for a in state["atoms"] if a["lease"]]) == 4
        assert "h" not in state["jobs"][0]
        assert action("cancel", expected=400, id=3)["error"].endswith("permission denied")
        assert action("result", id=1)["message"] == "result 70"
        assert action("withdraw", id=5)["message"] == "cancelled 5"
        grant = dict(task="demo-ui", sponsor="u.Alice", selector="any@east-cores", key="ui-test")
        reply = action("submit", **grant)["message"]
        assert reply == "active 6" and action("submit", **grant)["message"] == reply
        assert action("dot", id=6, x="1,2,3,4", y="5,6,7,8")["message"] == "accepted 6"
        broker.poll_demo()
        assert action("seal", id=6)["message"] == "closing 6"
        assert any(a["lease"] == 6 for a in snapshot()["atoms"])
        broker.poll_demo()
        assert action("result", id=6)["message"] == "result 70"
        assert not any(a["lease"] == 6 for a in snapshot()["atoms"])
        # A request referring to an older attempt must never withdraw its replacement.
        retry = action("submit", key="new-attempt", sponsor="g.Lab", task="vector-aggregate",
                       selector="@lab-pair")
        assert retry["message"] == "queued 7"
        assert action("withdraw", expected=400, id=5)["error"].endswith("newer attempt")
        assert next(j for j in snapshot()["jobs"] if j["id"] == 7)["phase"] == "queued"
        assert request("GET", "/unknown")[0] == 404
        assert "const snapshot = {" in page(state)
        origin = public_origin("https://BROKER.example.org:443/")
        assert origin == "https://broker.example.org"
        serve = handler(broker, "test-session", origin)
        public_host = "broker.example.org"
        assert request("GET", "/api/state", host=public_host)[0] == 200
        assert request("GET", "/api/state", host=public_host, token="")[0] == 403
        assert request("GET", "/api/state")[0] == 403
        args = dict(action="result", id=6)
        assert request("POST", "/api/action", args, host=public_host)[0] == 403
        status, payload = request("POST", "/api/action", args, host=public_host, origin=origin)
        assert status == 200 and json.loads(payload)["message"] == "result 70"
        print("PASS broker-hosted HTTPS origin, authenticated state and real job result")
        print("PASS console session, capacity accounting, access rights, retries, execution, publication and stale withdrawal")


if __name__ == "__main__":
    check()
