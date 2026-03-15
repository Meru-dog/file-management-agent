"""Orchestrator: wires all pipeline stages together."""

import argparse
import csv
import logging
import os
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

import yaml
from dotenv import load_dotenv

# Load .env before anything else
load_dotenv()

from src.cache import AnalysisCache, CacheEntry
from src.file_scanner import FileInfo, scan_directory
from src.llm_analyzer import (
    FileAnalysis,
    OllamaClient,
    analyze_file,
    analyze_file_fast,
    propose_organization,
)
from src.sheets_writer import SheetsWriter
from src.file_organizer import confirm_and_execute

# ---------------------------------------------------------------------------
# Logging setup
# ---------------------------------------------------------------------------

def setup_logging(log_path: str) -> None:
    Path(log_path).parent.mkdir(parents=True, exist_ok=True)
    fmt = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
    logging.basicConfig(
        level=logging.DEBUG,
        format=fmt,
        handlers=[
            logging.StreamHandler(sys.stdout),
            logging.FileHandler(log_path, encoding="utf-8"),
        ],
    )
    # Quieten noisy third-party libraries
    for noisy in ("urllib3", "google", "gspread", "httplib2"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Config loading
# ---------------------------------------------------------------------------

def load_config(config_path: str) -> dict:
    with open(config_path, encoding="utf-8") as f:
        cfg = yaml.safe_load(f)

    # Overlay secrets from environment / .env (never stored in config.yaml)
    creds = os.getenv("GOOGLE_CREDENTIALS_PATH")
    spreadsheet_id = os.getenv("GOOGLE_SPREADSHEET_ID", "")
    ollama_url = os.getenv("OLLAMA_BASE_URL")
    ollama_model = os.getenv("OLLAMA_MODEL")

    cfg.setdefault("google_sheets", {})
    if creds:
        cfg["google_sheets"]["credentials_path"] = creds
    cfg["google_sheets"].setdefault("credentials_path", "config/google_credentials.json")
    cfg["google_sheets"]["spreadsheet_id"] = spreadsheet_id

    if ollama_url:
        cfg["ollama"]["base_url"] = ollama_url
    if ollama_model:
        cfg["ollama"]["model"] = ollama_model

    return cfg


# ---------------------------------------------------------------------------
# Parallel LLM analysis
# ---------------------------------------------------------------------------

def analyze_files(
    files: list[FileInfo],
    client: OllamaClient,
    cache: AnalysisCache,
    max_workers: int,
    fast_scan: bool,
) -> list[FileAnalysis]:
    results: list[FileAnalysis] = [None] * len(files)  # type: ignore
    pending_indices: list[int] = []

    # Separate cache hits from cache misses
    for i, info in enumerate(files):
        if fast_scan:
            results[i] = analyze_file_fast(info)
            continue

        cached = cache.get(info.path, info.file_hash) if info.file_hash else None
        if cached:
            results[i] = FileAnalysis(
                file_path=info.path,
                file_name=info.name,
                summary=cached.summary,
                task_title=cached.task_title,
                task_description=cached.task_description,
                processing_method=cached.processing_method,
                due_date=cached.due_date,
                importance=cached.importance,
                category=cached.category,
                tags=cached.tags,
            )
        else:
            pending_indices.append(i)

    if fast_scan:
        logger.info("Fast scan mode: %d files (no LLM)", len(files))
        return results

    cache_hits = len(files) - len(pending_indices)
    logger.info("Cache hits: %d / %d", cache_hits, len(files))

    if not pending_indices:
        return results

    total = len(pending_indices)
    completed = 0

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        future_to_idx = {
            executor.submit(analyze_file, client, files[i]): i
            for i in pending_indices
        }
        for future in as_completed(future_to_idx):
            idx = future_to_idx[future]
            try:
                analysis = future.result()
            except Exception as e:
                info = files[idx]
                logger.error("Unexpected error analyzing %s: %s", info.name, e)
                analysis = FileAnalysis(file_path=info.path, file_name=info.name, llm_error=str(e))

            results[idx] = analysis
            completed += 1
            print(f"\r  LLM解析中... {completed}/{total}", end="", flush=True)

            # Persist to cache immediately
            if analysis.llm_error is None and files[idx].file_hash:
                cache.set(files[idx].path, CacheEntry(
                    file_hash=files[idx].file_hash,
                    summary=analysis.summary,
                    task_title=analysis.task_title,
                    task_description=analysis.task_description,
                    processing_method=analysis.processing_method,
                    due_date=analysis.due_date,
                    importance=analysis.importance,
                    category=analysis.category,
                    tags=analysis.tags,
                ))

    print()  # newline after progress
    return results


# ---------------------------------------------------------------------------
# Attach modified_at for Sheet 1 Column G
# ---------------------------------------------------------------------------

def _attach_modified_at(analyses: list[FileAnalysis], files: list[FileInfo]) -> None:
    path_to_modified = {f.path: f.modified_at.strftime("%Y-%m-%d %H:%M") for f in files}
    for a in analyses:
        a.modified_at = path_to_modified.get(a.file_path, "")  # type: ignore[attr-defined]


# ---------------------------------------------------------------------------
# CSV fallback
# ---------------------------------------------------------------------------

def save_to_csv(analyses: list[FileAnalysis], output_dir: str, scan_time: datetime) -> None:
    ts = scan_time.strftime("%Y%m%d_%H%M%S")
    Path(output_dir).mkdir(parents=True, exist_ok=True)

    file_list_path = Path(output_dir) / f"file_list_{ts}.csv"
    with open(file_list_path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(["ファイル名", "概要", "カテゴリ", "タグ", "ファイルパス"])
        for a in analyses:
            writer.writerow([a.file_name, a.summary, a.category, ", ".join(a.tags), a.file_path])

    sorted_analyses = sorted(analyses, key=lambda a: (a.due_date or "9999-99-99", a.importance))
    task_list_path = Path(output_dir) / f"task_list_{ts}.csv"
    with open(task_list_path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(["課題タイトル", "課題概要", "処理方法", "期日", "重要度", "カテゴリ", "ファイル名"])
        for a in sorted_analyses:
            writer.writerow([
                a.task_title, a.task_description, a.processing_method,
                a.due_date, a.importance, a.category, a.file_name,
            ])

    logger.info("CSV fallback written: %s, %s", file_list_path, task_list_path)
    print(f"CSV出力: {file_list_path}")
    print(f"CSV出力: {task_list_path}")


# ---------------------------------------------------------------------------
# Common ancestor for organization base_dir
# ---------------------------------------------------------------------------

def _common_ancestor(directories: list[str]) -> str:
    if not directories:
        return str(Path.home())
    resolved = [Path(d).expanduser().resolve() for d in directories]
    if len(resolved) == 1:
        return str(resolved[0])
    try:
        return str(Path(*resolved[0].parts[:len(resolved[0].parts)]).anchor)
    except Exception:
        return str(resolved[0])


# ---------------------------------------------------------------------------
# Main workflow
# ---------------------------------------------------------------------------

def run_workflow(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    output_dir = "output"
    setup_logging(f"{output_dir}/workflow.log")
    Path(output_dir).mkdir(parents=True, exist_ok=True)

    fast_scan: bool = args.fast_scan or cfg["processing"].get("fast_scan_only", False)
    no_organize: bool = args.no_organize
    dry_run: bool = args.dry_run

    # Stage 0: Ollama availability check
    ollama_cfg = cfg["ollama"]
    client = OllamaClient(
        base_url=ollama_cfg["base_url"],
        model=ollama_cfg["model"],
        timeout=ollama_cfg["timeout"],
    )
    if not fast_scan:
        ready, err_msg = client.model_ready()
        if not ready:
            logger.error(err_msg)
            return 1

    # Stage 1: File scan
    logger.info("=== Stage 1: Scanning files ===")
    files = scan_directory(
        directories=cfg["scan_directories"],
        target_extensions=cfg["target_extensions"],
        exclude_patterns=cfg["exclude_patterns"],
        max_text_chars=ollama_cfg["max_text_chars"],
    )
    if not files:
        logger.warning("No files found. Check scan_directories in config.yaml.")
        return 0

    # Stage 2: LLM analysis
    logger.info("=== Stage 2: Analyzing files (%d) ===", len(files))
    proc_cfg = cfg["processing"]
    cache = AnalysisCache(proc_cfg["cache_path"])
    if proc_cfg.get("use_cache", True):
        cache.load()

    analyses = analyze_files(
        files=files,
        client=client,
        cache=cache,
        max_workers=proc_cfg.get("max_workers", 2),
        fast_scan=fast_scan,
    )
    cache.save()

    # Attach modified_at for Sheet 1 Column G
    _attach_modified_at(analyses, files)

    scan_time = datetime.now()

    # Stage 3: Publish to Google Sheets (with CSV fallback)
    logger.info("=== Stage 3: Publishing to Google Sheets ===")
    sheets_cfg = cfg["google_sheets"]
    try:
        writer = SheetsWriter(
            credentials_path=sheets_cfg["credentials_path"],
            spreadsheet_id=sheets_cfg.get("spreadsheet_id", ""),
            spreadsheet_name=sheets_cfg.get("spreadsheet_name", "Task Management Workflow"),
        )
        writer.connect()
        url = writer.write_all(analyses, scan_time)
        logger.info("Google Sheets updated: %s", url)
        print(f"\nGoogle Sheets: {url}")
    except Exception as e:
        logger.warning("Google Sheets failed (%s), falling back to CSV.", e)
        save_to_csv(analyses, output_dir, scan_time)

    # Stage 4: File organization (optional)
    if not no_organize:
        logger.info("=== Stage 4: Proposing file organization ===")
        base_dir = _common_ancestor(cfg["scan_directories"])
        proposals = propose_organization(client, analyses, base_dir)
        if proposals:
            confirm_and_execute(proposals, dry_run=dry_run)
        else:
            print("ファイル移動の提案はありません。")

    logger.info("ワークフロー完了")
    return 0


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(
        description="File Management Workflow — scan, analyze, publish, organize"
    )
    parser.add_argument("--config", default="config/config.yaml", help="Path to config.yaml")
    parser.add_argument("--fast-scan", action="store_true", help="Skip LLM analysis (filename-only metadata)")
    parser.add_argument("--no-organize", action="store_true", help="Skip Stage 4 (file organization)")
    parser.add_argument("--dry-run", action="store_true", help="Show organization proposals without executing moves")
    args = parser.parse_args()

    sys.exit(run_workflow(args))


if __name__ == "__main__":
    main()
