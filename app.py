"""Web application for the File Management Workflow."""

import csv
import io
import json
import logging
import os
import threading
import uuid
from datetime import datetime
from pathlib import Path

import yaml
from dotenv import load_dotenv
from flask import Flask, Response, jsonify, render_template, request, send_file

load_dotenv()

from src.cache import AnalysisCache, CacheEntry
from src.file_scanner import FileInfo, scan_directory
from src.llm_analyzer import (
    FileAnalysis,
    OllamaClient,
    analyze_file,
    analyze_file_fast,
)

# ---------------------------------------------------------------------------
# App setup
# ---------------------------------------------------------------------------

app = Flask(__name__)
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

# In-memory job store: job_id -> job dict
jobs: dict[str, dict] = {}


def load_config() -> dict:
    config_path = Path("config/config.yaml")
    with open(config_path, encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    creds = os.getenv("GOOGLE_CREDENTIALS_PATH", "config/google_credentials.json")
    cfg.setdefault("google_sheets", {})
    cfg["google_sheets"]["credentials_path"] = creds
    cfg["google_sheets"]["spreadsheet_id"] = os.getenv("GOOGLE_SPREADSHEET_ID", "")
    ollama_url = os.getenv("OLLAMA_BASE_URL")
    ollama_model = os.getenv("OLLAMA_MODEL")
    if ollama_url:
        cfg["ollama"]["base_url"] = ollama_url
    if ollama_model:
        cfg["ollama"]["model"] = ollama_model
    return cfg


# ---------------------------------------------------------------------------
# Analysis runner (background thread)
# ---------------------------------------------------------------------------

def _run_analysis(job_id: str, directory: str, cfg: dict) -> None:
    job = jobs[job_id]
    try:
        job["status"] = "scanning"

        ollama_cfg = cfg["ollama"]
        client = OllamaClient(
            base_url=ollama_cfg["base_url"],
            model=ollama_cfg["model"],
            timeout=ollama_cfg["timeout"],
        )

        ready, err_msg = client.model_ready()
        if not ready:
            job["status"] = "error"
            job["error"] = err_msg
            return

        # Stage 1: scan
        files = scan_directory(
            directories=[directory],
            target_extensions=cfg["target_extensions"],
            exclude_patterns=cfg["exclude_patterns"],
            max_text_chars=ollama_cfg["max_text_chars"],
        )

        if not files:
            job["status"] = "done"
            job["results"] = []
            job["total"] = 0
            return

        job["total"] = len(files)
        job["status"] = "analyzing"

        # Stage 2: analyze with cache
        proc_cfg = cfg["processing"]
        cache = AnalysisCache(proc_cfg.get("cache_path", "output/cache.json"))
        if proc_cfg.get("use_cache", True):
            cache.load()

        results: list[FileAnalysis] = []
        path_to_modified = {f.path: f.modified_at.strftime("%Y-%m-%d %H:%M") for f in files}

        for i, info in enumerate(files):
            cached = cache.get(info.path, info.file_hash) if info.file_hash else None
            if cached:
                analysis = FileAnalysis(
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
                analysis = analyze_file(client, info)
                if not analysis.llm_error and info.file_hash:
                    cache.set(info.path, CacheEntry(
                        file_hash=info.file_hash,
                        summary=analysis.summary,
                        task_title=analysis.task_title,
                        task_description=analysis.task_description,
                        processing_method=analysis.processing_method,
                        due_date=analysis.due_date,
                        importance=analysis.importance,
                        category=analysis.category,
                        tags=analysis.tags,
                    ))

            analysis.modified_at = path_to_modified.get(info.path, "")  # type: ignore[attr-defined]
            results.append(analysis)
            job["current"] = i + 1

        cache.save()
        job["results"] = [_analysis_to_dict(a) for a in results]
        job["status"] = "done"

    except Exception as e:
        logger.exception("Analysis failed for job %s", job_id)
        job["status"] = "error"
        job["error"] = str(e)


def _analysis_to_dict(a: FileAnalysis) -> dict:
    return {
        "file_name": a.file_name,
        "file_path": a.file_path,
        "task_title": a.task_title,
        "summary": a.summary,
        "processing_method": a.processing_method,
        "due_date": a.due_date,
        "importance": a.importance,
        "tags": ", ".join(a.tags) if a.tags else "",
        "modified_at": getattr(a, "modified_at", ""),
        "llm_error": a.llm_error or "",
    }


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@app.route("/")
def index():
    return render_template("index.html")


@app.route("/analyze", methods=["POST"])
def start_analysis():
    data = request.get_json()
    directory = (data or {}).get("directory", "").strip()

    if not directory:
        return jsonify({"error": "ディレクトリを指定してください"}), 400

    expanded = str(Path(directory).expanduser())
    if not Path(expanded).is_dir():
        return jsonify({"error": f"ディレクトリが見つかりません: {expanded}"}), 400

    cfg = load_config()
    job_id = str(uuid.uuid4())
    jobs[job_id] = {
        "status": "scanning",
        "current": 0,
        "total": 0,
        "results": [],
        "error": None,
        "directory": expanded,
        "started_at": datetime.now().isoformat(),
    }

    thread = threading.Thread(target=_run_analysis, args=(job_id, expanded, cfg), daemon=True)
    thread.start()

    return jsonify({"job_id": job_id})


@app.route("/progress/<job_id>")
def progress_stream(job_id: str):
    def generate():
        import time
        while True:
            job = jobs.get(job_id)
            if job is None:
                yield f"data: {json.dumps({'status': 'error', 'error': 'job not found'})}\n\n"
                break
            payload = {
                "status": job["status"],
                "current": job["current"],
                "total": job["total"],
                "error": job.get("error"),
            }
            yield f"data: {json.dumps(payload)}\n\n"
            if job["status"] in ("done", "error"):
                break
            time.sleep(0.5)

    return Response(
        generate(),
        mimetype="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.route("/results/<job_id>")
def get_results(job_id: str):
    job = jobs.get(job_id)
    if job is None:
        return jsonify({"error": "job not found"}), 404
    return jsonify({"results": job.get("results", []), "status": job["status"]})


@app.route("/download/<job_id>")
def download_csv(job_id: str):
    job = jobs.get(job_id)
    if job is None or job["status"] != "done":
        return jsonify({"error": "結果がありません"}), 404

    results = job.get("results", [])
    # Sort: due_date ASC (empty to bottom), then importance
    importance_order = {"高": 0, "中": 1, "低": 2}
    results_sorted = sorted(
        results,
        key=lambda r: (r["due_date"] or "9999-99-99", importance_order.get(r["importance"], 9)),
    )

    buf = io.StringIO()
    writer = csv.writer(buf)
    headers = ["課題タイトル", "課題概要", "処理方法", "期日", "重要度", "タグ", "ファイル名", "ファイルパス", "更新日時"]
    writer.writerow(headers)
    for r in results_sorted:
        writer.writerow([
            r["task_title"],
            r["summary"],
            r["processing_method"],
            r["due_date"],
            r["importance"],
            r["tags"],
            r["file_name"],
            r["file_path"],
            r["modified_at"],
        ])

    buf.seek(0)
    bytes_buf = io.BytesIO(buf.getvalue().encode("utf-8-sig"))
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    return send_file(
        bytes_buf,
        mimetype="text/csv",
        as_attachment=True,
        download_name=f"task_list_{ts}.csv",
    )


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    Path("output").mkdir(exist_ok=True)
    app.run(debug=False, host="127.0.0.1", port=5001)
