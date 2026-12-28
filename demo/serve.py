"""Open the demo shop for one person, without a login. The questions go to the real model, at most $0.50 in one day.

    uv run --env-file .env python demo/serve.py     # then open http://127.0.0.1:8000

It is not a server for other people: it listens only on this computer. In GitHub Codespaces, only the owner can open the port.
"""
import base64
import os
import re
import secrets
from functools import cache
from pathlib import Path

import uvicorn
from starlette.middleware.trustedhost import TrustedHostMiddleware

from demo.make_demo import make
from sqlagent.model import LUNA
from sqlagent.web import create_app
from sqlagent.web.public import Public

FOLDER = Path(__file__).parent
DATA = FOLDER.parent / "data" / "demo"  # git ignores it; the spending of today stays there


def demo_app(client_factory, folder: Path):
    folder.mkdir(parents=True, exist_ok=True)
    make(folder / "shop.sqlite")
    (folder / "shop.json").write_text((FOLDER / "shop.json").read_text())
    # one pass: the path of the folder can contain /data/ itself
    text = re.sub("/(config|data)/", lambda _: f"{folder}/", (FOLDER / "public.json").read_text())
    (folder / "public.json").write_text(text)
    key = os.environ["DEMO_KEY"] = secrets.token_hex(16)
    app = create_app(client_factory, Public(folder / "public.json"))
    login = b"Basic " + base64.b64encode(f"demo:{key}".encode())

    async def without_login(scope, receive, send):
        if scope["type"] == "http":
            scope = scope | {"headers": [h for h in scope["headers"] if h[0] != b"authorization"] + [(b"authorization", login)]}
        await app(scope, receive, send)

    # another web page could point its own name at this computer and ask questions
    return TrustedHostMiddleware(without_login, allowed_hosts=["127.0.0.1", "localhost", "*.app.github.dev"])


def main() -> None:
    if not os.environ.get("OPENAI_API_KEY"):
        raise SystemExit("OPENAI_API_KEY is not set. In Codespaces, add it as a Codespaces secret and restart the codespace.")
    uvicorn.run(demo_app(cache(LUNA.client), DATA), host="127.0.0.1", port=8000)


if __name__ == "__main__":
    main()
