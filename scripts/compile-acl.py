#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# dependencies = ["PyYAML>=6.0.3"]
# ///
"""Generate pomerium/config.yaml from folder-local .access.yaml files.

Supported .access.yaml forms:

  public: true

or

  public: false
  emails:
    - alice@example.com
  domains:
    - example.com
  email_wildcards:
    - "*@example.org"
    - "*@*.example.edu"
  domain_wildcards:
    - "*.example.net"

Unsupported patterns fail closed.
"""
from __future__ import annotations

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SITES = ROOT / "sites"
OUT = ROOT / "pomerium" / "config.yaml"
ACCESS_NAMES = {".access.yaml", ".access.yml"}

LIST_KEYS = {"emails", "domains", "email_wildcards", "domain_wildcards"}
REQUIRED_ENV = [
    "PUBLIC_BASE_URL",
    "AUTHENTICATE_SERVICE_URL",
    "IDP_CLIENT_ID",
    "IDP_CLIENT_SECRET",
    "SHARED_SECRET",
    "COOKIE_SECRET",
]


def read_env(path: Path) -> dict[str, str]:
    env: dict[str, str] = {}
    if not path.exists():
        raise SystemExit("Missing .env. Run: cp .env.example .env && ./scripts/init-secrets.sh")
    for raw in path.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        env[key.strip()] = value.strip().strip('"').strip("'")
    missing = [k for k in REQUIRED_ENV if not env.get(k)]
    if missing:
        raise SystemExit("Missing values in .env: " + ", ".join(missing))
    return env


def quote(s: str) -> str:
    return '"' + s.replace('\\', '\\\\').replace('"', '\\"') + '"'


def parse_access(path: Path) -> dict[str, object]:
    try:
        raw_data = yaml.safe_load(path.read_text()) or {}
    except yaml.YAMLError as exc:
        raise SystemExit(f"{path}: invalid YAML: {exc}") from exc
    if not isinstance(raw_data, dict):
        raise SystemExit(f"{path}: ACL must be a YAML mapping")

    unsupported = sorted(set(raw_data) - {"public", *LIST_KEYS})
    if unsupported:
        raise SystemExit(f"{path}: unsupported key(s): {', '.join(unsupported)}")

    data: dict[str, object] = {
        "public": False,
        "emails": [],
        "domains": [],
        "email_wildcards": [],
        "domain_wildcards": [],
    }

    if "public" in raw_data:
        if not isinstance(raw_data["public"], bool):
            raise SystemExit(f"{path}: public must be true or false")
        data["public"] = raw_data["public"]

    for key in LIST_KEYS:
        values = raw_data.get(key, [])
        if values is None:
            values = []
        if not isinstance(values, list) or not all(isinstance(value, str) for value in values):
            raise SystemExit(f"{path}: {key} must be a list of strings")
        data[key] = [value.lower() for value in values if value]
    return data


def folder_to_regex(folder: Path) -> str:
    rel = folder.relative_to(SITES).as_posix()
    if rel == ".":
        return r"^/.*$"
    escaped = "/" + re.escape(rel).replace("\\/", "/")
    return f"^{escaped}(/.*)?$"


def validate_item(kind: str, value: str, source: Path) -> None:
    if kind in {"emails", "domains"} and "*" in value:
        raise SystemExit(f"{source}: put wildcard value {value!r} under email_wildcards/domain_wildcards")
    if kind == "emails":
        if "@" not in value or value.startswith("@") or value.endswith("@"):
            raise SystemExit(f"{source}: invalid email {value!r}")
    if kind == "domains":
        if "@" in value or not value or value.startswith(".") or value.endswith("."):
            raise SystemExit(f"{source}: invalid domain {value!r}")
    if kind == "email_wildcards":
        if value.startswith("*@*.") and value.count("*") == 2:
            return
        if value.startswith("*@") and value.count("*") == 1:
            return
        raise SystemExit(f"{source}: unsupported email wildcard {value!r}; use *@domain or *@*.domain")
    if kind == "domain_wildcards":
        if value.startswith("*." ) and value.count("*") == 1:
            return
        raise SystemExit(f"{source}: unsupported domain wildcard {value!r}; use *.example.com")


def policy_rules(access: dict[str, object], source: Path) -> list[tuple[str, str, list[str]]]:
    emails = sorted(set(access["emails"]))  # type: ignore[arg-type]
    domains = sorted(set(access["domains"]))  # type: ignore[arg-type]
    email_wildcards = sorted(set(access["email_wildcards"]))  # type: ignore[arg-type]
    domain_wildcards = sorted(set(access["domain_wildcards"]))  # type: ignore[arg-type]

    for kind, values in [
        ("emails", emails),
        ("domains", domains),
        ("email_wildcards", email_wildcards),
        ("domain_wildcards", domain_wildcards),
    ]:
        for value in values:
            validate_item(kind, value, source)

    domain_exact = set(domains)
    domain_suffixes = set()
    for ew in email_wildcards:
        if ew.startswith("*@*."):
            domain_suffixes.add("." + ew[4:])
        elif ew.startswith("*@"):
            domain_exact.add(ew[2:])
    for dw in domain_wildcards:
        domain_suffixes.add(dw[1:])  # *.example.com -> .example.com

    rules: list[tuple[str, str, list[str]]] = []
    if emails:
        rules.append(("email", "in", emails))
    if domain_exact:
        rules.append(("domain", "in", sorted(domain_exact)))
    for suffix in sorted(domain_suffixes):
        rules.append(("domain", "ends_with", [suffix]))
    return rules


def append_policy(lines: list[str], access: dict[str, object], source: Path, indent: str = "    ") -> None:
    rules = policy_rules(access, source)
    if not rules:
        raise SystemExit(f"{source}: non-public ACL must allow at least one email/domain")
    lines.append(f"{indent}policy:")
    lines.append(f"{indent}  - allow:")
    lines.append(f"{indent}      or:")
    for criterion, op, values in rules:
        lines.append(f"{indent}        - {criterion}:")
        if op == "in":
            lines.append(f"{indent}            in:")
            for value in values:
                lines.append(f"{indent}              - {quote(value)}")
        else:
            lines.append(f"{indent}            {op}: {quote(values[0])}")


def main() -> int:
    env = read_env(ROOT / ".env")
    public_base = env["PUBLIC_BASE_URL"].rstrip("/")
    auth_url = env["AUTHENTICATE_SERVICE_URL"].rstrip("/")
    if public_base == auth_url:
        raise SystemExit(
            "Pomerium Core should not use the same URL for PUBLIC_BASE_URL and "
            "AUTHENTICATE_SERVICE_URL. Use e.g. https://auth-pages.example.com"
        )

    access_files = sorted(
        p for p in SITES.rglob(".access.*") if p.name in ACCESS_NAMES and p.is_file()
    )
    routes = []
    for access_file in access_files:
        folder = access_file.parent
        access = parse_access(access_file)
        routes.append((folder, access_file, access, folder_to_regex(folder)))

    # More-specific folders must be checked before the public catch-all route.
    routes.sort(key=lambda x: len(x[0].relative_to(SITES).parts), reverse=True)

    lines: list[str] = []
    lines.extend([
        "# Generated by ./scripts/compile-acl.py. Do not edit by hand.",
        "# Folder-local ACL source files are named .access.yaml.",
        "# This is intended to run behind Cloudflare Tunnel: public HTTPS -> local HTTP :8000.",
        "",
        "address: 127.0.0.1:8001",
        "insecure_server: true",
        f"authenticate_service_url: {quote(auth_url)}",
        "",
        "idp_provider: google",
        f"idp_client_id: {quote(env['IDP_CLIENT_ID'])}",
        f"idp_client_secret: {quote(env['IDP_CLIENT_SECRET'])}",
        "",
        f"shared_secret: {quote(env['SHARED_SECRET'])}",
        f"cookie_secret: {quote(env['COOKIE_SECRET'])}",
        "",
        "databroker_storage_type: file",
        "databroker_storage_connection_string: file:///var/lib/pomerium/databroker",
        "",
        "routes:",
    ])

    for folder, source, access, regex in routes:
        rel = folder.relative_to(SITES).as_posix()
        lines.append(f"  # ACL from sites/{rel}/.access.yaml")
        lines.append(f"  - from: {quote(public_base)}")
        lines.append("    to: http://127.0.0.1:8080")
        lines.append(f"    regex: {quote(regex)}")
        if access.get("public"):
            lines.append("    allow_public_unauthenticated_access: true")
        else:
            append_policy(lines, access, source)
        lines.append("")

    # Public fallback: every file without a stricter .access.yaml is public.
    lines.append("  # Public fallback for folders without .access.yaml")
    lines.append(f"  - from: {quote(public_base)}")
    lines.append("    to: http://127.0.0.1:8080")
    lines.append("    prefix: /")
    lines.append("    allow_public_unauthenticated_access: true")
    lines.append("")

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text("\n".join(lines))
    print(f"Wrote {OUT.relative_to(ROOT)} with {len(routes)} ACL route(s) plus public fallback.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
