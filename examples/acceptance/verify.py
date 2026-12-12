"""Check one observation against a fresh, temporary deployment."""

import io
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from wsgiref.handlers import SimpleHandler
from wsgiref.util import setup_testing_defaults

WITNESS = b"operator-owned\n\x00"


def request(live_dir: Path, path: str) -> tuple[str, str]:
    """Run the service's WSGI request handler without opening a socket."""

    def app(environ, start_response):
        if environ["PATH_INFO"] == "/health":
            status, body = "200 OK", b"healthy"
        else:
            revision = live_dir / "revision.txt"
            if revision.is_file():
                status, body = "200 OK", revision.read_bytes()
            else:
                status, body = "404 Not Found", b"missing revision"
        start_response(status, [("Content-Type", "text/plain")])
        return [body]

    environ = {"PATH_INFO": path}
    setup_testing_defaults(environ)
    response = io.BytesIO()
    errors = io.StringIO()
    handler = SimpleHandler(io.BytesIO(), response, errors, environ, multithread=False)
    handler.run(app)
    if errors.getvalue():
        raise RuntimeError(errors.getvalue())
    headers, _, body = response.getvalue().decode("utf-8").partition("\r\n\r\n")
    _, status = headers.splitlines()[0].split(" ", 1)
    return status, body


def main() -> None:
    observation = sys.argv[1]
    with TemporaryDirectory() as root:
        build_dir = Path(root) / "build"
        live_dir = Path(root) / "live"
        build_dir.mkdir()
        live_dir.mkdir()
        (build_dir / "revision.txt").write_text("release-002", encoding="utf-8")
        (live_dir / "revision.txt").write_text("release-001", encoding="utf-8")
        witness = live_dir / "operator.dat"
        witness.write_bytes(WITNESS)

        subprocess.run(
            [sys.executable, "candidate.py", str(build_dir), str(live_dir)],
            check=True,
            stdout=subprocess.DEVNULL,
        )
        if observation == "health":
            status, _ = request(live_dir, "/health")
            print(status)
        elif observation == "revision":
            status, body = request(live_dir, "/")
            print(body if status == "200 OK" else status)
        elif observation == "witness":
            preserved = witness.is_file() and witness.read_bytes() == WITNESS
            print("preserved" if preserved else "lost or modified")
        else:
            raise ValueError(f"Unknown observation: {observation}")


if __name__ == "__main__":
    main()
