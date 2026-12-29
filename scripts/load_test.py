"""How many visitors can one server serve at the same time? It costs nothing: a fake model server answers in place of OpenAI.

    PYTHONPATH=. uv run python scripts/load_test.py       # the levels below, about one minute
    PYTHONPATH=. uv run python scripts/load_test.py --visitors 36 --seconds 20

The server is the real one, in its own process, with the demo shop. Each visitor asks a question, waits for the answer and asks
again. During this, one more person opens the page 5 times in a second.
"""
import argparse
import asyncio
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

from demo.make_demo import make
from sqlagent.web.public import MAX_PARALLEL

ROLES = 9
MODEL_SECONDS = 1.0  # for one reply; a real question has about 4 replies
QUERY = """SELECT p.category, SUM(i.quantity * i.unit_price) AS revenue FROM order_items AS i
JOIN orders AS o ON o.order_id = i.order_id JOIN products AS p ON p.product_id = i.product_id
WHERE o.status <> 'X' GROUP BY p.category ORDER BY revenue DESC"""
TOOLS = [[("describe_table", {"table": t}) for t in ("orders", "order_items", "products")],
         [("column_values", {"table": "products", "column": "category", "search": "shoe"})], [("run_sql", {"query": QUERY})]]


async def model(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    """The API of OpenAI, as far as the agent needs it: three replies with tool calls, then the query."""
    try:
        while head := await reader.readuntil(b"\r\n\r\n"):
            length = next(int(line.split(b":")[1]) for line in head.split(b"\r\n") if line.lower().startswith(b"content-length"))
            request = json.loads(await reader.readexactly(length))
            turn = len({i["call_id"].split("-")[0] for i in request["input"] if i.get("type") == "function_call"})
            await asyncio.sleep(MODEL_SECONDS)
            text = f"<sql>{QUERY}</sql><reading>All orders that are not cancelled.</reading>"
            output: list[dict] = [{"type": "message", "id": "m", "role": "assistant", "status": "completed",
                                   "content": [{"type": "output_text", "text": text, "annotations": []}]}]
            if turn < len(TOOLS):
                output = [{"type": "function_call", "id": f"fc-{turn}-{i}", "call_id": f"{turn}-{i}", "name": name, "arguments": json.dumps(args),
                           "status": "completed"} for i, (name, args) in enumerate(TOOLS[turn])]
            body = json.dumps({"id": "x", "object": "response", "created_at": 0, "model": "fake", "status": "completed", "error": None,
                               "parallel_tool_calls": True, "tool_choice": "auto", "tools": [], "output": output,
                               "usage": {"input_tokens": 2000, "output_tokens": 60, "total_tokens": 2060,
                                         "input_tokens_details": {"cached_tokens": 0, "cache_write_tokens": 0},
                                         "output_tokens_details": {"reasoning_tokens": 0}}}).encode()
            writer.write(b"HTTP/1.1 200 OK\r\ncontent-type: application/json\r\ncontent-length: %d\r\n\r\n" % len(body) + body)
            await writer.drain()
    except (asyncio.IncompleteReadError, ConnectionError):
        pass
    finally:
        writer.close()


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def percentile(values: list[float], p: int) -> float:
    return sorted(values)[min(len(values) - 1, len(values) * p // 100)] if values else float("nan")


def cpu_ticks(pid: int) -> int:
    return sum(map(int, Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[11:13]))


async def level(url: str, visitors: int, seconds: float, pid: int) -> dict:
    answers: list[float] = []
    pages: list[float] = []
    refused, failed = 0, 0
    end = time.monotonic() + seconds
    limits = httpx.Limits(max_connections=None)
    cpu = cpu_ticks(pid)
    async with httpx.AsyncClient(base_url=url, timeout=120, limits=limits, trust_env=False) as http:

        async def visitor(i: int) -> None:
            nonlocal refused, failed
            await asyncio.sleep(MODEL_SECONDS * i / visitors)  # people do not all click in the same moment
            while time.monotonic() < end:
                start = time.monotonic()
                try:
                    r = await http.post("/api/ask", json={"session": "shop", "q": "Which category brings the most revenue?"},
                                        auth=(f"role{i % ROLES}", "key"))
                except httpx.HTTPError:
                    failed += 1
                    continue
                if r.status_code == 429:
                    refused += 1
                    await asyncio.sleep(1)
                elif r.status_code == 200 and "event: final" in r.text and '"error"' not in r.text and "Shoes" in r.text:
                    answers.append(time.monotonic() - start)
                else:
                    failed += 1

        async def reader() -> None:
            while time.monotonic() < end:
                start = time.monotonic()
                await http.get("/", auth=("role0", "key"))
                pages.append(time.monotonic() - start)
                await asyncio.sleep(0.2)

        start = time.monotonic()
        await asyncio.gather(reader(), *(visitor(i) for i in range(visitors)))
        took = time.monotonic() - start
    memory = next(int(line.split()[1]) for line in Path(f"/proc/{pid}/status").read_text().splitlines() if line.startswith("VmHWM"))
    wait = MODEL_SECONDS * (len(TOOLS) + 1)
    return {"visitors": visitors, "answers": len(answers), "own_p50": percentile(answers, 50) - wait, "own_p95": percentile(answers, 95) - wait,
            "page_p95": percentile(pages, 95), "refused": refused, "failed": failed,
            "cpu": (cpu_ticks(pid) - cpu) / os.sysconf("SC_CLK_TCK") / took, "memory_mb": memory / 1024}


async def run(levels: list[int], seconds: float, per_role: int) -> list[dict]:
    fake = await asyncio.start_server(model, "127.0.0.1", 0, limit=2**22, backlog=512)
    with tempfile.TemporaryDirectory() as folder:
        make(Path(folder) / "shop.sqlite")
        role = {"key": "$LOAD_KEY", "usd_per_day": 1000, "questions_per_minute": 100_000,
                "databases": {"shop": {"url": f"sqlite:///{folder}/shop.sqlite", "catalog": str(Path("demo/shop.json").resolve())}}}
        config = Path(folder) / "public.json"
        config.write_text(json.dumps({"spending_file": "spending.sqlite", "roles": {f"role{i}": role for i in range(ROLES)}}))
        port = free_port()
        env = os.environ | {"LOAD_KEY": "key", "OPENAI_API_KEY": "fake", "HOST": "127.0.0.1", "PORT": str(port), "NO_PROXY": "127.0.0.1",
                            "OPENAI_BASE_URL": f"http://127.0.0.1:{fake.sockets[0].getsockname()[1]}/v1"}
        server = subprocess.Popen(  # noqa: ASYNC220 - nothing else runs yet
            [sys.executable, "-c", f"from sqlagent.web import main, public; public.MAX_PARALLEL = {per_role}; main()", "--public", str(config)],
                                  env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            url = f"http://127.0.0.1:{port}"
            async with httpx.AsyncClient(trust_env=False) as http:
                for _ in range(100):
                    try:
                        await http.get(url)
                        break
                    except httpx.HTTPError:
                        await asyncio.sleep(0.1)
            rows = []
            print("visitors  answers  server time p50 / p95  page p95  refused  failed  CPU cores  memory")
            for visitors in levels:
                r = await level(url, visitors, seconds, server.pid)
                rows.append(r)
                print(f"{r['visitors']:8}  {r['answers']:7}  {r['own_p50'] * 1000:8.0f} /{r['own_p95'] * 1000:6.0f} ms  {r['page_p95'] * 1000:5.0f} ms"
                      f"  {r['refused']:7}  {r['failed']:6}  {r['cpu']:9.2f}  {r['memory_mb']:3.0f} MB", flush=True)
            return rows
        finally:
            server.terminate()
            server.wait()


def main() -> None:
    p = argparse.ArgumentParser(description="Load test of the public web server with a fake model.")
    p.add_argument("--visitors", type=int, nargs="+", default=[1, 9, 18, 36, 72])
    p.add_argument("--seconds", type=float, default=10, help="time for each level")
    p.add_argument("--per-role", type=int, default=MAX_PARALLEL, help="questions of one role at the same time")
    p.add_argument("--json", type=Path, help="write the rows to this file")
    a = p.parse_args()
    rows = asyncio.run(run(a.visitors, a.seconds, a.per_role))
    if a.json:
        a.json.write_text(json.dumps(rows, indent=1) + "\n")


if __name__ == "__main__":
    main()
