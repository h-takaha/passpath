"""AIの推論経路。既定はローカルLLM（自宅PCのOllamaを dispatcher 経由）で、品質が要る場面だけ
利用者が画面から Codex CLI（ChatGPTアカウントの利用枠を消費）を選ぶ。

どちらも「AI生成」として保存・表示し、公式情報とは区別する。外部APIキーは使わない。
"""
from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import httpx

DISPATCHER = os.environ.get("LOCAL_LLM_DISPATCHER_URL", "http://127.0.0.1:11435")
LOCAL_MODEL = os.environ.get("STUDY_LOCAL_MODEL", "qwen3.5:9b")
LOCAL_MAX_TOKENS = int(os.environ.get("STUDY_LOCAL_MAX_TOKENS", "3072"))
CODEX_TIMEOUT = int(os.environ.get("STUDY_CODEX_TIMEOUT", "420"))
# 画像生成は1枚 2〜10 分かかる（2026-10-05 実測）。余裕を見て20分で打ち切る
CODEX_IMAGE_TIMEOUT = int(os.environ.get("STUDY_CODEX_IMAGE_TIMEOUT", "1200"))
# モデルと推論の深さは study だけ ~/.codex/config.toml の既定から外して固定する
CODEX_MODEL = os.environ.get("STUDY_CODEX_MODEL", "gpt-6-luna")
CODEX_EFFORT = os.environ.get("STUDY_CODEX_EFFORT", "medium")
# 画面で選べるモデルと推論の深さは、Codex CLI が持つ一覧（~/.codex/models_cache.json）から作る
CODEX_HOME = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex"))
# ultra は作業を自動で分担させる深さ。1問の解説には過剰で、利用枠を大きく使うので選ばせない
CODEX_EFFORT_EXCLUDE = {"ultra"}
CODEX_EFFORT_LABELS = {"low": "速い", "medium": "標準", "high": "深い", "xhigh": "より深い", "max": "最大"}


def codex_models() -> list[dict]:
    """Codex で選べるモデルと、それぞれの推論の深さ。一覧を読めないときは既定の1つだけを返す。"""
    try:
        data = json.loads((CODEX_HOME / "models_cache.json").read_text("utf-8"))
        models = [{"id": m["slug"], "label": m.get("display_name") or m["slug"],
                   "efforts": [e["effort"] for e in m.get("supported_reasoning_levels", [])
                               if e["effort"] not in CODEX_EFFORT_EXCLUDE],
                   "default_effort": m.get("default_reasoning_level")}
                  for m in sorted(data.get("models", []), key=lambda m: m.get("priority", 99))
                  if m.get("visibility") == "list"]
        models = [m for m in models if m["efforts"]]
    except (OSError, ValueError, KeyError, TypeError):
        models = []
    if not any(m["id"] == CODEX_MODEL for m in models):
        models.append({"id": CODEX_MODEL, "label": CODEX_MODEL, "efforts": ["low", "medium", "high"],
                       "default_effort": CODEX_EFFORT})
    return models


def codex_choice(model: str | None = None, effort: str | None = None) -> tuple[str, str]:
    """画面から来たモデル・深さを一覧と照らし、使えないものは既定に戻す（任意の文字列を CLI に渡さない）。"""
    models = {m["id"]: m for m in codex_models()}
    m = models.get(model or "") or models[CODEX_MODEL]
    if effort in m["efforts"]:
        return m["id"], effort
    if m["id"] == CODEX_MODEL and CODEX_EFFORT in m["efforts"]:
        return m["id"], CODEX_EFFORT
    return m["id"], m["default_effort"] if m["default_effort"] in m["efforts"] else m["efforts"][0]


@dataclass
class Result:
    text: str
    provider: str
    model: str


class ProviderError(RuntimeError):
    pass


class LocalProvider:
    name = "local"
    label = "ローカルLLM"

    def generate(self, system: str, messages: list[dict], images: list[bytes] | None = None, **_) -> Result:
        msgs = [{"role": "system", "content": system}] + [dict(m) for m in messages]
        if images:
            for m in reversed(msgs):
                if m["role"] == "user":
                    m["images"] = [base64.b64encode(b).decode() for b in images]
                    break
        # 出力の上限: まれに同じ文を繰り返して止まらなくなり、共通の dispatcher を15分ふさいだ（2026-10-05）。
        # 通常の解説は 800〜1500 token なので、その数倍で打ち切る（think は使わないので上限で答えが空になることはない）
        body = {"model": LOCAL_MODEL, "messages": msgs, "stream": False, "think": False,
                "options": {"temperature": 0.3, "num_ctx": 24576, "num_predict": LOCAL_MAX_TOKENS}}
        try:
            r = httpx.post(f"{DISPATCHER}/api/chat", json=body, headers={"X-LLM-Priority": "interactive"}, timeout=900)
            r.raise_for_status()
        except httpx.HTTPError as e:
            raise ProviderError(f"ローカルLLMに接続できません（{DISPATCHER}）: {e}") from e
        data = r.json()
        text = data["message"]["content"].strip()
        if data.get("done_reason") == "length":
            text += "\n\n（長くなりすぎたため、ここで打ち切りました。もう一度質問し直すか「作り直す」を押してください）"
        return Result(text, self.name, LOCAL_MODEL)

    def available(self) -> dict:
        try:
            httpx.get(f"{DISPATCHER}/api/tags", timeout=3).raise_for_status()
            return {"ok": True, "detail": f"{LOCAL_MODEL} via {DISPATCHER}"}
        except httpx.HTTPError as e:
            return {"ok": False, "detail": str(e)}


# agent-ops/codex-usage が読む共通台帳（仕様は agent-ops codex-usage/LEDGER.md）。
# 呼び出し1回につき1行。トークン・model・effort・所要時間だけで、問題文や回答は書かない。
DEFAULT_USAGE_LEDGER = r"C:\lab\data\codex-usage\ledger.jsonl"


def record_codex_usage(*, purpose: str, model: str, effort: str, stdout: str, duration_ms: float,
                       error_kind: str | None) -> None:
    try:
        events = []
        for line in (stdout or "").splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if isinstance(event, dict):
                events.append(event)
        usage = next((e.get("usage") or {} for e in reversed(events) if e.get("type") == "turn.completed"), {})
        thread_id = next((e.get("thread_id") for e in events if e.get("type") == "thread.started"), None)

        def count(key: str) -> int:
            try:
                return int(usage.get(key) or 0)
            except (TypeError, ValueError):
                return 0

        row = {"v": 1, "ts": datetime.now(timezone.utc).isoformat(), "tool": "study", "purpose": purpose,
               "model": model, "model_source": "arg", "effort": effort,
               "input_tokens": count("input_tokens"), "cached_input_tokens": count("cached_input_tokens"),
               "output_tokens": count("output_tokens"), "reasoning_output_tokens": count("reasoning_output_tokens"),
               "duration_ms": round(duration_ms), "ok": error_kind is None, "error_kind": error_kind,
               "trigger": "app", "thread_id": thread_id}
        path = Path(os.environ.get("CODEX_USAGE_LEDGER") or DEFAULT_USAGE_LEDGER)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    except Exception:  # 台帳の失敗で学習を止めない
        pass


def _error_kind(proc) -> str:
    text = f"{proc.stdout or ''} {proc.stderr or ''}".lower()
    return "quota" if any(w in text for w in ("usage limit", "usage_limit", "quota", "rate limit", "429")) else "exit"


class CodexProvider:
    """Codex CLI を非対話で1回呼ぶ。作業ディレクトリは空の一時フォルダ、sandbox は read-only。"""
    name = "codex"
    label = "Codex（高精度・ChatGPT利用枠）"

    def _exe(self) -> str:
        exe = shutil.which("codex")
        if not exe:
            raise ProviderError("codex コマンドが見つかりません")
        return exe

    def generate(self, system: str, messages: list[dict], images: list[bytes] | None = None,
                 codex: dict | None = None) -> Result:
        model, effort = codex_choice(**(codex or {}))
        transcript = []
        for m in messages:
            who = "学習者" if m["role"] == "user" else "家庭教師（あなた）"
            transcript.append(f"### {who}\n{m['content']}")
        prompt = (f"{system}\n\n以下は学習アプリでの会話です。最後の学習者の発言に、家庭教師として回答だけを出力してください。"
                  "ファイル操作やコマンド実行はしないでください。\n\n" + "\n\n".join(transcript))
        with tempfile.TemporaryDirectory(prefix="study-codex-") as tmp:
            out = Path(tmp) / "last.md"
            # 回答は -o のファイルから読む。stdout の JSONL は使用量の記録にだけ使う
            cmd = [self._exe(), "exec", "--skip-git-repo-check", "--ephemeral", "--ignore-rules",
                   "--sandbox", "read-only", "--color", "never", "--json",
                   "-m", model, "-c", f'model_reasoning_effort="{effort}"',
                   "-C", tmp, "-o", str(out), "-"]
            for k, b in enumerate(images or []):
                p = Path(tmp) / f"image{k}.png"
                p.write_bytes(b)
                cmd += ["--image", str(p)]
            started = time.monotonic()
            try:
                proc = subprocess.run(cmd, input=prompt, capture_output=True, text=True, encoding="utf-8",
                                      timeout=CODEX_TIMEOUT)
            except subprocess.TimeoutExpired as e:
                record_codex_usage(purpose="generate", model=model, effort=effort, stdout="",
                                   duration_ms=(time.monotonic() - started) * 1000, error_kind="timeout")
                raise ProviderError(f"Codex が {CODEX_TIMEOUT} 秒で応答しませんでした") from e
            failed = proc.returncode != 0 or not out.exists()
            record_codex_usage(purpose="generate", model=model, effort=effort, stdout=proc.stdout,
                               duration_ms=(time.monotonic() - started) * 1000,
                               error_kind=_error_kind(proc) if failed else None)
            if failed:
                tail = (proc.stderr or "")[-600:]
                raise ProviderError(f"Codex の実行に失敗しました（exit {proc.returncode}）: {tail}")
            return Result(out.read_text("utf-8").strip(), self.name, f"{model} {effort}")

    def generate_image(self, prompt: str, codex: dict | None = None) -> bytes:
        """Codex の画像生成（imagegen）で画像を1枚作り、PNG のバイト列を返す。1枚に 2〜10 分かかる。

        生成した画像は Codex が ~/.codex/generated_images/<thread_id>/ に置く（thread_id は --json の最初のイベント）。
        そのセッションのフォルダから読むので、別の Codex セッションの画像を取り違えない。
        作業フォルダへの保存は頼まない: sandbox の中で書かれたファイルは、親のプロセスから読めないことがある
        （2026-10-05 に Permission denied を確認）。sandbox は read-only で足りる。
        """
        model, effort = codex_choice(**(codex or {}))
        gen_root = CODEX_HOME / "generated_images"
        instruction = ("画像生成ツールで次の画像を1枚だけ生成してください。ファイルの保存・コピーやコマンドの実行はしないでください。"
                       "生成が終わったら「完了」とだけ出力してください。\n\n" + prompt)
        with tempfile.TemporaryDirectory(prefix="study-codex-img-", ignore_cleanup_errors=True) as tmp:
            cmd = [self._exe(), "exec", "--skip-git-repo-check", "--ephemeral", "--ignore-rules",
                   "--sandbox", "read-only", "--color", "never", "--json",
                   "-m", model, "-c", f'model_reasoning_effort="{effort}"', "-C", tmp, "-"]
            started = time.monotonic()
            try:
                proc = subprocess.run(cmd, input=instruction, capture_output=True, text=True, encoding="utf-8",
                                      timeout=CODEX_IMAGE_TIMEOUT)
            except subprocess.TimeoutExpired as e:
                record_codex_usage(purpose="image", model=model, effort=effort, stdout="",
                                   duration_ms=(time.monotonic() - started) * 1000, error_kind="timeout")
                raise ProviderError(f"Codex の画像生成が {CODEX_IMAGE_TIMEOUT} 秒で終わりませんでした") from e
            image_ms = (time.monotonic() - started) * 1000
        thread_id = None
        for line in proc.stdout.splitlines():
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            if ev.get("type") == "thread.started":
                thread_id = ev.get("thread_id")
                break
        folder = gen_root / thread_id if thread_id else None
        pngs = sorted(folder.glob("*.png"), key=lambda p: p.stat().st_mtime) if folder and folder.is_dir() else []
        record_codex_usage(purpose="image", model=model, effort=effort, stdout=proc.stdout, duration_ms=image_ms,
                           error_kind=None if pngs else _error_kind(proc))
        if not pngs:
            tail = (proc.stderr or "")[-400:]
            raise ProviderError(f"Codex が画像を作れませんでした（exit {proc.returncode}, thread {thread_id}）: {tail}")
        for attempt in range(5):  # 書込み直後はロックが残ることがあるので少し待って読み直す
            try:
                return pngs[-1].read_bytes()
            except PermissionError:
                time.sleep(1 + attempt)
        raise ProviderError(f"Codex の画像を読めませんでした: {pngs[-1]}")

    def available(self) -> dict:
        try:
            exe = self._exe()
            r = subprocess.run([exe, "login", "status"], capture_output=True, text=True, timeout=20)
            text = (r.stdout + r.stderr).strip()
            return {"ok": r.returncode == 0 and "Logged in" in text, "detail": text[:120]}
        except (ProviderError, subprocess.SubprocessError, OSError) as e:
            return {"ok": False, "detail": str(e)}


PROVIDERS = {"local": LocalProvider(), "codex": CodexProvider()}


def get_provider(name: str | None):
    return PROVIDERS.get(name or "local") or PROVIDERS["local"]
