# File Management Workflow

ローカルファイルを再帰スキャンし、LLM（Ollama）でタスク情報を抽出するWebアプリ。
解析結果はブラウザ上の表で確認でき、CSVでダウンロードできます。

## 機能

- **ディレクトリ選択** — ブラウザからパスを指定してスキャン開始
- **AI解析** — Ollama（ローカルLLM）がファイル内容を読み、課題タイトル・重要度・期日・処理方法を抽出
- **リアルタイム進捗** — SSEで解析状況をブラウザにストリーミング
- **結果テーブル** — 重要度フィルタ・列ソート対応
- **CSVダウンロード** — 期日・重要度順にソート済み（Excel対応 UTF-8 BOM）
- **MD5キャッシュ** — 変更のないファイルは再解析をスキップ（2回目以降は数秒で完了）
- **Google Sheets出力** — CLIモード（`main.py`）でスプレッドシートへ直接出力も可能

## 対応フォーマット

`.pdf` `.docx` `.doc` `.txt` `.md` `.xlsx` `.xls` `.pptx` `.csv`

## セットアップ

### 1. 前提条件

- Python 3.11+
- [Ollama](https://ollama.ai) インストール済み・起動中

```bash
# 推奨モデル（高精度・日本語対応）
ollama pull qwen2.5:14b

# または軽量モデル
ollama pull llama3.1:8b
```

### 2. 依存ライブラリのインストール

```bash
python3 -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

### 3. 環境変数の設定（Google Sheets を使う場合）

```bash
cp .env.example .env
# .env を編集して GOOGLE_CREDENTIALS_PATH と GOOGLE_SPREADSHEET_ID を設定
```

### 4. モデル設定

`config/config.yaml` の `ollama.model` を使用するモデルに合わせて変更：

```yaml
ollama:
  model: "qwen2.5:14b"   # または llama3.1:8b
  timeout: 300
  max_text_chars: 6000
```

## 使い方

### Web アプリ（推奨）

```bash
.venv/bin/python app.py
# → http://127.0.0.1:5001 をブラウザで開く
```

1. ディレクトリパスを入力して「解析開始」
2. 進捗バーで解析状況を確認
3. 完了後、テーブルで結果を確認・フィルタ
4. 「CSVダウンロード」で保存

### CLI

```bash
# 通常実行（LLM解析 + Google Sheets出力）
.venv/bin/python main.py

# LLMをスキップ（ファイル名のみ）
.venv/bin/python main.py --fast-scan

# ファイル整理の提案をスキップ
.venv/bin/python main.py --no-organize

# 移動内容を確認するだけ（実行しない）
.venv/bin/python main.py --dry-run

# 設定ファイルを指定
.venv/bin/python main.py --config path/to/config.yaml
```

## プロジェクト構成

```
file-management-agent/
├── app.py                  # Webアプリ（Flask）
├── main.py                 # CLIオーケストレーター
├── requirements.txt
├── .env.example            # 環境変数テンプレート
├── config/
│   └── config.yaml         # スキャン設定・Ollama設定
├── src/
│   ├── file_scanner.py     # Stage 1: ファイルスキャン・テキスト抽出
│   ├── llm_analyzer.py     # Stage 2: Ollama LLM解析
│   ├── sheets_writer.py    # Stage 3: Google Sheets出力
│   ├── file_organizer.py   # Stage 4: ファイル整理提案
│   └── cache.py            # MD5キャッシュ
├── templates/
│   └── index.html          # Web UI
├── tests/
│   ├── unit/               # ユニットテスト（50件）
│   └── fixtures/           # テスト用ファイル生成スクリプト
└── output/                 # 生成物（ログ・CSV・キャッシュ）※gitignore済み
```

## テスト

```bash
# テスト用フィクスチャ生成（初回のみ）
.venv/bin/python tests/fixtures/create_fixtures.py

# ユニットテスト実行
.venv/bin/python -m pytest tests/unit/ -v
```

## 設定リファレンス

| キー | デフォルト | 説明 |
|---|---|---|
| `scan_directories` | `["~/Documents"]` | スキャン対象ディレクトリ（複数指定可） |
| `exclude_patterns` | `.git`, `node_modules` 等 | 除外パターン（fnmatch形式） |
| `target_extensions` | `.pdf`, `.docx` 等 | 処理対象の拡張子 |
| `ollama.model` | `llama3.1:8b` | 使用するOllamaモデル |
| `ollama.timeout` | `300` | LLMリクエストのタイムアウト（秒） |
| `ollama.max_text_chars` | `6000` | LLMに送るテキストの最大文字数 |
| `processing.max_workers` | `1` | 並列LLM呼び出し数（重いモデルは1推奨） |
| `processing.use_cache` | `true` | MD5キャッシュの有効/無効 |

## 注意事項

- `config/google_credentials.json` と `.env` はコミットしないでください（`.gitignore`済み）
- `output/` ディレクトリ（ログ・キャッシュ・CSV）もコミット対象外です
- OllamaモデルのダウンロードはWebアプリ起動前に完了させてください（`ollama list` で確認）
