"""論述のある資格の拡張: 実務経験ストック（論述のネタ帳）。STで作り、SA・PM・SM・AU・ESでも使う（経験は資格をまたいで共通）。

登録した経験だけを論述の材料として扱う。AIによる提案は登録済みIDに限定し（ai.service で検証）、
架空の経験を本人の経験として保存する経路は持たない。
"""
from __future__ import annotations

import json

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from ..db import now_iso

EXTENSION_ID = "st_experience"
FIELDS = [
    ("background", "プロジェクトの背景"),
    ("org_issue", "組織の課題（経営・事業上の課題）"),
    ("role", "自分の立場・役割"),
    ("goal", "解決したかったこと"),
    ("options", "検討した選択肢"),
    ("decision", "自分の判断とその理由"),
    ("coordination", "関係者との調整"),
    ("measures", "実施した施策"),
    ("problems", "発生した問題"),
    ("response", "問題への対応"),
    ("result", "結果・成果（できれば数値）"),
    ("reflection", "振り返り・今後の改善"),
]

router = APIRouter(prefix="/api/ext/st_experience")


class Experience(BaseModel):
    title: str
    data: dict[str, str] = {}
    tags: str = ""


def _row(r) -> dict:
    d = dict(r)
    d["data"] = json.loads(d["data"])
    d["filled"] = sum(1 for k, _ in FIELDS if d["data"].get(k, "").strip())
    return d


@router.get("/fields")
def fields():
    return [{"key": k, "label": v} for k, v in FIELDS]


@router.get("")
def list_experiences(request: Request):
    db = request.app.state.db
    return [_row(r) for r in db.q("SELECT * FROM st_experiences ORDER BY updated_at DESC")]


@router.post("")
def create(exp: Experience, request: Request):
    db = request.app.state.db
    if not exp.title.strip():
        raise HTTPException(400, "タイトルを入力してください")
    ts = now_iso()
    data = {k: exp.data.get(k, "") for k, _ in FIELDS}
    with db.tx() as c:
        cur = c.execute("INSERT INTO st_experiences(title, data, tags, created_at, updated_at) VALUES (?,?,?,?,?)",
                        (exp.title.strip(), json.dumps(data, ensure_ascii=False), exp.tags, ts, ts))
    return _row(db.one("SELECT * FROM st_experiences WHERE id=?", (cur.lastrowid,)))


@router.put("/{eid}")
def update(eid: int, exp: Experience, request: Request):
    db = request.app.state.db
    if not db.one("SELECT 1 FROM st_experiences WHERE id=?", (eid,)):
        raise HTTPException(404)
    data = {k: exp.data.get(k, "") for k, _ in FIELDS}
    with db.tx() as c:
        c.execute("UPDATE st_experiences SET title=?, data=?, tags=?, updated_at=? WHERE id=?",
                  (exp.title.strip(), json.dumps(data, ensure_ascii=False), exp.tags, now_iso(), eid))
    return _row(db.one("SELECT * FROM st_experiences WHERE id=?", (eid,)))


@router.delete("/{eid}")
def delete(eid: int, request: Request):
    db = request.app.state.db
    with db.tx() as c:
        c.execute("DELETE FROM st_experiences WHERE id=?", (eid,))
    return {"ok": True}
