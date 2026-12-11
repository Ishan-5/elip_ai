"""Deterministic fixtures for the offline eval suite (no network, no LLM)."""

PROFILES = [
    {
        "name": "rag-notes",
        "description": "RAG app over personal notes with citations",
        "stack": ["python", "fastapi", "rag", "llm", "embeddings", "vector database", "postgresql"],
        "summary": "Ask questions over your own notes; every answer cites the source chunk.",
        "highlights": ["Hybrid BM25 + pgvector retrieval", "Streaming answers with source citations"],
        "metrics": ["p95 answer latency 1.2s", "94% recall@5 on a 200-question eval"],
        "stars": 34, "readme_chars": 4200, "updated_at": "2026-11-02T10:00:00Z", "has_demo": True,
    },
    {
        "name": "agent-evals",
        "description": "Eval harness for LLM agents with golden sets and regression gates",
        "stack": ["python", "llm evals", "llm", "agents", "pytest", "github actions"],
        "summary": "A small framework to score agent tool-use traces against golden tasks in CI.",
        "highlights": ["Pluggable graders (exact, rubric, LLM judge)", "Fails the build on regressions"],
        "metrics": ["120 golden tasks", "38% fewer regressions in 3 sprints"],
        "stars": 88, "readme_chars": 5100, "updated_at": "2026-10-18T10:00:00Z", "has_demo": False,
    },
    {
        "name": "shop-api",
        "description": "Django REST shop backend with Stripe and Celery",
        "stack": ["python", "django", "rest api", "postgresql", "redis", "celery", "docker"],
        "summary": "Production-style e-commerce API: catalogue, carts, orders, webhooks.",
        "highlights": ["Idempotent payment webhooks", "Background email workers"],
        "metrics": ["~180ms P95 checkout"],
        "stars": 12, "readme_chars": 2600, "updated_at": "2026-08-01T10:00:00Z", "has_demo": False,
    },
    {
        "name": "kanban-ui",
        "description": "Drag-and-drop kanban board built with React and TypeScript",
        "stack": ["react", "typescript", "next.js", "tailwind css", "html", "css"],
        "summary": "A keyboard-accessible kanban board with optimistic drag-and-drop.",
        "highlights": ["Optimistic updates with rollback", "Fully keyboard navigable"],
        "metrics": ["Lighthouse 99"],
        "stars": 21, "readme_chars": 1800, "updated_at": "2026-09-12T10:00:00Z", "has_demo": True,
    },
    {
        "name": "job-matcher",
        "description": "Semantic job matching with embeddings and a learned ranker",
        "stack": ["python", "embeddings", "semantic search", "recommender systems", "llm", "faiss", "sql"],
        "summary": "Matches resumes to jobs using hybrid retrieval and a pairwise reranker.",
        "highlights": ["Two-stage retrieval then rerank", "Why-this-match explanations"],
        "metrics": ["nDCG@10 improved 0.41 -> 0.63"],
        "stars": 57, "readme_chars": 3900, "updated_at": "2026-11-20T10:00:00Z", "has_demo": True,
    },
    {
        "name": "pixel-cnn",
        "description": "Image classifier trained from scratch in PyTorch",
        "stack": ["python", "pytorch", "computer vision", "numpy", "scikit-learn"],
        "summary": "CIFAR-10 classifier with augmentation and a training dashboard.",
        "highlights": ["Mixup + cosine schedule", "Confusion matrix report"],
        "metrics": ["92.1% test accuracy"],
        "stars": 9, "readme_chars": 1500, "updated_at": "2025-06-01T10:00:00Z", "has_demo": False,
    },
    {
        "name": "infra-playbook",
        "description": "Terraform modules and GitHub Actions for a small k8s platform",
        "stack": ["terraform", "kubernetes", "aws", "docker", "ci/cd", "linux"],
        "summary": "One-command environment for a three-service stack on EKS.",
        "highlights": ["Reusable modules per service", "Blue/green deploys"],
        "metrics": ["Deploys in under 6 minutes"],
        "stars": 3, "readme_chars": 2200, "updated_at": "2026-02-01T10:00:00Z", "has_demo": False,
    },
    {
        "name": "todo-cli",
        "description": "A tiny todo app in vanilla JavaScript",
        "stack": ["javascript", "html", "css"],
        "summary": "localStorage todo list, keyboard-first, zero dependencies.",
        "highlights": ["Zero dependencies", "Works offline"],
        "metrics": [],
        "stars": 1, "readme_chars": 300, "updated_at": "2024-01-01T10:00:00Z", "has_demo": False,
    },
]

JDS = [
    {
        "id": "ai-intern",
        "role": "Software Engineer Intern (AI)",
        "text": """Software Engineer Intern (AI)

What you'd do
- Build LLM-powered agents that use tools and remember context
- Match people to jobs through retrieval, ranking and personalisation
- Run semantic search over a large jobs index
- Evaluate and improve LLM output quality

Requirements
- Hands-on LLM work with prompting, tool use and structured outputs
- Python backend experience
- SQL and API design
- Embeddings and RAG pipelines

Nice to have
- Recommender or search system end to end
- Docker and cloud deploys
""",
        "expected": ["rag-notes", "job-matcher"],
    },
    {
        "id": "backend-python",
        "role": "Backend Engineer (Python)",
        "text": """Backend Engineer, Python

You will
- Own FastAPI/Django services and REST APIs used by thousands of users
- Design PostgreSQL schemas and keep migrations safe
- Run background jobs with Celery and Redis
- Ship with Docker and CI/CD

Requirements
- Strong Python and SQL
- REST API design
- PostgreSQL
- Docker

Nice to have
- Redis, Celery
- Kubernetes
""",
        "expected": ["shop-api"],
    },
    {
        "id": "frontend",
        "role": "Frontend Engineer (React)",
        "text": """Frontend Engineer (React)

Requirements
- React and TypeScript
- Modern CSS and Tailwind
- Accessibility and keyboard navigation
- Next.js app router

Nice to have
- Design systems
- Performance work
""",
        "expected": ["kanban-ui"],
    },
]
