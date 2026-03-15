"""Stage 4: Present organization proposals and execute approved moves."""

import logging
import shutil
from pathlib import Path

from .llm_analyzer import OrganizationProposal

logger = logging.getLogger(__name__)


def display_proposals(proposals: list[OrganizationProposal]) -> None:
    print(f"\n{'=' * 60}")
    print(f"  {len(proposals)} 件のファイル移動提案があります")
    print(f"{'=' * 60}")
    for i, p in enumerate(proposals, 1):
        print(f"\n[{i}] {p.reason}")
        print(f"    元: {p.original_path}")
        print(f"    先: {p.proposed_path}")
    print()


def _resolve_collision(dest: Path) -> Path:
    if not dest.exists():
        return dest
    stem = dest.stem
    suffix = dest.suffix
    parent = dest.parent
    counter = 1
    while True:
        candidate = parent / f"{stem}_{counter}{suffix}"
        if not candidate.exists():
            return candidate
        counter += 1


def confirm_and_execute(
    proposals: list[OrganizationProposal],
    dry_run: bool = False,
) -> dict:
    """Interactive confirmation and execution of file moves."""
    result: dict = {"executed": [], "skipped": [], "errors": []}

    if not proposals:
        print("移動提案はありません。")
        return result

    display_proposals(proposals)

    if dry_run:
        print("[DRY RUN] 実際のファイル移動は行いません。")
        for p in proposals:
            result["executed"].append({"from": p.original_path, "to": p.proposed_path, "dry_run": True})
        return result

    choice = input("[A]すべて実行 / [S]個別選択 / [N]キャンセル: ").strip().upper()

    if choice == "N":
        print("キャンセルしました。")
        result["skipped"] = [p.original_path for p in proposals]
        return result

    approved: list[OrganizationProposal] = []

    if choice == "A":
        approved = proposals
    elif choice == "S":
        for p in proposals:
            print(f"\n  {p.original_path}")
            print(f"  → {p.proposed_path}")
            print(f"  理由: {p.reason}")
            ans = input("  実行しますか? [y/N]: ").strip().lower()
            if ans == "y":
                approved.append(p)
            else:
                result["skipped"].append(p.original_path)
    else:
        print("無効な選択です。キャンセルします。")
        result["skipped"] = [p.original_path for p in proposals]
        return result

    if not approved:
        print("承認された移動はありません。")
        return result

    print(f"\n{len(approved)} 件の移動を実行します。")
    confirm = input("続行するには 'yes' と入力してください: ").strip()
    if confirm != "yes":
        print("キャンセルしました。")
        result["skipped"].extend(p.original_path for p in approved)
        return result

    for p in approved:
        src = Path(p.original_path)
        dest = Path(p.proposed_path)

        if not src.exists():
            logger.error("Source not found: %s", src)
            result["errors"].append({"path": p.original_path, "error": "Source file not found"})
            continue

        dest = _resolve_collision(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)

        try:
            shutil.move(str(src), str(dest))
            logger.info("Moved: %s → %s", src, dest)
            result["executed"].append({"from": str(src), "to": str(dest)})
        except OSError as e:
            logger.error("Move failed: %s → %s: %s", src, dest, e)
            result["errors"].append({"path": p.original_path, "error": str(e)})

    print(f"\n完了: {len(result['executed'])} 件移動, "
          f"{len(result['skipped'])} 件スキップ, "
          f"{len(result['errors'])} 件エラー")
    return result
