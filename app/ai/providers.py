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

    def generate(self, system: str, messages: list[dict], images: list[bytes] | None = None) -> Result:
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


class CodexProvider:
    """Codex CLI を非対話で1回呼ぶ。作業ディレクトリは空の一時フォルダ、sandbox は read-only。"""
    name = "codex"
    label = "Codex（高精度・ChatGPT利用枠）"

    def _exe(self) -> str:
        exe = shutil.which("codex")
        if not exe:
            raise ProviderError("codex コマンドが見つかりません")
        return exe

    def generate(self, system: str, messages: list[dict], images: list[bytes] | None = None) -> Result:
        transcript = []
        for m in messages:
            who = "学習者" if m["role"] == "user" else "家庭教師（あなた）"
            transcript.append(f"### {who}\n{m['content']}")
        prompt = (f"{system}\n\n以下は学習アプリでの会話です。最後の学習者の発言に、家庭教師として回答だけを出力してください。"
                  "ファイル操作やコマンド実行はしないでください。\n\n" + "\n\n".join(transcript))
        with tempfile.TemporaryDirectory(prefix="study-codex-") as tmp:
            out = Path(tmp) / "last.md"
            cmd = [self._exe(), "exec", "--skip-git-repo-check", "--ephemeral", "--ignore-rules",
                   "--sandbox", "read-only", "--color", "never",
                   "-m", CODEX_MODEL, "-c", f'model_reasoning_effort="{CODEX_EFFORT}"',
                   "-C", tmp, "-o", str(out), "-"]
            for k, b in enumerate(images or []):
                p = Path(tmp) / f"image{k}.png"
                p.write_bytes(b)
                cmd += ["--image", str(p)]
            try:
                proc = subprocess.run(cmd, input=prompt, capture_output=True, text=True, encoding="utf-8",
                                      timeout=CODEX_TIMEOUT)
            except subprocess.TimeoutExpired as e:
                raise ProviderError(f"Codex が {CODEX_TIMEOUT} 秒で応答しませんでした") from e
            if proc.returncode != 0 or not out.exists():
                tail = (proc.stderr or proc.stdout or "")[-600:]
                raise ProviderError(f"Codex の実行に失敗しました（exit {proc.returncode}）: {tail}")
            return Result(out.read_text("utf-8").strip(), self.name, CODEX_MODEL)

    def generate_image(self, prompt: str) -> bytes:
        """Codex の画像生成（imagegen）で画像を1枚作り、PNG のバイト列を返す。1枚に 2〜10 分かかる。

        生成した画像は Codex が ~/.codex/generated_images/<thread_id>/ に置く（thread_id は --json の最初のイベント）。
        そのセッションのフォルダから読むので、別の Codex セッションの画像を取り違えない。
        作業フォルダへの保存は頼まない: sandbox の中で書かれたファイルは、親のプロセスから読めないことがある
        （2026-10-05 に Permission denied を確認）。sandbox は read-only で足りる。
        """
        gen_root = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex")) / "generated_images"
        instruction = ("画像生成ツールで次の画像を1枚だけ生成してください。ファイルの保存・コピーやコマンドの実行はしないでください。"
                       "生成が終わったら「完了」とだけ出力してください。\n\n" + prompt)
        with tempfile.TemporaryDirectory(prefix="study-codex-img-", ignore_cleanup_errors=True) as tmp:
            cmd = [self._exe(), "exec", "--skip-git-repo-check", "--ephemeral", "--ignore-rules",
                   "--sandbox", "read-only", "--color", "never", "--json", "-C", tmp, "-"]
            try:
                proc = subprocess.run(cmd, input=instruction, capture_output=True, text=True, encoding="utf-8",
                                      timeout=CODEX_IMAGE_TIMEOUT)
            except subprocess.TimeoutExpired as e:
                raise ProviderError(f"Codex の画像生成が {CODEX_IMAGE_TIMEOUT} 秒で終わりませんでした") from e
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
