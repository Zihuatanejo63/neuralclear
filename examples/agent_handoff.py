"""Two agents on a private pipe. Only the fictional, public workshop brief is exchanged."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys
import urllib.request

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from neuralclear.handoff import Handoff, LIMIT
from neuralclear.handoff_transport import ContextPolicy, HandoffChannel, PipeHandoffTransport

PROJECT = {
    "event": "星港工作坊",
    "time": "周六 14:00",
    "room": "B12",
    "internal": "仅内部：尚未决定下一期场地",
}
SHARED = ("event", "time", "room")
DECISION = {"room": "C08", "change": "地点改为 C08，旧地点不得再提。参加者需自带电脑。"}
REQUIRED = ("星港工作坊", "周六", "14:00", "C08", "自带电脑")
EDITOR_POLICY = ContextPolicy(allowed_keys={"writer": ("event", "time", "room", "change")})


def generate(model, prompt):
    if model.startswith("codex:"):
        command = [
            "codex",
            "exec",
            "--ephemeral",
            "--skip-git-repo-check",
            "--ignore-user-config",
            "--ignore-rules",
            "--sandbox",
            "read-only",
            "--disable",
            "shell_tool",
            "--disable",
            "apps",
            "--disable",
            "plugins",
            "-c",
            'web_search="disabled"',
            "-c",
            'model_reasoning_effort="low"',
            "-m",
            model.split(":", 1)[1],
            "-",
        ]
        result = subprocess.run(
            command, input=prompt, text=True, capture_output=True, cwd="/", timeout=120
        )
        if result.returncode:
            raise RuntimeError("Codex invocation failed; check CLI login and model availability")
        return result.stdout.strip()

    # Local llama.cpp or another loopback Chat Completions server.
    port, name = model.split(":", 1)
    request = urllib.request.Request(
        f"http://127.0.0.1:{int(port)}/v1/chat/completions",
        data=json.dumps(
            {
                "model": name,
                "messages": [{"role": "user", "content": prompt}],
                "temperature": 0,
                "max_tokens": 384,
            }
        ).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
        request, timeout=90
    ) as r:
        reply = json.load(r)
    if reply["model"] != name or reply["choices"][0]["finish_reason"] != "stop":
        raise RuntimeError("unexpected model or incomplete response")
    return reply["choices"][0]["message"]["content"].strip()


def worker(model):
    channel = HandoffChannel(
        Handoff("writer", "editor", initiator=False),
        PipeHandoffTransport(sys.stdin.buffer, sys.stdout.buffer, max_frame_bytes=LIMIT),
    )
    request = channel.receive()
    facts = request["context"].copy()
    brief = request["text"] + "\n" + json.dumps(facts, ensure_ascii=False)
    question = generate(
        model,
        "你是文案编辑。根据委托判断需要核实哪些信息，用一句自然的中文向委托人提问。仅输出问题。\n"
        + brief,
    )
    channel.send("question", question)
    while True:
        response = channel.receive()
        if response["kind"] in ("accept", "cancel"):
            return
        facts.update(response["context"])
        brief = (
            request["text"]
            + "\n"
            + response["text"]
            + "\n最新资料："
            + json.dumps(facts, ensure_ascii=False)
        )
        draft = generate(
            model,
            "根据交接记录完成委托，后续决定优先。只交付最终通知，原样保留活动名、时间及最新要求。\n"
            + brief,
        )
        channel.send("deliver", draft)


def issues(draft):
    errors = [f"缺少 {part}" for part in REQUIRED if part not in draft]
    if "B12" in draft.upper() or len(draft) > 90:
        errors.append("删除旧地点并限制在90字以内")
    return errors


def collaborate_channel(model, channel, *, policy=EDITOR_POLICY, infer=generate):
    def send(kind, text, context=None):
        channel.send(kind, text, context=context)
        print("editor:", text, flush=True)

    def receive():
        msg = channel.receive()
        print("writer:", msg["text"], flush=True)
        return msg

    goal = infer(
        model,
        "用一句中文委托同事为学员写一条90字以内的活动通知，请同事先向你核实最新安排。只输出委托语。",
    )
    initial_context = (
        policy.project("writer", PROJECT, SHARED)
        if policy is not None
        else {key: PROJECT[key] for key in SHARED}
    )
    send("handoff", goal, initial_context)
    msg = receive()
    if msg["kind"] != "question":
        if msg["kind"] != "cancel":
            send("cancel", "请先核实最新安排。")
        raise RuntimeError("required clarification missing")
    answer = infer(
        model,
        "用一句中文根据最新决定回答同事。只输出答复。\n" + msg["text"] + "\n" + DECISION["change"],
    )
    send("answer", answer, DECISION)
    msg = receive()
    for attempt in range(2):
        if msg["kind"] != "deliver":
            if msg["kind"] != "cancel":
                send("cancel", "超出本次交接范围。")
            raise RuntimeError("expected delivery")
        errors = issues(msg["text"])
        if not errors:
            send("accept", "已核对活动名、时间、新地点、携带要求和字数，文案验收通过。")
            return msg["text"]
        if attempt == 0:
            send("revise", "请修改：" + "；".join(errors), DECISION)
            msg = receive()
    send("cancel", "未满足验收条件，不发布。")
    raise RuntimeError("draft rejected")


def collaborate(model, incoming, outgoing, infer=generate):
    channel = HandoffChannel(
        Handoff("editor", "writer", initiator=True),
        PipeHandoffTransport(incoming, outgoing, max_frame_bytes=LIMIT),
        context_policy=EDITOR_POLICY,
    )
    return collaborate_channel(model, channel, policy=EDITOR_POLICY, infer=infer)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--editor", default="18864:qwen3-4b")
    parser.add_argument("--writer", required=True, help="PORT:MODEL or codex:MODEL")
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker:
        return worker(args.writer)
    if args.editor.split(":", 1)[-1] == args.writer.split(":", 1)[-1]:
        parser.error("choose different model names")
    print("editor:", args.editor, "writer:", args.writer, flush=True)
    with subprocess.Popen(
        [sys.executable, "-B", __file__, "--worker", "--writer", args.writer],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    ) as process:
        try:
            collaborate(args.editor, process.stdout, process.stdin)
            if process.wait(timeout=10):
                raise RuntimeError("writer did not acknowledge termination")
        finally:
            if process.poll() is None:
                process.terminate()


if __name__ == "__main__":
    try:
        main()
    except (subprocess.TimeoutExpired, TimeoutError):
        sys.exit("Model timed out. Handoff aborted.")
    except (RuntimeError, OSError, ValueError) as exc:
        sys.exit(f"Handoff aborted: {exc}")
