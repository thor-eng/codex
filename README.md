# 🧠 CodeMind AI — AI Codebase Assistant

A production-ready web application that lets you **upload any software project as a ZIP** and chat with the codebase using natural language — powered by Google Gemini, LangChain, FAISS, Flask, and SQLite.

---

## ✨ Features

- **ZIP Upload** — drag-and-drop or browse to upload your project
- **RAG Pipeline** — Retrieval-Augmented Generation with FAISS vector search
- **Gemini AI** — Google Gemini 1.5 Flash answers questions about your code
- **Source Citations** — every answer shows which file and line number was referenced
- **Architecture Analysis** — detects frameworks, databases, and API routes
- **Chat History** — multiple conversation sessions per project, persisted in SQLite
- **Dark UI** — glassmorphism design with Bootstrap 5

---

## 📁 Folder Structure

```
project/
├── app.py                  ← Flask app factory + entry point
├── config.py               ← All settings (reads from .env)
├── requirements.txt        ← Python dependencies
├── .env.example            ← Environment variable template
├── database.db             ← SQLite database (auto-created)
│
├── models/
│   ├── __init__.py
│   └── database.py         ← SQLAlchemy ORM models (Project, ChatSession, Message)
│
├── services/
│   ├── __init__.py
│   ├── ingestion.py        ← ZIP extraction + file collection
│   ├── processor.py        ← Document loading + text chunking (LangChain)
│   └── analyzer.py         ← Static analysis (framework/DB/API detection)
│
├── rag/
│   ├── __init__.py
│   ├── embeddings.py       ← Google text-embedding-004 wrapper
│   ├── vector_store.py     ← FAISS index build / load / search
│   └── chain.py            ← Full RAG pipeline (retrieve → prompt → Gemini)
│
├── routes/
│   ├── __init__.py
│   ├── main.py             ← GET / and GET /projects
│   ├── upload.py           ← POST /upload/, GET /upload/status/<id>
│   ├── chat.py             ← Chat UI and message API
│   └── analysis.py         ← Architecture analysis page
│
├── templates/
│   ├── base.html           ← Master layout (navbar, flash messages)
│   ├── index.html          ← Upload page + project listing
│   ├── chat.html           ← Two-panel chat interface
│   ├── analysis.html       ← Architecture overview
│   └── error.html          ← 404 / 500 error page
│
├── static/
│   ├── css/style.css       ← Dark glassmorphism theme
│   └── js/
│       ├── upload.js       ← Drag-drop, fetch upload, progress polling
│       └── chat.js         ← Chat messages, RAG fetch, Markdown rendering
│
├── uploads/                ← Uploaded ZIP files (auto-created)
└── vector_store/           ← FAISS indexes per project (auto-created)
```

---

## 🚀 Setup & Installation

### 1. Clone / navigate to the project folder

```bash
cd project
```

### 2. Create a Python virtual environment

```bash
python -m venv venv
source venv/bin/activate        # macOS/Linux
# venv\Scripts\activate         # Windows
```

### 3. Install dependencies

```bash
pip install -r requirements.txt
```

### 4. Set up environment variables

```bash
cp .env.example .env
```

Edit `.env` and add your **Gemini API key**:

```env
GEMINI_API_KEY=your_actual_gemini_api_key_here
SECRET_KEY=some_long_random_string
FLASK_ENV=development
```

> 🔑 Get your Gemini API key at: https://makersuite.google.com/app/apikey

### 5. Run the app

```bash
python app.py
```

Open your browser at: **http://127.0.0.1:5001**

---

## 🖥️ Usage

1. **Upload** a ZIP file containing your project on the home page.
2. **Wait** for indexing to complete (progress bar shows status).
3. **Chat** — ask natural-language questions about the codebase.
4. **Analysis** — click "Analysis" to view framework, DB, and API detection.

### Example Questions

| Question | What it does |
|---|---|
| Which file handles login? | Finds authentication code |
| Show all API routes | Lists every route decorator |
| Explain the authentication flow | Step-by-step explanation |
| Which database tables are used? | Lists ORM models / schemas |
| How does image upload work? | Traces the upload handler |
| Trace request flow from route to DB | End-to-end request tracing |

---

## 🔧 Configuration

All settings are in `.env` (see `.env.example` for all options):

| Variable | Default | Description |
|---|---|---|
| `GEMINI_API_KEY` | *(required)* | Your Google Gemini API key |
| `SECRET_KEY` | `dev-secret-change-me` | Flask session secret |
| `FLASK_ENV` | `development` | `development` or `production` |
| `CHUNK_SIZE` | `1000` | Max characters per code chunk |
| `CHUNK_OVERLAP` | `200` | Overlap between chunks |
| `TOP_K` | `5` | Number of FAISS results per query |

---

## 🏗️ Architecture

```
User Browser
    │
    │  HTTP
    ▼
Flask App (app.py)
    │
    ├── routes/upload.py   ← ZIP → extract → index
    │       │
    │       ├── services/ingestion.py   (extract, collect files)
    │       ├── services/processor.py   (load + chunk documents)
    │       ├── services/analyzer.py    (framework/DB detection)
    │       └── rag/vector_store.py     (build FAISS index)
    │
    ├── routes/chat.py     ← user query → RAG → Gemini → answer
    │       │
    │       └── rag/chain.py
    │               │
    │               ├── rag/vector_store.py  (FAISS search)
    │               └── Gemini LLM           (generate answer)
    │
    └── routes/analysis.py ← serve stored analysis results
```

---

## 📝 Supported File Types

`.py` `.js` `.java` `.html` `.css` `.json` `.md` `.yaml` `.yml`

### Ignored Directories

`venv` `.venv` `node_modules` `.git` `dist` `build` `__pycache__` `.cache`

---

## 🛠️ Tech Stack

| Component | Technology |
|---|---|
| Backend | Python 3.11+ · Flask 3.0 · Blueprints |
| AI / LLM | Google Gemini 1.5 Flash |
| Embeddings | Google text-embedding-004 |
| RAG | LangChain 0.2 |
| Vector Store | FAISS (facebook/faiss-cpu) |
| Database | SQLite via SQLAlchemy |
| Frontend | Bootstrap 5 · Vanilla JS · marked.js · highlight.js |

---

## ⚠️ Notes

- The first indexing of a large project may take **30–60 seconds** due to embedding API calls.
- Each project's FAISS index is stored in `vector_store/<project_id>/`.
- Chat history is stored in `database.db` indefinitely.
- For production deployment, use **gunicorn** instead of `python app.py`:
  ```bash
  gunicorn -w 4 "app:create_app()"
  ```
