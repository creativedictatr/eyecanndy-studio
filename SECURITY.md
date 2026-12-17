# Security Policy

## Supported Versions

| Version | Supported |
|---|---|
| `2.1.x` | Yes |
| `2.0.x` | Security fixes only |

## Security Architecture & Boundaries

- **Offline-first rendering (`eyecanndy/render.js`)**: Outbound network requests and WebSockets are aborted at the Playwright route layer. Asset URLs are restricted to local files contained inside verified `--base-dir` / plan roots (with symlink traversal rejected) plus bounded `data:image/` payloads. Untrusted `base_dir` overrides inside plan JSON are ignored.
- **Offline HTML exports (`comp.html`, `review.py`, `autoedit.py`, `studio.py`)**: Escape dynamic values and enforce strict `Content-Security-Policy` headers without external script/style origins.
- **Model downloads (`eyecanndy fetch-faces`)**: Only downloads pinned `face_detection_yunet_2023mar.onnx` verified against a hardcoded SHA-256 checksum.
- **External CLI bridge (`eyecanndy/rea_bridge.py`)**: Scrubs sensitive environment variables (`OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, etc.) from child subprocess calls.

## Reporting a Vulnerability

Please **do not open a public GitHub issue** for security vulnerabilities.

Instead, report privately using GitHub Security Advisories for `creativedictatr/eyecanndy-studio` (Repository -> **Security** -> **Advisories** -> **Report a vulnerability**).

Please include:
- Affected file path or CLI subcommand
- Minimal offline reproduction steps (without private media or credentials)
- Expected security boundary vs observed behavior

Maintainers aim to acknowledge private reports within 72 hours and publish a fix plus advisory upon verification.
