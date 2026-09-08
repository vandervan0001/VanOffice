"""Tests des gardes déterministes de l'opérateur (spec §9-10, §14)."""
from __future__ import annotations

import base64
import hashlib

from orchestrator.operator_guards import (
    hot_files, redact_secrets, scan_secrets, shannon_entropy)

# Blob base64 de 40 caractères, déterministe, haute entropie (alphabet à 64
# symboles → la variance d'échantillonnage sur 40 caractères reste très
# largement au-dessus du seuil, contrairement à un hex 16 symboles qui frôle
# le plafond théorique de 4.0 bits/char).
_HIGH_ENTROPY_BLOB = base64.b64encode(
    hashlib.sha256(b"seed-non-secret-pour-test-entropie").digest()
).decode()[:40]


# --- hot_files ---------------------------------------------------------


def test_hot_files_detects_package_json():
    assert hot_files(["package.json"]) == ["package.json"]


def test_hot_files_detects_nested_conftest():
    assert hot_files(["a/b/conftest.py"]) == ["a/b/conftest.py"]


def test_hot_files_detects_husky_hook():
    assert hot_files([".husky/pre-commit"]) == [".husky/pre-commit"]


def test_hot_files_detects_github_workflow():
    assert hot_files([".github/workflows/deploy.yml"]) == [".github/workflows/deploy.yml"]


def test_hot_files_detects_wrangler_toml():
    assert hot_files(["wrangler.toml"]) == ["wrangler.toml"]


def test_hot_files_detects_lockfile():
    assert hot_files(["yarn.lock"]) == ["yarn.lock"]
    assert hot_files(["package-lock.json"]) == ["package-lock.json"]
    assert hot_files(["pnpm-lock.yaml"]) == ["pnpm-lock.yaml"]


def test_hot_files_does_not_match_regular_source():
    assert hot_files(["src/app.ts"]) == []


def test_hot_files_does_not_match_readme():
    assert hot_files(["README.md"]) == []


def test_hot_files_filters_a_mixed_list_preserving_order():
    paths = ["src/app.ts", "package.json", "README.md", ".husky/pre-commit"]
    assert hot_files(paths) == ["package.json", ".husky/pre-commit"]


# --- scan_secrets : un hit par motif -----------------------------------


def test_scan_secrets_detects_aws_access_key():
    hits = scan_secrets("AWS_KEY=AKIAABCD1234ABCD1234")
    assert any(h["pattern"] == "AWS Access Key ID (AKIA)" for h in hits)


def test_scan_secrets_detects_github_token():
    fake_ghp = "ghp_" + "0123456789abcdefghijklmnopqrstuvwxyz"  # 36 chars après ghp_
    hits = scan_secrets(f"token: {fake_ghp}")
    assert any(h["pattern"] == "Jeton GitHub (ghp_)" for h in hits)


def test_scan_secrets_detects_private_key_header():
    hits = scan_secrets("-----BEGIN RSA PRIVATE KEY-----\nMIIBOgIBAAJBAK...\n")
    assert any(h["pattern"] == "Clé privée (BEGIN … PRIVATE KEY)" for h in hits)


def test_scan_secrets_detects_stripe_live_key():
    fake_stripe = "sk_live_" + "TEST" * 6
    hits = scan_secrets(f"STRIPE_SECRET={fake_stripe}")
    assert any(h["pattern"] == "Clé secrète Stripe live (sk_live_)" for h in hits)


def test_scan_secrets_detects_jwt():
    fake_jwt = (
        "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9"
        ".eyJzdWIiOiIxMjM0NTY3ODkwIiwibmFtZSI6IkpvaG4gRG9lIn0"
        ".SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c"
    )
    hits = scan_secrets(f"Authorization: Bearer {fake_jwt}")
    assert any(h["pattern"] == "JWT" for h in hits)


def test_scan_secrets_detects_slack_token():
    fake_slack = "xoxb-" + "-".join(("1" * 10, "2" * 13, "a" * 24))
    hits = scan_secrets(f"SLACK_TOKEN={fake_slack}")
    assert any(h["pattern"] == "Jeton Slack (xox…)" for h in hits)


def test_scan_secrets_detects_google_api_key():
    fake_aiza = "AIza" + "a" * 35
    hits = scan_secrets(f"key={fake_aiza}")
    assert any(h["pattern"] == "Clé API Google (AIza)" for h in hits)


def test_scan_secrets_detects_high_entropy_blob():
    assert len(_HIGH_ENTROPY_BLOB) == 40
    hits = scan_secrets(f"generated_token = \"{_HIGH_ENTROPY_BLOB}\"")
    assert any(h["pattern"] == "blob haute entropie" for h in hits)


def test_scan_secrets_no_false_positive_on_normal_code():
    assert scan_secrets("const x = 1\nfunction add(a, b) { return a + b }\n") == []


def test_scan_secrets_apercu_is_redacted():
    fake_ghp = "ghp_" + "0123456789abcdefghijklmnopqrstuvwxyz"
    hits = scan_secrets(fake_ghp)
    assert len(hits) == 1
    assert fake_ghp not in hits[0]["apercu"]
    assert hits[0]["ligne"] == 1


def test_scan_secrets_line_numbers_are_1_indexed_and_correct():
    fake_ghp = "ghp_" + "0123456789abcdefghijklmnopqrstuvwxyz"
    text = f"ligne un\nligne deux\n{fake_ghp}\n"
    hits = scan_secrets(text)
    assert hits[0]["ligne"] == 3


# --- shannon_entropy -----------------------------------------------------


def test_shannon_entropy_low_for_repetitive_string():
    assert shannon_entropy("aaaa") == 0.0


def test_shannon_entropy_higher_for_random_blob():
    assert shannon_entropy("aaaa") < shannon_entropy(_HIGH_ENTROPY_BLOB)


def test_shannon_entropy_empty_string_is_zero():
    assert shannon_entropy("") == 0.0


# ── redact_secrets : caviarde ET rend le texte nettoyé ──────────────────────

def test_redact_secrets_masks_and_keeps_clean_text_intact():
    sale = "cfg = 'ghp_" + "a" * 36 + "'  # jeton"
    clean, hits = redact_secrets(sale)
    assert "ghp_" not in clean            # le secret a disparu
    assert "‹SECRET-CAVIARDE›" in clean    # remplacé par le masque
    assert len(hits) == 1
    # du code normal ne bouge pas (pas de faux positif, pas de hit)
    intact, none = redact_secrets("const x = 1\nreturn x + 2")
    assert intact == "const x = 1\nreturn x + 2"
    assert none == []


def test_redact_secrets_handles_multiple_on_one_line():
    ligne = "a=AKIA" + "B" * 16 + " b=sk_live_" + "c" * 12
    clean, hits = redact_secrets(ligne)
    assert "AKIA" not in clean and "sk_live_" not in clean
    assert len(hits) == 2
