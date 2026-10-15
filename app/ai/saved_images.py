"""保存済みの図解を画像の実体まで確認する。古いプロンプト版も再利用する。"""
import json
import os
import re
from pathlib import Path

AI_IMAGES = Path(os.environ.get("STUDY_AI_IMAGES", Path(__file__).resolve().parents[2] / "var" / "ai_images"))
IMAGE_KEYS = ("infographic:image", "infographic_elementary:image")


def image_exists(content: str, image_dir: Path | None = None) -> bool:
    try:
        data = json.loads(content)
        name = data.get("image") if isinstance(data, dict) else None
        if not isinstance(name, str) or not re.fullmatch(r"[0-9a-f]{24}\.png", name):
            return False
        with ((image_dir or AI_IMAGES) / name).open("rb") as f:
            return f.read(8) == b"\x89PNG\r\n\x1a\n"
    except (ValueError, TypeError, OSError):
        return False


def ready_item_ids(db, image_dir: Path | None = None) -> set[str]:
    return {r["item_id"] for r in db.q(
        "SELECT item_id, content FROM ai_cache WHERE key IN (?,?)", IMAGE_KEYS)
        if image_exists(r["content"], image_dir)}
