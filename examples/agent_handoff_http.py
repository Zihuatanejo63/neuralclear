"""Two independent agent servers/processes collaborating over V0.6 HTTP transport.

Demonstrates:
- Agent descriptor discovery (/.well-known/neuralclear/handoff.json)
- Explicit profile/version/capability negotiation (neuralclear-handoff-v1 @ 0.6)
- Code-enforced ContextPolicy (private 'internal' note never leaves editor)
- Content-addressed SHA-256 ArtifactRef transfer instead of inline large blobs
- Bilateral natural-language question, context update, delivery, review, and accept
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import secrets
import signal
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from examples.agent_handoff import DECISION, PROJECT, SHARED, collaborate_channel, generate
from neuralclear.handoff_transport import (
    ArtifactStore,
    ContextPolicy,
    HTTPHandoffClient,
    HTTPHandoffServer,
    RemotePeerConfig,
    ServerSessionView,
)

HANDBOOK_TEXT = (
    "# 星港工作坊筹备手册（节选）\n"
    + ("本手册供协作拟定学员通知参考。默认草稿场地记录为 B12，正式发布前必须向发起人核实最新场地与携带物品。\n" * 40)
).encode("utf-8")


def build_writer_turn_handler(model: str):
    asked_sessions: set[str] = set()

    def handle_turn(
        view: ServerSessionView, msg: dict[str, object]
    ) -> tuple[str, str, dict[str, str] | None] | None:
        handbook_excerpt = ""
        if "artifact.handbook" in view.artifact_refs:
            verified_bytes = view.read_artifact("artifact.handbook")
            handbook_excerpt = verified_bytes.decode("utf-8").splitlines()[0]

        visible_facts = {
            k: v for k, v in view.context.items() if not k.startswith("artifact.")
        }
        if msg["kind"] == "handoff" and view.session not in asked_sessions:
            asked_sessions.add(view.session)
            brief = (
                f"{msg['text']}\n"
                f"{json.dumps(visible_facts, ensure_ascii=False)}\n"
                f"附件摘要：{handbook_excerpt}"
            )
            question = generate(
                model,
                "你是文案编辑。根据委托判断需要核实哪些信息，用一句自然的中文向委托人提问。仅输出问题。\n"
                + brief,
            )
            return ("question", question, None)

        brief = (
            f"{msg['text']}\n"
            f"最新资料：{json.dumps(visible_facts, ensure_ascii=False)}\n"
            f"附件摘要：{handbook_excerpt}"
        )
        draft = generate(
            model,
            "根据交接记录完成委托，后续决定优先。只交付最终通知，原样保留活动名、时间及最新要求。\n"
            + brief,
        )
        return ("deliver", draft, None)

    return handle_turn


def run_responder_server(args: argparse.Namespace) -> None:
    editor_to_writer_token = os.environ["NC_EDITOR_TO_WRITER_TOKEN"]
    writer_to_editor_token = os.environ.get("NC_WRITER_TO_EDITOR_TOKEN", "")
    remote_peers = {}
    if args.peer_endpoint and writer_to_editor_token:
        remote_peers["editor"] = RemotePeerConfig(
            endpoint=args.peer_endpoint,
            bearer_token=writer_to_editor_token,
        )
    server = HTTPHandoffServer(
        "writer",
        peer_credentials={"editor": editor_to_writer_token},
        turn_handler=build_writer_turn_handler(args.writer),
        host=args.host,
        port=args.port,
        remote_peers=remote_peers,
    )
    stop = False

    def _handle_sig(_signum: int, _frame: object) -> None:
        nonlocal stop
        stop = True

    signal.signal(signal.SIGTERM, _handle_sig)
    signal.signal(signal.SIGINT, _handle_sig)
    server.start_in_background()
    print(json.dumps({"ready": True, "base_url": server.base_url, "endpoint": server.endpoint}), flush=True)
    try:
        while not stop:
            time.sleep(0.05)
    finally:
        server.close()


def run_initiator(
    editor_model: str,
    writer_url: str,
    *,
    editor_to_writer_token: str,
    editor_server: HTTPHandoffServer | None = None,
) -> str:
    policy = ContextPolicy(
        allowed_keys={"writer": ("event", "time", "room", "change", "artifact.handbook")},
        allowed_artifacts={"writer": ("handbook",)},
    )
    store = (
        editor_server.artifact_store
        if editor_server is not None
        else ArtifactStore()
    )
    handbook_ref = store.register("handbook", HANDBOOK_TEXT, media_type="text/markdown")

    client = HTTPHandoffClient(
        "editor",
        writer_url,
        bearer_token=editor_to_writer_token,
        capabilities=("turn.jsonl", "context.explicit", "artifact.sha256"),
        modalities=("text/plain", "text/markdown"),
        context_policy=policy,
        artifact_store=store,
        local_artifact_server=editor_server,
    )
    descriptor = client.discover()
    if descriptor["authentication"]["public_identity_verified"] is not False:
        raise RuntimeError("unexpected public identity verification claim")
    channel = client.connect(expected_peer_id="writer")

    source_record = dict(PROJECT)
    source_record["artifact.handbook"] = handbook_ref.to_context_value()
    shared_keys = tuple(SHARED) + ("artifact.handbook",)

    # Delegate through collaborate_channel with handbook digest included in initial projection.
    goal = generate(
        editor_model,
        "用一句中文委托同事为学员写一条90字以内的活动通知，请同事先向你核实最新安排。只输出委托语。",
    )
    initial_ctx = policy.project("writer", source_record, shared_keys)
    channel.send("handoff", goal, context=initial_ctx)
    print("editor:", goal, flush=True)

    msg = channel.receive()
    print("writer:", msg["text"], flush=True)
    if msg["kind"] != "question":
        if msg["kind"] != "cancel":
            channel.send("cancel", "请先核实最新安排。")
        raise RuntimeError("required clarification missing")

    answer = generate(
        editor_model,
        "用一句中文根据最新决定回答同事。只输出答复。\n" + msg["text"] + "\n" + DECISION["change"],
    )
    channel.send("answer", answer, context=DECISION)
    print("editor:", answer, flush=True)

    from examples.agent_handoff import issues

    msg = channel.receive()
    print("writer:", msg["text"], flush=True)
    for attempt in range(2):
        if msg["kind"] != "deliver":
            if msg["kind"] != "cancel":
                channel.send("cancel", "超出本次交接范围。")
            raise RuntimeError("expected delivery")
        errs = issues(msg["text"])
        if not errs:
            ack = "已核对活动名、时间、新地点、携带要求和字数，文案验收通过。"
            channel.send("accept", ack)
            print("editor:", ack, flush=True)
            return str(msg["text"])
        if attempt == 0:
            rev = "请修改：" + "；".join(errs)
            channel.send("revise", rev, context=DECISION)
            print("editor:", rev, flush=True)
            msg = channel.receive()
            print("writer:", msg["text"], flush=True)

    channel.send("cancel", "未满足验收条件，不发布。")
    raise RuntimeError("draft rejected")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--role", choices=("two-process", "responder", "initiator"), default="two-process")
    parser.add_argument("--editor", default="18864:qwen3-4b")
    parser.add_argument("--writer", default="18865:other-model")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--peer-endpoint", default="")
    parser.add_argument("--writer-url", default="")
    args = parser.parse_args()

    if args.role == "responder":
        run_responder_server(args)
        return

    if args.role == "initiator":
        token = os.environ["NC_EDITOR_TO_WRITER_TOKEN"]
        run_initiator(args.editor, args.writer_url, editor_to_writer_token=token)
        return

    if args.editor.split(":", 1)[-1] == args.writer.split(":", 1)[-1]:
        parser.error("choose different model names")

    editor_to_writer_token = secrets.token_hex(16)
    writer_to_editor_token = secrets.token_hex(16)

    editor_policy = ContextPolicy(
        allowed_keys={"writer": ("event", "time", "room", "change", "artifact.handbook")},
        allowed_artifacts={"writer": ("handbook",)},
    )
    with HTTPHandoffServer(
        "editor",
        peer_credentials={"writer": writer_to_editor_token},
        context_policy=editor_policy,
        host="127.0.0.1",
        port=0,
    ) as editor_server:
        env = dict(os.environ)
        env["NC_EDITOR_TO_WRITER_TOKEN"] = editor_to_writer_token
        env["NC_WRITER_TO_EDITOR_TOKEN"] = writer_to_editor_token
        proc = subprocess.Popen(
            [
                sys.executable,
                "-B",
                __file__,
                "--role",
                "responder",
                "--writer",
                args.writer,
                "--host",
                "127.0.0.1",
                "--port",
                "0",
                "--peer-endpoint",
                editor_server.endpoint,
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
        )
        try:
            assert proc.stdout is not None
            ready_line = proc.stdout.readline()
            if not ready_line:
                err = proc.stderr.read() if proc.stderr else ""
                raise RuntimeError(f"responder failed to start: {err}")
            ready = json.loads(ready_line)
            run_initiator(
                args.editor,
                ready["base_url"],
                editor_to_writer_token=editor_to_writer_token,
                editor_server=editor_server,
            )
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()


if __name__ == "__main__":
    try:
        main()
    except (subprocess.TimeoutExpired, TimeoutError) as exc:
        sys.exit(f"Handoff timed out: {exc}")
    except (RuntimeError, OSError, ValueError) as exc:
        sys.exit(f"Handoff aborted: {exc}")
