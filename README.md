# Dockerfile-gen

Generate production-ready Dockerfiles with an LLM. Two interchangeable backends share the same CLI:

- **`local-llm/`** — [Llama 3.2](https://ollama.com/library/llama3.2) running locally on [Ollama](https://ollama.com). No API keys, no cloud calls: your build files never leave your machine.
- **`hosted-llm/`** — any chat model deployed in [Azure AI Foundry](https://ai.azure.com) (GPT, Llama, Mistral, Phi, DeepSeek, ...), via the `azure-ai-inference` SDK. Better output quality from larger models.

## What it does

`generate_dockerfile.py` (in either folder) is a small CLI that:

1. **Figures out the language** — from `--language`, by auto-detecting it in `--project-dir`, or by asking you interactively.
2. **Reads your build files** — `requirements.txt`, `pyproject.toml`, `package.json`, `go.mod`, `Cargo.toml`, `pom.xml`, `build.gradle`, `Gemfile`, `composer.json`, `*.csproj`, plus `package-lock.json`, `go.sum` and `.dockerignore`, so the Dockerfile matches your real dependencies and versions. Files over 8,000 characters are skipped.
3. **Builds a prompt** with language-specific best practices and general hardening rules (see below).
4. **Calls the LLM** with temperature `0.2` for consistent output — Llama 3.2 through Ollama (pulled automatically if missing), or your Azure AI Foundry deployment.
5. **Writes the `Dockerfile`** — stripping any markdown fences the model adds — to `<project-dir>/Dockerfile` (or `./Dockerfile`), asking before it overwrites an existing file.

Supported languages: `python`, `node`, `java`, `go`, `rust`, `ruby`, `php`, `dotnet` (other languages are attempted with generic best practices).

## Project layout

```
.
├── local-llm/
│   ├── generate_dockerfile.py   # CLI using Ollama + Llama 3.2
│   └── requirements.txt         # ollama Python client
├── hosted-llm/
│   ├── generate_dockerfile.py   # CLI using Azure AI Foundry models
│   └── requirements.txt         # azure-ai-inference SDK
└── .github/workflows/
    ├── generate-dockerfile.yml        # GitHub Actions: local-llm (Ollama on the runner)
    └── generate-dockerfile-azure.yml  # GitHub Actions: hosted-llm (Azure AI)
```

## How to run it

### Prerequisites

- Python 3.10+
- [Ollama](https://ollama.com/download) installed and running

### Setup

```bash
# 1. Start Ollama and fetch the model (the script will also pull it on first run)
ollama serve            # skip if the Ollama app is already running
ollama pull llama3.2

# 2. Install the Python dependency in a virtual environment
python3 -m venv .venv
source .venv/bin/activate
pip install -r local-llm/requirements.txt
```

### Usage

```bash
# Auto-detect the language from a project and write ./my-app/Dockerfile
python local-llm/generate_dockerfile.py --project-dir ./my-app

# Specify language, framework and port
python local-llm/generate_dockerfile.py -l node -f express -p 3000

# Print to the terminal instead of writing a file
python local-llm/generate_dockerfile.py -d ./my-app --stdout

# Interactive mode (pick a language from a menu)
python local-llm/generate_dockerfile.py
```

| Option | Description |
| --- | --- |
| `-l, --language` | Target language (see list above) |
| `-d, --project-dir` | Project directory to auto-detect the language and read build files from |
| `-f, --framework` | Framework, e.g. `flask`, `django`, `express`, `spring-boot` |
| `-p, --port` | Port to `EXPOSE` |
| `-e, --extra` | Extra free-form requirements |
| `-m, --model` | Ollama model (default: `llama3.2`) |
| `-o, --output` | Output path (default: `<project-dir>/Dockerfile` or `./Dockerfile`) |
| `--stdout` | Print instead of writing a file |
| `--force` | Overwrite an existing Dockerfile without asking |

### Using Azure AI Foundry instead (`hosted-llm/`)

1. In [Azure AI Foundry](https://ai.azure.com), deploy a chat model (e.g. `gpt-4o`, `Llama-3.3-70B-Instruct`, `Mistral-Large`).
2. Copy the resource's **Azure AI model inference endpoint** and **key**.
3. Run:

```bash
pip install -r hosted-llm/requirements.txt

export AZURE_AI_ENDPOINT="https://<resource>.services.ai.azure.com/models"
export AZURE_AI_API_KEY="<key>"
export AZURE_AI_MODEL="gpt-4o"        # your deployment name (or pass --model)

python hosted-llm/generate_dockerfile.py --project-dir ./my-app
```

All options in the table above work the same; `--model` takes an Azure deployment name.

### Run it from GitHub Actions

The **Generate Dockerfile** workflow (`.github/workflows/generate-dockerfile.yml`) can be started from the repository's **Actions** tab → **Run workflow**. It installs Ollama on the runner, caches the model between runs, generates a Dockerfile for the repository, and shows the result in the job summary. Inputs: language (or `auto`), port, extra requirements and model.

The **Generate Dockerfile (Azure AI)** workflow (`.github/workflows/generate-dockerfile-azure.yml`) does the same with `hosted-llm/`. Set it up under **Settings → Secrets and variables → Actions**:

| Name | Kind | Value |
| --- | --- | --- |
| `AZURE_AI_ENDPOINT` | Secret | `https://<resource>.services.ai.azure.com/models` |
| `AZURE_AI_API_KEY` | Secret | Your Azure AI key |
| `AZURE_AI_MODEL` | Variable | Default deployment name (can be overridden by the `model` input) |

The secrets are exposed only to the generation step, never to checkout or dependency installation.

## Security features

**In the tool itself**

- **Fully local inference (`local-llm`)** — the prompt (including your build files) is sent only to Ollama on `localhost`. No third-party API, no API keys or secrets to manage.
- **Secrets from the environment (`hosted-llm`)** — the Azure endpoint and key are read from environment variables, never hard-coded or written to disk; traffic goes over HTTPS to your own Azure resource, and Azure content-filter blocks are reported instead of silently producing a partial file.
- **Limited file access** — only the known manifest/build files listed above are read; application source code, `.env` files and other secrets are never sent to the model.
- **Size cap on context** — files over 8,000 characters (e.g. large lockfiles) are skipped.
- **No accidental overwrites** — an existing Dockerfile is only replaced after confirmation, or with `--force`.
- **Fails safely in automation** — if no language can be determined and there is no terminal, the script exits with an error instead of hanging on a prompt.

**In the GitHub Actions workflow**

- **Least-privilege token** — `permissions: contents: read`; the workflow cannot push or modify the repository.
- **No script injection** — workflow inputs are passed through environment variables, never interpolated directly into shell code, and arguments are built as a quoted bash array.
- **Input validation** — the port input must be numeric.
- **Bounded run time** — `timeout-minutes: 30`.
- **Manual trigger only** — `workflow_dispatch`, so it never runs on untrusted pull requests.

**In the generated Dockerfiles** (requested from the model in every prompt)

- Run the application as a **non-root user**.
- **Pinned base image tags** — never `latest`.
- **Minimal images** — slim/alpine/distroless bases and multi-stage builds so compilers and build tools don't ship to production.
- Production-only dependencies (`npm ci --omit=dev`, `composer --no-dev`, bundler without dev/test groups).

## Best practices followed

| Practice | How |
| --- | --- |
| Layer caching | Dependency manifests are copied and installed before the application source |
| Small images | Slim/alpine/distroless runtime images; multi-stage builds for Java, Go, Rust and .NET |
| Reproducible builds | Pinned base image versions; project versions taken from your actual build files |
| Language idioms | Per-language guidance, e.g. `PYTHONDONTWRITEBYTECODE`/`PYTHONUNBUFFERED` and `pip --no-cache-dir` for Python, static `CGO_ENABLED=0` binaries for Go, JDK-to-build / JRE-to-run for Java |
| Deterministic output | Low sampling temperature (`0.2`) |
| Clean output | Markdown fences stripped, so the file can be used directly |

## Limitations

Llama 3.2 (3B) is small and fast, but it **does not always follow every instruction** — for example, it may skip the non-root `USER`, install dependencies before copying `requirements.txt`, or pick an older base image. Always review the generated Dockerfile before using it, and consider:

- running a linter such as [hadolint](https://github.com/hadolint/hadolint): `hadolint Dockerfile`
- scanning the built image, e.g. with [Trivy](https://github.com/aquasecurity/trivy): `trivy image <image>`
- trying a larger local model for better results: `--model llama3.1:8b` or `--model qwen2.5-coder:7b`
