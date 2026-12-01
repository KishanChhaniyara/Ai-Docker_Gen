#!/usr/bin/env python3
"""Generate Dockerfiles for multiple languages using a local LLM via Ollama.

Examples:
    python generate_dockerfile.py --language python
    python generate_dockerfile.py --language node --framework express --port 3000
    python generate_dockerfile.py --project-dir ./my-app          # auto-detect language
    python generate_dockerfile.py                                 # interactive mode
"""

import argparse
import re
import sys
from pathlib import Path

import ollama

DEFAULT_MODEL = "llama3.2"

# Per-language hints that steer the model toward idiomatic, production-ready images.
LANGUAGES = {
    "python": "Use an official python slim image, install deps from requirements.txt with --no-cache-dir, "
              "set PYTHONDONTWRITEBYTECODE=1 and PYTHONUNBUFFERED=1.",
    "node": "Use an official node LTS alpine image, copy package*.json first, run `npm ci --omit=dev`.",
    "java": "Use a multi-stage build: Maven (eclipse-temurin JDK) to build the jar, eclipse-temurin JRE to run it.",
    "go": "Use a multi-stage build: golang image to build a static binary (CGO_ENABLED=0), "
          "then distroless or alpine for the final image.",
    "rust": "Use a multi-stage build: rust image with cargo build --release, then debian slim for runtime.",
    "ruby": "Use an official ruby slim image, install gems with bundler (without development/test groups).",
    "php": "Use an official php-fpm or php-apache image, install composer dependencies with --no-dev.",
    "dotnet": "Use a multi-stage build: mcr.microsoft.com/dotnet/sdk to publish, mcr.microsoft.com/dotnet/aspnet to run.",
}

# Files that identify a project's language, checked in order.
DETECTION_FILES = [
    ("package.json", "node"),
    ("requirements.txt", "python"),
    ("pyproject.toml", "python"),
    ("go.mod", "go"),
    ("Cargo.toml", "rust"),
    ("pom.xml", "java"),
    ("build.gradle", "java"),
    ("Gemfile", "ruby"),
    ("composer.json", "php"),
    ("*.csproj", "dotnet"),
]

# Small dependency/build files worth showing the model so the Dockerfile matches the project.
CONTEXT_FILES = [pattern for pattern, _ in DETECTION_FILES] + ["package-lock.json", "go.sum", ".dockerignore"]
MAX_CONTEXT_CHARS = 8000


def detect_language(project_dir: Path) -> str | None:
    for pattern, language in DETECTION_FILES:
        if any(project_dir.glob(pattern)):
            return language
    return None


def project_context(project_dir: Path | None) -> str:
    """Return the contents of the project's manifest files, skipping large ones like lockfiles."""
    if not project_dir:
        return ""
    sections = []
    for pattern in CONTEXT_FILES:
        for path in sorted(project_dir.glob(pattern)):
            text = path.read_text(errors="replace")
            if len(text) <= MAX_CONTEXT_CHARS:
                sections.append(f'<file path="{path.name}">\n{text}\n</file>')
    return "\n".join(sections)


def ensure_model(model: str) -> None:
    """Pull the model if it isn't available locally."""
    try:
        installed = {m.model for m in ollama.list().models}
    except Exception as exc:  # connection refused, etc.
        sys.exit(f"Could not reach Ollama ({exc}). Start it with `ollama serve`.")

    if model in installed or f"{model}:latest" in installed:
        return
    print(f"Model '{model}' not found locally, pulling it (one-time download)...")
    for progress in ollama.pull(model, stream=True):
        if progress.status:
            print(f"\r  {progress.status:<60}", end="", flush=True)
    print()


def build_prompt(language: str, framework: str | None, port: int | None, extra: str | None, context: str) -> str:
    lines = [
        f"Write a production-ready Dockerfile for a {language} application"
        + (f" using {framework}" if framework else "") + ".",
        f"Guidelines: {LANGUAGES.get(language, 'Follow Docker best practices for this language.')}",
        "General requirements:",
        "- Pin a specific base image version tag (no `latest`).",
        "- Order layers to maximise build cache (dependencies before source code).",
        "- Run the application as a non-root user.",
        "- Keep the final image small; use multi-stage builds where it helps.",
    ]
    if port:
        lines.append(f"- EXPOSE port {port}.")
    if extra:
        lines.append(f"- Additional requirements: {extra}")
    if context:
        lines.append("The project's build files are below; match their dependencies, entry points and versions.")
        lines.append(context)
    lines.append("Respond with ONLY the Dockerfile contents. Brief # comments are fine; no prose outside the file.")
    return "\n".join(lines)


def extract_dockerfile(text: str) -> str:
    """Strip markdown code fences if the model added them."""
    match = re.search(r"```(?:dockerfile|docker)?\s*\n(.*?)```", text, re.DOTALL | re.IGNORECASE)
    return (match.group(1) if match else text).strip() + "\n"


def generate(model: str, prompt: str) -> str:
    try:
        response = ollama.chat(
            model=model,
            messages=[
                {"role": "system", "content": "You are a senior DevOps engineer who writes secure, minimal Dockerfiles."},
                {"role": "user", "content": prompt},
            ],
            options={"temperature": 0.2},
        )
    except ollama.ResponseError as exc:
        sys.exit(f"Ollama error: {exc.error}")
    return extract_dockerfile(response.message.content)


def prompt_language() -> str:
    names = list(LANGUAGES)
    for i, name in enumerate(names, 1):
        print(f"  {i}. {name}")
    choice = input("Choose a language (number or name): ").strip().lower()
    if choice.isdigit() and 1 <= int(choice) <= len(names):
        return names[int(choice) - 1]
    return choice


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate a Dockerfile with a local Ollama model.")
    parser.add_argument("-l", "--language", help=f"One of: {', '.join(LANGUAGES)} (others are attempted too)")
    parser.add_argument("-d", "--project-dir", type=Path, help="Project directory to auto-detect the language from")
    parser.add_argument("-f", "--framework", help="Framework, e.g. flask, django, express, spring-boot")
    parser.add_argument("-p", "--port", type=int, help="Port the app listens on")
    parser.add_argument("-e", "--extra", help="Extra free-form requirements for the Dockerfile")
    parser.add_argument("-m", "--model", default=DEFAULT_MODEL, help=f"Ollama model (default: {DEFAULT_MODEL})")
    parser.add_argument("-o", "--output", type=Path, help="Output path (default: <project-dir>/Dockerfile or ./Dockerfile)")
    parser.add_argument("--stdout", action="store_true", help="Print the Dockerfile instead of writing a file")
    parser.add_argument("--force", action="store_true", help="Overwrite an existing Dockerfile without asking")
    args = parser.parse_args()

    language = args.language.lower() if args.language else None
    if not language and args.project_dir:
        language = detect_language(args.project_dir)
        if language:
            print(f"Detected language: {language}")
    if not language:
        if not sys.stdin.isatty():
            sys.exit("Could not detect the language; pass --language (no terminal to prompt on).")
        language = prompt_language()

    ensure_model(args.model)
    print(f"Generating Dockerfile for {language} with {args.model}...")
    prompt = build_prompt(language, args.framework, args.port, args.extra, project_context(args.project_dir))
    dockerfile = generate(args.model, prompt)

    if args.stdout:
        print(dockerfile)
        return

    output = args.output or (args.project_dir or Path(".")) / "Dockerfile"
    if output.exists() and not args.force and input(f"{output} exists. Overwrite? [y/N] ").strip().lower() != "y":
        print(dockerfile)
        return
    output.write_text(dockerfile)
    print(f"Wrote {output}")


if __name__ == "__main__":
    main()
