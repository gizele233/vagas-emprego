from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import httpx

PLATFORMS = (
    "gupy",
    "greenhouse",
    "lever",
    "ashby",
    "workable",
    "smartrecruiters",
)
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
SLUG_FIELDS = {
    "gupy": "subdomain",
    "greenhouse": "board_token",
    "lever": "site",
    "ashby": "board",
    "workable": "account",
    "smartrecruiters": "company_slug",
}
SLUG_PATTERN = re.compile(r"^[A-Za-z0-9._-]+$")


@dataclass
class ValidationReport:
    valid: list[str] = field(default_factory=list)
    invalid: list[tuple[str, int]] = field(default_factory=list)
    network_errors: list[str] = field(default_factory=list)


def load_config(
    project_root: Path | str | None = None,
    config_path: Path | str | None = None,
) -> dict[str, Any]:
    root = Path(project_root) if project_root else Path(__file__).resolve().parents[1]
    if config_path:
        candidates = [Path(config_path)]
    else:
        config_dir = root / "config"
        candidates = [
            config_dir / "ats_companies.json",
            config_dir / "ats_companies.example.json",
        ]

    selected = next((path for path in candidates if path.is_file()), None)
    if selected is None:
        attempted = ", ".join(str(path) for path in candidates)
        raise FileNotFoundError(f"Nenhum arquivo de configuração encontrado: {attempted}")

    with selected.open(encoding="utf-8") as config_file:
        config = json.load(config_file)
    if not isinstance(config, dict):
        raise ValueError(f"A configuração precisa ser um objeto JSON: {selected}")
    print(f"Configuração carregada: {selected}")
    return config


def extract_slugs(config: dict[str, Any]) -> dict[str, list[str]]:
    slugs_by_platform: dict[str, list[str]] = {}
    for platform in PLATFORMS:
        entries = config.get(platform, [])
        if not isinstance(entries, list):
            raise ValueError(f"A configuração '{platform}' precisa ser uma lista.")
        slugs = []
        seen: set[str] = set()
        field_name = SLUG_FIELDS[platform]
        for entry in entries:
            if isinstance(entry, str):
                slug = entry.strip()
            elif isinstance(entry, dict):
                slug = str(entry.get(field_name, entry.get("slug", ""))).strip()
            else:
                continue
            if slug and slug not in seen:
                slugs.append(slug)
                seen.add(slug)
        slugs_by_platform[platform] = slugs
    return slugs_by_platform


def _url_for(platform: str, slug: str) -> str:
    if not SLUG_PATTERN.fullmatch(slug):
        raise ValueError(f"Slug contém caracteres inválidos: {slug}")
    if platform == "gupy":
        return f"https://{slug}.gupy.io/"
    if platform == "greenhouse":
        return f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs"
    if platform == "lever":
        return f"https://api.lever.co/v0/postings/{slug}?mode=json"
    if platform == "ashby":
        return f"https://api.ashbyhq.com/posting-api/job-board/{slug}"
    if platform == "workable":
        return f"https://apply.workable.com/api/v1/widget/accounts/{slug}"
    if platform == "smartrecruiters":
        return (
            "https://api.smartrecruiters.com/v1/companies/"
            f"{slug}/postings?limit=1"
        )
    raise ValueError(f"Plataforma não suportada: {platform}")


def validate_config_slugs(
    config: dict[str, Any],
    *,
    platforms: tuple[str, ...] | None = None,
    http_get: Callable[..., httpx.Response] | None = None,
    sleep_fn: Callable[[float], None] | None = None,
    progress: Callable[[str], None] = print,
) -> dict[str, ValidationReport]:
    get = http_get or httpx.get
    sleep = sleep_fn or time.sleep
    slugs_by_platform = extract_slugs(config)
    selected_platforms = platforms or PLATFORMS
    unsupported = set(selected_platforms) - set(PLATFORMS)
    if unsupported:
        raise ValueError(f"Plataformas não suportadas: {', '.join(sorted(unsupported))}")
    report = {platform: ValidationReport() for platform in PLATFORMS}
    requests = [
        (platform, slug)
        for platform in selected_platforms
        for slug in slugs_by_platform[platform]
    ]
    total = len(requests)

    if total == 0:
        progress("Nenhum slug ATS configurado.")
        return report

    for index, (platform, slug) in enumerate(requests, start=1):
        progress(f"[{index}/{total}] Validando {platform}: {slug}")
        try:
            url = _url_for(platform, slug)
            response = get(
                url,
                headers={"User-Agent": USER_AGENT},
                timeout=6,
            )
        except (httpx.RequestError, ValueError) as error:
            if isinstance(error, ValueError):
                report[platform].invalid.append((slug, 0))
                progress(f"[Inválido na configuração] {platform}: {slug}")
            else:
                report[platform].network_errors.append(slug)
                progress(f"[Erro de rede] {platform}: {slug} ({error})")
        else:
            valid_response = response.status_code == 200
            if valid_response and platform in {"workable", "smartrecruiters"}:
                try:
                    payload = response.json()
                except ValueError:
                    payload = None
                if platform == "workable":
                    valid_response = (
                        isinstance(payload, dict)
                        and isinstance(payload.get("jobs"), list)
                        and bool(payload.get("name"))
                    )
                else:
                    valid_response = (
                        isinstance(payload, dict)
                        and isinstance(payload.get("content"), list)
                        and isinstance(payload.get("totalFound"), int)
                    )
            if valid_response:
                report[platform].valid.append(slug)
                progress(f"[Válido] {platform}: {slug}")
            else:
                report[platform].invalid.append((slug, response.status_code))
                progress(
                    f"[Inválido/Migrado] {platform}: {slug} "
                    f"(HTTP {response.status_code})"
                )
        if index < total:
            sleep(0.5)

    return report


def print_report(reports: dict[str, ValidationReport]) -> None:
    print("\nResumo da validação")
    for platform in PLATFORMS:
        report = reports[platform]
        print(f"\n{platform.title()}:")
        print(f"  Válidos ({len(report.valid)}): {', '.join(report.valid) or '-'}")
        invalid = [f"{slug} (HTTP {status})" for slug, status in report.invalid]
        print(f"  Inválidos/migrados ({len(invalid)}): {', '.join(invalid) or '-'}")
        print(
            f"  Erros de rede ({len(report.network_errors)}): "
            f"{', '.join(report.network_errors) or '-'}"
        )


def filter_config_to_valid_slugs(
    config: dict[str, Any],
    reports: dict[str, ValidationReport],
    platforms: tuple[str, ...] | None = None,
) -> dict[str, Any]:
    filtered = dict(config)
    for platform in platforms or PLATFORMS:
        valid = set(reports[platform].valid)
        field_name = SLUG_FIELDS[platform]
        kept_entries = []
        for entry in config.get(platform, []):
            if isinstance(entry, str):
                slug = entry.strip()
            elif isinstance(entry, dict):
                slug = str(entry.get(field_name, entry.get("slug", ""))).strip()
            else:
                continue
            if slug in valid:
                kept_entries.append(entry)
        filtered[platform] = kept_entries
    return filtered


def validate_and_save_config(
    config_path: Path | str,
    *,
    platforms: tuple[str, ...] | None = None,
    http_get: Callable[..., httpx.Response] | None = None,
    sleep_fn: Callable[[float], None] | None = None,
    progress: Callable[[str], None] = print,
) -> dict[str, Any]:
    path = Path(config_path)
    config = load_config(config_path=path)
    reports = validate_config_slugs(
        config,
        platforms=platforms,
        http_get=http_get,
        sleep_fn=sleep_fn,
        progress=progress,
    )
    filtered = filter_config_to_valid_slugs(config, reports, platforms)

    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as temporary_file:
            temporary_path = Path(temporary_file.name)
            json.dump(filtered, temporary_file, ensure_ascii=False, indent=2)
            temporary_file.write("\n")
        os.replace(temporary_path, path)
    finally:
        if temporary_path and temporary_path.exists():
            temporary_path.unlink()

    print_report(reports)
    print(f"Configuração atualizada: {path}")
    return filtered


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Valida slugs públicos dos quadros ATS configurados."
    )
    parser.add_argument(
        "--config",
        type=Path,
        help="Arquivo JSON de slugs (por padrão, procura config local e depois example).",
    )
    parser.add_argument(
        "--platform",
        choices=PLATFORMS,
        action="append",
        help="Validar e atualizar apenas esta plataforma; pode ser repetida.",
    )
    args = parser.parse_args()
    try:
        default_config = Path(__file__).resolve().parents[1] / "config" / "ats_companies.json"
        config_path = args.config or default_config
        if not config_path.exists():
            example_path = default_config.with_name("ats_companies.example.json")
            config = load_config(config_path=example_path)
            config_path.parent.mkdir(parents=True, exist_ok=True)
            with config_path.open("w", encoding="utf-8") as config_file:
                json.dump(config, config_file, ensure_ascii=False, indent=2)
                config_file.write("\n")
            print(f"Configuração inicial criada: {config_path}")
        validate_and_save_config(config_path, platforms=tuple(args.platform or ()))
    except (OSError, json.JSONDecodeError, ValueError) as error:
        print(f"Erro ao validar configuração: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())