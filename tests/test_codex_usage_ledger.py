"""Codex の1回ごとに共通の使用量台帳へ1行書く。問題文や回答は書かない。"""
import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.ai import providers


def test_each_codex_call_is_recorded_without_the_text(monkeypatch, tmp_path):
    ledger = tmp_path / "usage" / "ledger.jsonl"
    monkeypatch.setenv("CODEX_USAGE_LEDGER", str(ledger))
    monkeypatch.setattr(providers.shutil, "which", lambda name: "codex")
    events = [{"type": "thread.started", "thread_id": "t-1"},
              {"type": "item.completed", "item": {"type": "agent_message", "text": "秘密の回答"}},
              {"type": "turn.completed", "usage": {"input_tokens": 900, "cached_input_tokens": 600,
                                                   "output_tokens": 40, "reasoning_output_tokens": 30}}]

    def answered(cmd, **kwargs):
        assert "--json" in cmd
        Path(cmd[cmd.index("-o") + 1]).write_text("秘密の回答", encoding="utf-8")
        return SimpleNamespace(returncode=0, stdout="\n".join(map(json.dumps, events)), stderr="")

    provider = providers.CodexProvider()
    monkeypatch.setattr(providers.subprocess, "run", answered)
    result = provider.generate("system", [{"role": "user", "content": "秘密の問題"}])
    assert result.text == "秘密の回答"

    monkeypatch.setattr(providers.subprocess, "run", lambda cmd, **kw: SimpleNamespace(
        returncode=1, stdout="", stderr="You've hit your usage limit"))
    with pytest.raises(providers.ProviderError):
        provider.generate("system", [{"role": "user", "content": "x"}])

    def hang(cmd, **kw):
        raise subprocess.TimeoutExpired(cmd, 1)

    monkeypatch.setattr(providers.subprocess, "run", hang)
    with pytest.raises(providers.ProviderError):
        provider.generate_image("絵")

    text = ledger.read_text(encoding="utf-8")
    assert "秘密" not in text
    ok, quota, timeout = [json.loads(line) for line in text.splitlines()]
    model, effort = providers.codex_choice()
    assert (ok["tool"], ok["purpose"], ok["model"], ok["effort"], ok["ok"], ok["thread_id"]) == (
        "study", "generate", model, effort, True, "t-1")
    assert (ok["input_tokens"], ok["cached_input_tokens"], ok["output_tokens"]) == (900, 600, 40)
    assert (quota["ok"], quota["error_kind"]) == (False, "quota")
    assert (timeout["purpose"], timeout["error_kind"]) == ("image", "timeout")


def test_a_broken_ledger_path_does_not_raise(monkeypatch, tmp_path):
    monkeypatch.setenv("CODEX_USAGE_LEDGER", str(tmp_path))  # a directory: the write fails
    providers.record_codex_usage(purpose="generate", model="m", effort="low", stdout="", duration_ms=1,
                                 error_kind=None)
