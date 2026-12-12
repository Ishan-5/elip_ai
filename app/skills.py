"""A small, curated skill taxonomy + deterministic evidence extraction.

Matching a JD to a project is mostly about *skill coverage*, and that only works
if "postgres", "PostgreSQL" and "psql" collapse to one canonical skill. This
module is deliberately data-only so it is trivial to extend.

Two lessons from real profiles are baked in here:

1. Repo names separate words with ``-`` and ``_`` (``agent-eval``, ``llm-router``),
   so skill matching also runs on a separator-normalised copy of the text.
2. A word is not evidence.  "token embeddings" in a language-model README is not
   the retrieval skill "embeddings"; ``sentence-transformers`` in requirements.txt
   is.  Ambiguous skills therefore use context (and dependency files) instead of
   a bare keyword.
"""
from __future__ import annotations

import re
from typing import Iterable

# canonical skill -> aliases (all matched case-insensitively, as whole phrases)
SKILLS: dict[str, list[str]] = {
    # languages
    "python": ["python", "python3"],
    "javascript": ["javascript", "js"],
    "typescript": ["typescript", "ts"],
    "java": ["java"],
    "go": ["golang", "go lang"],
    "rust": ["rust"],
    "c++": ["c++", "cpp"],
    "c#": ["c#", "csharp", ".net"],
    "ruby": ["ruby", "rails"],
    "php": ["php", "laravel"],
    "kotlin": ["kotlin"],
    "swift": ["swift", "swiftui"],
    "scala": ["scala"],
    "sql": ["sql", "ansi sql"],
    # frontend
    "react": ["react", "react.js", "reactjs"],
    "next.js": ["next.js", "nextjs", "next js"],
    "vue": ["vue", "vue.js", "vuejs"],
    "svelte": ["svelte", "sveltekit"],
    "angular": ["angular"],
    "tailwind css": ["tailwind", "tailwindcss", "tailwind css"],
    "html": ["html", "html5"],
    "css": ["css", "css3"],
    # backend / web
    "fastapi": ["fastapi"],
    "flask": ["flask"],
    "django": ["django", "django rest"],
    "node.js": ["node.js", "nodejs"],
    "express": ["express", "express.js", "expressjs"],
    "spring boot": ["spring boot", "springboot"],
    "graphql": ["graphql"],
    "rest api": ["rest api", "restful", "rest apis", "rest"],
    "grpc": ["grpc"],
    "websockets": ["websocket", "websockets"],
    "streamlit": ["streamlit"],
    "gradio": ["gradio"],
    # data stores
    "postgresql": ["postgresql", "postgres", "psql"],
    "mysql": ["mysql", "mariadb"],
    "mongodb": ["mongodb", "mongo"],
    "redis": ["redis"],
    "sqlite": ["sqlite"],
    "elasticsearch": ["elasticsearch", "elastic search", "opensearch"],
    "kafka": ["kafka"],
    "rabbitmq": ["rabbitmq"],
    "celery": ["celery"],
    "supabase": ["supabase"],
    "firebase": ["firebase", "firestore"],
    # data / analytics
    "pandas": ["pandas"],
    "numpy": ["numpy"],
    "polars": ["polars"],
    "spark": ["spark", "pyspark", "apache spark"],
    "airflow": ["airflow", "apache airflow"],
    "dbt": ["dbt"],
    "snowflake": ["snowflake"],
    "bigquery": ["bigquery", "big query"],
    "data pipelines": ["data pipeline", "data pipelines", "etl", "elt"],
    "analytics": ["analytics", "data analysis"],
    # ML / LLM
    "pytorch": ["pytorch", "torch"],
    "tensorflow": ["tensorflow", "keras"],
    "scikit-learn": ["scikit-learn", "sklearn", "scikit learn"],
    "transformers": ["transformers", "huggingface transformers"],
    "huggingface": ["huggingface", "hugging face", "hf hub"],
    "llm": [
        "llm", "llms", "large language model", "large language models", "gpt",
        "llama", "openai", "anthropic", "groq", "gemini", "chatgpt",
    ],
    "agents": [
        "agent", "agents", "agentic", "ai agent", "ai agents", "multi-agent",
        "multi agent", "langgraph",
    ],
    "tool use": ["tool use", "tool calling", "function calling", "tool execution"],
    "prompt engineering": ["prompt engineering", "prompting", "prompts", "prompt design"],
    "langchain": ["langchain", "langgraph"],
    "llamaindex": ["llamaindex", "llama index"],
    "rag": [
        "rag", "retrieval augmented generation", "retrieval-augmented generation",
        "retrieval augmented", "retrieval-augmented", "rag pipeline", "rag pipelines",
    ],
    "embeddings": [
        "embedding", "embeddings", "vector embedding", "sentence-transformers",
        "sentence transformers", "embedding model", "embedder",
    ],
    "vector database": [
        "vector database", "vector db", "vector store", "vector index", "pinecone",
        "weaviate", "qdrant", "faiss", "chroma", "chromadb", "pgvector",
    ],
    "semantic search": ["semantic search", "vector search", "dense retrieval", "nearest neighbor"],
    "recommender systems": ["recommender", "recommendation system", "recommendations", "ranking"],
    "information retrieval": [
        "information retrieval", "retrieval", "bm25", "hybrid search", "reranking",
        "reranker", "cross-encoder",
    ],
    "llm evals": [
        "eval", "evals", "evaluation", "evaluations", "evaluate", "evaluates",
        "evaluating", "llm eval", "llm evals",
        "eval harness", "evaluation harness", "benchmark", "benchmarking",
        "stress test", "stress-test", "stress tester", "adversarial testing",
        "red team", "red teaming", "regression gate", "golden set", "llm-as-judge",
        "rouge", "rapidfuzz", "promptfoo", "deepeval", "ragas",
    ],
    "benchmarking": ["benchmark", "benchmarking", "benchmarks"],
    "model training": [
        "model training", "train models", "training models", "pre-training",
        "pretraining", "trained", "training loop",
    ],
    "structured outputs": [
        "structured output", "structured outputs", "json mode", "json schema",
        "pydantic", "response format",
    ],
    "inference": [
        "inference", "serving", "model serving", "batch inference", "quantization",
        "quantized", "gguf", "llama.cpp", "vllm",
    ],
    "fine-tuning": ["fine-tuning", "finetuning", "fine tuning", "lora", "peft", "rlhf"],
    "nlp": ["nlp", "natural language processing", "text classification", "ner"],
    "computer vision": ["computer vision", "opencv", "image classification", "yolo", "cnn"],
    "mlops": ["mlops", "model serving", "model deployment", "inference"],
    "deep learning": ["deep learning", "neural network", "neural networks", "transformer architecture"],
    # infra / devops
    "docker": ["docker", "dockerfile", "container", "containers"],
    "kubernetes": ["kubernetes", "k8s", "helm"],
    "aws": ["aws", "amazon web services", "s3", "ec2", "lambda"],
    "gcp": ["gcp", "google cloud"],
    "azure": ["azure"],
    "terraform": ["terraform", "infrastructure as code", "iac"],
    "ci/cd": ["ci/cd", "cicd", "continuous integration", "continuous deployment"],
    "github actions": ["github actions", "gh actions"],
    "linux": ["linux", "unix", "bash", "shell scripting"],
    "nginx": ["nginx"],
    "monitoring": ["prometheus", "grafana", "observability", "monitoring"],
    # practices
    "system design": ["system design", "distributed systems", "scalability"],
    "microservices": ["microservices", "microservice"],
    "testing": ["unit test", "unit tests", "pytest", "jest", "test coverage", "tdd"],
    "git": ["git", "github", "gitlab"],
}

# canonical skill -> skills it implies (one level is enough; closure is applied)
IMPLIES: dict[str, list[str]] = {
    "postgresql": ["sql"],
    "mysql": ["sql"],
    "sqlite": ["sql"],
    "bigquery": ["sql"],
    "snowflake": ["sql"],
    "react": ["javascript"],
    "next.js": ["react", "javascript"],
    "vue": ["javascript"],
    "svelte": ["javascript"],
    "angular": ["typescript", "javascript"],
    "express": ["javascript", "node.js"],
    "node.js": ["javascript"],
    "typescript": ["javascript"],
    "fastapi": ["python"],
    "flask": ["python"],
    "django": ["python"],
    "pandas": ["python"],
    "numpy": ["python"],
    "pytorch": ["python", "deep learning"],
    "tensorflow": ["python", "deep learning"],
    "scikit-learn": ["python"],
    "transformers": ["deep learning"],
    "langchain": ["llm", "python", "agents"],
    "llamaindex": ["llm", "python", "rag"],
    "rag": ["llm", "information retrieval", "embeddings"],
    "semantic search": ["embeddings", "information retrieval"],
    "vector database": ["embeddings", "information retrieval"],
    "recommender systems": ["information retrieval"],
    "agents": ["llm"],
    "tool use": ["llm"],
    "prompt engineering": ["llm"],
    "structured outputs": ["llm"],
    "llm evals": ["llm"],
    "fine-tuning": ["llm", "model training"],
    "spring boot": ["java"],
    "rails": ["ruby"],
    "kubernetes": ["docker"],
    "github actions": ["ci/cd"],
    "streamlit": ["python"],
    "gradio": ["python"],
}

# Dependency libraries -> the skills they prove. This is the cheap deterministic
# fix for "the README never says embeddings, but the requirements do".
DEPENDENCY_SKILLS: dict[str, list[str]] = {
    # embeddings / retrieval
    "sentence-transformers": ["embeddings"],
    "faiss-cpu": ["vector database", "embeddings", "semantic search"],
    "faiss-gpu": ["vector database", "embeddings", "semantic search"],
    "faiss": ["vector database", "embeddings", "semantic search"],
    "chromadb": ["vector database", "embeddings"],
    "pgvector": ["vector database", "embeddings", "postgresql"],
    "pinecone-client": ["vector database", "embeddings"],
    "pinecone": ["vector database", "embeddings"],
    "weaviate-client": ["vector database", "embeddings"],
    "qdrant-client": ["vector database", "embeddings"],
    "rank-bm25": ["information retrieval"],
    "bm25s": ["information retrieval"],
    "flashrank": ["information retrieval", "reranking"],
    "cohere": ["embeddings", "information retrieval"],
    "openai": ["llm", "embeddings", "prompt engineering"],
    "anthropic": ["llm", "prompt engineering"],
    "groq": ["llm"],
    "google-generativeai": ["llm"],
    "ollama": ["llm"],
    "litellm": ["llm"],
    "langchain": ["langchain", "llm", "python", "agents"],
    "langchain-core": ["langchain", "llm", "python"],
    "langchain-community": ["langchain", "llm", "python"],
    "langgraph": ["agents", "llm", "python"],
    "llama-index": ["llamaindex", "llm", "rag", "python"],
    "llamaindex": ["llamaindex", "llm", "rag", "python"],
    # evals
    "ragas": ["llm evals", "rag"],
    "deepeval": ["llm evals"],
    "promptfoo": ["llm evals"],
    "langsmith": ["llm evals", "llm", "monitoring"],
    "rouge-score": ["llm evals"],
    "rapidfuzz": ["llm evals"],
    "evaluate": ["llm evals"],
    "pytest": ["testing"],
    # structured outputs
    "pydantic": ["structured outputs"],
    "pydantic-core": ["structured outputs"],
    "instructor": ["structured outputs", "llm"],
    "outlines": ["structured outputs", "llm"],
    # backend / data
    "fastapi": ["fastapi", "python", "rest api"],
    "uvicorn": ["fastapi", "python"],
    "starlette": ["fastapi", "python"],
    "flask": ["flask", "python"],
    "django": ["django", "python"],
    "sqlalchemy": ["sql", "python"],
    "psycopg2": ["postgresql", "sql"],
    "psycopg2-binary": ["postgresql", "sql"],
    "asyncpg": ["postgresql", "sql"],
    "prisma": ["sql", "typescript"],
    "redis": ["redis"],
    "celery": ["celery"],
    "kafka-python": ["kafka"],
    "confluent-kafka": ["kafka"],
    "supabase": ["supabase", "postgresql", "sql"],
    "streamlit": ["streamlit", "python"],
    "gradio": ["gradio", "python"],
    "pandas": ["pandas", "python"],
    "numpy": ["numpy", "python"],
    "scikit-learn": ["scikit-learn", "python"],
    "lightgbm": ["scikit-learn", "python"],
    "xgboost": ["scikit-learn", "python"],
    "torch": ["pytorch", "deep learning", "python"],
    "pytorch": ["pytorch", "deep learning", "python"],
    "tensorflow": ["tensorflow", "deep learning", "python"],
    "transformers": ["transformers", "deep learning", "python"],
    "huggingface-hub": ["huggingface", "transformers"],
    "vllm": ["inference", "llm", "python"],
    "llama-cpp-python": ["inference", "llm", "python"],
    # infra
    "docker": ["docker"],
    "kubernetes": ["kubernetes"],
    "boto3": ["aws", "python"],
    "google-cloud-storage": ["gcp", "python"],
    "prometheus-client": ["monitoring", "python"],
    "opentelemetry-api": ["monitoring"],
    # frontend
    "react": ["react", "javascript"],
    "next": ["next.js", "react", "javascript"],
    "typescript": ["typescript", "javascript"],
    "tailwindcss": ["tailwind css", "css"],
    "express": ["express", "javascript", "node.js"],
    "zod": ["typescript", "structured outputs"],
    # java / maven / gradle
    "spring-boot-starter-web": ["spring boot", "java", "rest api"],
    "spring-boot-starter-webflux": ["spring boot", "java", "rest api"],
    "spring-boot-starter-data-jpa": ["spring boot", "java", "sql"],
    "spring-boot-starter-jdbc": ["spring boot", "java", "sql"],
    "spring-boot-starter-test": ["spring boot", "java", "testing"],
    "spring-boot-starter": ["spring boot", "java"],
    "spring-boot": ["spring boot", "java"],
    "postgresql": ["postgresql", "sql"],
    "mysql-connector-java": ["mysql", "sql"],
    "hibernate-core": ["sql", "java"],
    "junit-jupiter": ["testing", "java"],
    "junit-jupiter-api": ["testing", "java"],
    "junit": ["testing", "java"],
    "mockito-core": ["testing", "java"],
    "lombok": ["java"],
    "jackson-databind": ["java", "rest api"],
    # go
    "gin": ["go", "rest api"],
    "echo": ["go", "rest api"],
    "fiber": ["go", "rest api"],
    "chi": ["go", "rest api"],
    "cobra": ["go"],
    "viper": ["go"],
    "gorm": ["go", "sql"],
    "pgx": ["go", "postgresql", "sql"],
    "testify": ["go", "testing"],
    "zap": ["go"],
    # rust
    "axum": ["rust", "rest api"],
    "actix-web": ["rust", "rest api"],
    "tokio": ["rust"],
    "serde": ["rust"],
    "serde-json": ["rust"],
    "diesel": ["rust", "sql"],
    "clap": ["rust"],
    "reqwest": ["rust", "rest api"],
    "tracing": ["rust"],
    "anyhow": ["rust"],
    "thiserror": ["rust"],
}

# Build a fast alias -> canonical lookup.
_ALIAS_TO_CANON: dict[str, str] = {}
for _canon, _aliases in SKILLS.items():
    _ALIAS_TO_CANON[_canon] = _canon
    for _a in _aliases:
        _ALIAS_TO_CANON[_a.lower()] = _canon

# A skill may end a sentence ("Built with Python."), but a bare prefix must not
# match the first half of a dotted name ("node" inside "node.js").
_TOKEN_PREFIX = r"(?<![\w+#.-])"
_TOKEN_SUFFIX = r"(?![\w+#-])(?!\.\w)"

# Pre-compiled regex per alias, longest first so "next.js" wins over "js".
_ALIAS_PATTERNS: list[tuple[re.Pattern[str], str]] = sorted(
    (
        (re.compile(_TOKEN_PREFIX + re.escape(alias) + _TOKEN_SUFFIX, re.IGNORECASE), canon)
        for alias, canon in _ALIAS_TO_CANON.items()
    ),
    key=lambda pair: len(pair[0].pattern),
    reverse=True,
)

# --- context rules for ambiguous words -------------------------------------

# "token embeddings", "positional embeddings", "embedding layer" are neural-net
# internals, not the retrieval/vector skill. This is deliberately sentence-scoped:
# a token-embedding sentence next to a retrieval sentence must not be credited.
_EMB_TOKEN_CONTEXT = re.compile(
    r"(?i)\b(?:token|positional|patch|input|output|learned)\s+embeddings?\b"
    r"|\bembeddings?\s+(?:layer|dimension|size|matrix|weights|table|tensor|dropout)\b"
)
# Phrases that describe *search* embeddings rather than model internals. Generic
# "embedding model"/"embedder" counts; a bare vector-store name does not when the
# same sentence is also talking about token embeddings.
_EMB_DOC_CONTEXT = re.compile(
    r"(?i)\b(?:(?:document|text|sentence|passage|query)\s+embeddings?"
    r"|embedding\s+model|embedding\s+space|embedding\s+pass|embedder"
    r"|sentence[- ]transformers?|minilm|all[- ]minilm|text[- ]embedding(?:-3)?"
    r"|bge[- ]?(?:small|base|large)?|e5[- ](?:small|base|large)"
    r"|openai\s+embeddings?|vector\s+embeddings?)\b"
)
# Explicit search wording, used even when the README never says "embedding".
_EMB_SEARCH = re.compile(
    r"(?i)\b(?:semantic\s+search|vector\s+search|dense\s+retrieval|nearest\s+neighbor"
    r"|(?:document|text|sentence|passage|query)\s+embeddings?"
    r"|embedding\s+model|embedding\s+space|embedding\s+pass|embedder"
    r"|sentence[- ]transformers?|minilm|all[- ]minilm|text[- ]embedding(?:-3)?"
    r"|bge[- ]?(?:small|base|large)?|e5[- ](?:small|base|large)"
    r"|openai\s+embeddings?|vector\s+embeddings?)\b"
)
_RETRIEVAL = re.compile(
    r"(?i)\b(?:retrieval|semantic\s+search|vector\s+search|dense\s+retrieval"
    r"|vector\s+(?:database|db|store|index)"
    r"|faiss|chroma(?:db)?|pgvector|qdrant|weaviate|pinecone|nearest\s+neighbor"
    r"|recommend\w*)\b"
)
_SENTENCE_BOUNDARY = re.compile(r"(?<=[.!?])\s+|\n+")
# Sentences that describe the future, an upstream system, or a non-goal. They are
# not evidence that *this* repo implements a skill.
_HYPOTHETICAL = re.compile(
    r"(?i)\b(?:would|could|might|planned|plan to|roadmap|future work|in future|"
    r"does not|doesn't|do not|don't|is not|are not|not used|not use|never uses?|"
    r"without|not implemented|no support|lacks|no embeddings?|"
    r"consumes?\b.{0,60}\bover\s+http|powered by|wraps?|client for|demo only)\b"
)


def _split_name_words(text: str) -> str:
    """Repos put skills in names: agent-eval, llm-router, rag-eval-harness."""
    return re.sub(r"[-_/]+", " ", text or "")


def _sentences(text: str) -> list[str]:
    return [part.strip() for part in _SENTENCE_BOUNDARY.split(text or "") if part.strip()]


def _embeddings_hit(text: str) -> bool:
    """True only for *search* embeddings, not transformer internals.

    The old check used a ±120-character window, which mixed a token-embedding
    sentence with a neighbouring retrieval sentence and credited the repo for
    semantic search it never did. Evidence is now sentence-scoped and requires:

    1. an explicit retrieval phrase in the same sentence (semantic search, FAISS,
       pgvector, nearest neighbour, ...);
    2. no token/positional/embedding-layer wording, unless the same sentence also
       names a document/text/sentence embedding model (sentence-transformers,
       MiniLM, text-embedding-3, ...).

    Dependency evidence is handled separately by ``dependency_skills`` and is not
    subject to this heuristic.
    """
    for sentence in _sentences(text):
        if is_hypothetical(sentence):
            continue
        token_context = bool(_EMB_TOKEN_CONTEXT.search(sentence))
        if _EMB_SEARCH.search(sentence) and not token_context:
            return True
        if not re.search(r"(?i)\bembeddings?\b", sentence):
            continue
        if not _RETRIEVAL.search(sentence):
            continue
        if token_context and not _EMB_DOC_CONTEXT.search(sentence):
            continue
        return True
    return False


# An "evaluation" of a vision model is not "LLM evals". Require either explicit
# LLM-eval terminology or an LLM/RAG/agent context near the word.
_LLM_EVAL_EXPLICIT = re.compile(
    r"(?i)\b(?:llm[- ]?as[- ]judge|llm\s+evals?|eval\s+harness|evaluation\s+harness|"
    r"golden\s+set|red[- ]team\w*|promptfoo|deepeval|ragas|regression\s+gate|"
    r"llm\s+evaluation)\b"
)
_LLM_CONTEXT = re.compile(
    r"(?i)\b(?:llm|large\s+language|rag|retrieval|agent|prompt|transformer|embedding|"
    r"generation|inference|fine[- ]?tun\w*|model)\b"
)
_EVAL_WORD = re.compile(r"(?i)\b(?:eval\w*|evaluat\w*|benchmark\w*)\b")


def _llm_evals_hit(text: str) -> bool:
    text = text or ""
    if _LLM_EVAL_EXPLICIT.search(text):
        return True
    for match in _EVAL_WORD.finditer(text):
        window = text[max(0, match.start() - 120) : match.end() + 120]
        if _LLM_CONTEXT.search(window):
            return True
    return False


def _closure(skills: Iterable[str], depth: int = 3) -> set[str]:
    out = set(skills)
    frontier = set(out)
    for _ in range(depth):
        nxt: set[str] = set()
        for skill in frontier:
            for implied in IMPLIES.get(skill, []):
                if implied not in out:
                    out.add(implied)
                    nxt.add(implied)
        if not nxt:
            break
        frontier = nxt
    return out


def extract_skills(text: str, *, strict: bool = True) -> list[str]:
    """Return canonical skills mentioned in free text.

    ``strict=True`` is for *project evidence*: ambiguous words ("token
    embeddings") are rejected unless context supports the skill. ``strict=False``
    is for a job description, where "embeddings" is the employer's own wording.
    """
    if not text:
        return []
    haystack = f"{text}\n{_split_name_words(text)}"
    found: set[str] = set()
    for pattern, canon in _ALIAS_PATTERNS:
        if pattern.search(haystack):
            found.add(canon)
    if "llm evals" in found and strict and not _llm_evals_hit(haystack):
        found.discard("llm evals")
    result = _closure(found)
    # Closure can re-add embeddings via "vector database"/"semantic search", even
    # when the only embedding mention was model internals. Re-check after closure.
    if "embeddings" in result and strict and not _embeddings_hit(haystack):
        result.discard("embeddings")
    return sorted(result)


def mentions_skill(text: str, skill: str, *, strict: bool = True) -> bool:
    """Whole-phrase match with the same context rules as :func:`extract_skills`."""
    text = text or ""
    canon = _ALIAS_TO_CANON.get((skill or "").lower(), (skill or "").lower())
    if canon == "embeddings":
        return _embeddings_hit(text) if strict else bool(
            re.search(r"(?i)\bembeddings?\b", text)
        )
    if canon == "llm evals" and strict:
        return _llm_evals_hit(text)
    haystack = f"{text}\n{_split_name_words(text)}"
    return any(
        re.search(_TOKEN_PREFIX + re.escape(alias) + _TOKEN_SUFFIX, haystack, re.I)
        for alias in aliases_for(canon)
    )


def canonicalize(terms: Iterable[str]) -> list[str]:
    """Map a list of free-form requirement strings to canonical skills where possible."""
    out: set[str] = set()
    for term in terms:
        term = (term or "").strip().lower()
        if not term:
            continue
        if "embedding" in term:
            # The JD is authoritative: "Understanding of embeddings" is the skill.
            out.add("embeddings")
            continue
        canon = _ALIAS_TO_CANON.get(term)
        if canon:
            out.add(canon)
            continue
        hits = extract_skills(term, strict=False)
        if hits:
            out.update(hits)
        else:
            out.add(term)  # keep unknown requirements as literal text
    return sorted(_closure(out))


def aliases_for(skill: str) -> list[str]:
    canon = _ALIAS_TO_CANON.get(skill.lower(), skill.lower())
    return [canon, *SKILLS.get(canon, [])]


# --- dependency evidence ----------------------------------------------------

_REQ_NAME = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9_.\-]*)")


def _norm_pkg(name: str) -> str:
    name = name.strip().lower()
    name = re.sub(r"\[.*?\]", "", name)
    name = name.split(";")[0].split("=")[0].split(">")[0].split("<")[0].split("~")[0]
    name = re.sub(r"[-_.]+", "-", name).strip("-")
    return name


_DEP_LOOKUP: dict[str, list[str]] = {}
for _lib, _skills in DEPENDENCY_SKILLS.items():
    _DEP_LOOKUP.setdefault(_norm_pkg(_lib), []).extend(_skills)


def _requirements_names(text: str) -> list[str]:
    names: list[str] = []
    for raw in (text or "").splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line or line.startswith(("-", "git+", "http")):
            continue
        match = _REQ_NAME.match(line)
        if match:
            names.append(_norm_pkg(match.group(1)))
    return names


def _pyproject_names(text: str) -> list[str]:
    names: list[str] = []
    try:
        import tomllib  # Python 3.11+

        data = tomllib.loads(text or "")
        project = data.get("project", {})
        for dep in project.get("dependencies", []) or []:
            names.append(_norm_pkg(str(dep)))
        for group in (project.get("optional-dependencies", {}) or {}).values():
            for dep in group or []:
                names.append(_norm_pkg(str(dep)))
        poetry = data.get("tool", {}).get("poetry", {})
        for key in ("dependencies", "dev-dependencies"):
            names.extend(_norm_pkg(k) for k in (poetry.get(key, {}) or {}))
    except Exception:
        # Regex fallback for older Pythons / odd files.
        for match in re.finditer(r"[\"']([A-Za-z0-9][A-Za-z0-9_.\-]*)[\"']", text or ""):
            names.append(_norm_pkg(match.group(1)))
    return names


def _package_json_names(text: str) -> list[str]:
    import json

    try:
        data = json.loads(text or "{}")
    except json.JSONDecodeError:
        return []
    names: list[str] = []
    for key in ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies"):
        names.extend(_norm_pkg(str(k)) for k in (data.get(key, {}) or {}))
    return names


def _pom_names(text: str) -> list[str]:
    """Maven artifactIds. Group ids add nothing skill-wise, so they are ignored."""
    return [
        _norm_pkg(match.group(1))
        for match in re.finditer(r"<artifactId>\s*([^<]+?)\s*</artifactId>", text or "")
    ]


def _gradle_names(text: str) -> list[str]:
    """Gradle dependency coordinates such as ``group:artifact:version``."""
    names: list[str] = []
    pattern = re.compile(
        r"(?:implementation|api|compileOnly|runtimeOnly|testImplementation|"
        r"testRuntimeOnly|kapt|annotationProcessor)\s*(?:\(\s*)?['\"]([^'\"]+)['\"]"
    )
    for match in pattern.finditer(text or ""):
        parts = [part.strip() for part in match.group(1).split(":") if part.strip()]
        if parts:
            names.append(_norm_pkg(parts[1] if len(parts) >= 2 else parts[0]))
    return names


def _cargo_names(text: str) -> list[str]:
    """Dependency names from Cargo.toml without requiring Python 3.11's tomllib."""
    names: list[str] = []
    in_dependency_table = False
    crate_table = False
    for raw in (text or "").splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        if line.startswith("["):
            table = line.strip("[]").strip().lower()
            suffix = re.search(
                r"(?:^|[.-])dependencies(?:\.([A-Za-z0-9_-]+))?$", table
            )
            in_dependency_table = suffix is not None
            crate_table = bool(in_dependency_table and suffix.group(1))
            if crate_table:
                # [dependencies.serde] names the crate in the table header.
                names.append(_norm_pkg(suffix.group(1)))
            continue
        if not in_dependency_table or crate_table:
            continue
        dep = re.match(r"^([A-Za-z0-9_-]+)\s*=", line)
        if dep:
            names.append(_norm_pkg(dep.group(1)))
    return names


def _go_module_name(path: str) -> str:
    """Last path segment, skipping a semantic-import version like ``/v5``."""
    segments = [segment for segment in (path or "").split("/") if segment]
    if not segments:
        return ""
    name = segments[-1]
    if re.fullmatch(r"v\d+", name) and len(segments) >= 2:
        name = segments[-2]
    return _norm_pkg(name)


def _go_names(text: str) -> list[str]:
    """Module paths from ``require`` lines and ``require ( ... )`` blocks."""
    names: list[str] = []
    in_block = False
    for raw in (text or "").splitlines():
        line = raw.split("//", 1)[0].strip()
        if not line:
            continue
        if line.startswith("require ("):
            in_block = True
            continue
        if in_block and line == ")":
            in_block = False
            continue
        if in_block:
            parts = line.split()
        elif line.startswith("require "):
            parts = line[len("require ") :].split()
        else:
            continue
        if not parts or parts[0] in {"(", ")", "go", "toolchain"}:
            continue
        name = _go_module_name(parts[0])
        if name:
            names.append(name)
    return names


_LANG_BY_MANIFEST = {
    "pom.xml": "java",
    "build.gradle": "java",
    "go.mod": "go",
    "Cargo.toml": "rust",
}


def _manifest_names(path: str, text: str) -> list[str]:
    name = path.rsplit("/", 1)[-1]
    if name == "requirements.txt":
        return _requirements_names(text)
    if name == "pyproject.toml":
        return _pyproject_names(text)
    if name == "package.json":
        return _package_json_names(text)
    if name == "pom.xml":
        return _pom_names(text)
    if name == "build.gradle":
        return _gradle_names(text)
    if name == "go.mod":
        return _go_names(text)
    if name == "Cargo.toml":
        return _cargo_names(text)
    return _requirements_names(text)


def dependency_skills(files: dict[str, str]) -> tuple[list[str], list[str], list[str]]:
    """Parse dependency manifests into (libraries, canonical skills, evidence lines).

    Supports ``requirements.txt``, ``pyproject.toml``, ``package.json``,
    ``pom.xml``, ``build.gradle``, ``go.mod`` and ``Cargo.toml``. Returns only
    canonical skills that the dependency map recognises, plus human-readable
    evidence such as ``"embeddings <- sentence-transformers (requirements.txt)"``.
    Unknown ecosystems fall back to requirements-style line parsing.
    """
    libraries: list[str] = []
    skills: set[str] = set()
    evidence: list[str] = []
    seen: set[str] = set()
    for path, text in (files or {}).items():
        names = _manifest_names(path, text)
        lang = _LANG_BY_MANIFEST.get(path.rsplit("/", 1)[-1])
        if lang:
            skills.add(lang)
            evidence.append(f"{lang} <- {path}")
        for name in names:
            if not name or name in seen:
                continue
            seen.add(name)
            libraries.append(name)
            for skill in _DEP_LOOKUP.get(name, []):
                skills.add(skill)
                evidence.append(f"{skill} <- {name} ({path})")
    return sorted(libraries), sorted(_closure(skills)), sorted(dict.fromkeys(evidence))


def is_hypothetical(sentence: str) -> bool:
    """True when a README sentence describes a non-goal / upstream system."""
    plain = re.sub(r"[*_`~]+", "", sentence or "")
    return bool(_HYPOTHETICAL.search(plain))
