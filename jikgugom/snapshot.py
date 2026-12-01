"""규칙 값 스냅샷 — 판정 결과에 '어떤 규칙 값으로 계산했는지'를 찍기 위한 식별자.

[What] config/snapshot.yaml 의 기준일과, 나열된 규칙 파일 내용의 SHA-256 으로 snapshot_id 를 만든다.
[Why]  공모전 심사 기간에 같은 입력 → 같은 결과임을 id 로 보여 주기 위해(재현성 증거).
[How]  기동 시 1회 계산. 파일이 없으면 fail-fast.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "config" / "snapshot.yaml"


@dataclass(frozen=True)
class RuleSnapshot:
    date: str
    checked_at: str
    snapshot_id: str
    files: tuple[str, ...]


def load_snapshot(manifest: Path | None = None, root: Path | None = None) -> RuleSnapshot:
    manifest = manifest or MANIFEST
    root = root or ROOT
    with manifest.open(encoding="utf-8") as f:
        raw = yaml.safe_load(f) or {}
    files = tuple(raw.get("files") or [])
    if not files:
        raise ValueError("snapshot.yaml: files must list at least one rule file")
    h = hashlib.sha256()
    for rel in sorted(files):
        data = (root / rel).read_bytes().replace(b"\r\n", b"\n")
        h.update(rel.encode() + b"\0" + data + b"\0")
    return RuleSnapshot(
        date=str(raw["date"]),
        checked_at=str(raw.get("checked_at", "")),
        snapshot_id=f"{raw['date']}-{h.hexdigest()[:12]}",
        files=files,
    )


SNAPSHOT = load_snapshot()
