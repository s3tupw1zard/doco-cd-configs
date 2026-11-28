"""Offline checks of the Milvus stack, its secrets and its admin script. No live calls."""
import contextlib
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

import yaml

ROOT = Path(__file__).resolve().parents[3]
VECTOR = ROOT / "apps/litellm/vector"
SECRETS = (
    "MILVUS_ROOT_PASSWORD",
    "MILVUS_MINIO_ACCESS_KEY",
    "MILVUS_MINIO_SECRET_KEY",
    "MILVUS_CODESEARCH_RW_PASSWORD",
    "MILVUS_CODESEARCH_RO_PASSWORD",
)


def load(path):
    return yaml.safe_load((ROOT / path).read_text())


STACK = load("apps/litellm/vector/compose.milvus.yaml")
LITELLM = load("apps/litellm/compose.litellm.yaml")
CONFIG = load("apps/litellm/config.yaml")
DEPLOY = {d["name"]: d for d in yaml.safe_load_all((ROOT / ".doco-cd.main-devnode.yaml").read_text())}


def variables(path):
    return set(re.findall(r"\$\{(MILVUS_[A-Z_]+)", (ROOT / path).read_text()))


class ComposeTests(unittest.TestCase):
    def test_images_pinned_and_services_bounded(self):
        for name, service in STACK["services"].items():
            with self.subTest(name):
                self.assertRegex(service["image"], r":[^:@]+@sha256:[0-9a-f]{64}$")
                self.assertEqual(service["restart"], "unless-stopped")
                for key in ("healthcheck", "volumes", "mem_limit", "cpus"):
                    self.assertIn(key, service)
                self.assertNotIn("ports", service)
                self.assertNotIn("network_mode", service)

    def test_network_isolation(self):
        # Project-scoped and internal: no name or external flag other stacks could join by.
        self.assertEqual(STACK["networks"]["backend"], {"internal": True})
        self.assertEqual(STACK["networks"]["api"], {"name": "milvus-api", "external": True})
        self.assertEqual(STACK["services"]["etcd"]["networks"], ["backend"])
        self.assertEqual(STACK["services"]["minio"]["networks"], ["backend"])
        self.assertIn("milvus-api", LITELLM["services"]["litellm"]["networks"])
        self.assertTrue(LITELLM["networks"]["milvus-api"]["external"])

    def test_litellm_cannot_reach_etcd_or_minio(self):
        members = {}
        for path in sorted((ROOT / "apps").rglob("*compose*.y*ml")):
            document = yaml.safe_load(path.read_text())
            names = {key: (value or {}).get("name", key) for key, value in document.get("networks", {}).items()}
            for service, definition in document.get("services", {}).items():
                for key in definition.get("networks", []):
                    name = names.get(key, key)
                    if path.parent == VECTOR and key == "backend":
                        name = "milvus_backend"
                    if name.startswith("milvus"):
                        members.setdefault(name, set()).add(service)
        self.assertEqual(members, {
            "milvus-api": {"litellm", "milvus"},
            "milvus_backend": {"etcd", "minio", "milvus"},
        })

    def test_authentication_enabled_and_credentials_only_from_environment(self):
        env = STACK["services"]["milvus"]["environment"]
        self.assertEqual(env["COMMON_SECURITY_AUTHORIZATIONENABLED"], "true")
        for service in STACK["services"].values():
            for key, value in service.get("environment", {}).items():
                if re.search(r"PASSWORD|SECRET|ACCESS_KEY|ROOT_USER", key):
                    self.assertRegex(value, r"^\$\{MILVUS_[A-Z_]+:\?required\}$", key)

    def test_healthchecks_use_the_upstream_probes(self):
        self.assertEqual(STACK["services"]["minio"]["healthcheck"]["test"],
                         ["CMD", "curl", "-f", "http://localhost:9000/minio/health/live"])
        self.assertEqual(STACK["services"]["milvus"]["healthcheck"]["test"],
                         ["CMD", "curl", "-f", "http://localhost:9091/healthz"])
        self.assertEqual(STACK["services"]["etcd"]["healthcheck"]["test"],
                         ["CMD", "etcdctl", "endpoint", "health"])

    @unittest.skipUnless(shutil.which("docker"), "docker CLI not available")
    def test_compose_config(self):
        for path in ("apps/litellm/vector/compose.milvus.yaml", "apps/litellm/compose.litellm.yaml"):
            text = (ROOT / path).read_text()
            env = {**os.environ, **{name: "dummy" for name in re.findall(r"\$\{([A-Z0-9_]+)", text)}}
            result = subprocess.run(
                ["docker", "compose", "-f", str(ROOT / path), "config", "--quiet"],
                env=env, capture_output=True, text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)


class WiringTests(unittest.TestCase):
    def test_vector_stores_use_restricted_users(self):
        stores = {s["vector_store_name"]: s["litellm_params"] for s in CONFIG["vector_store_registry"]}
        self.assertEqual(set(stores), {"milvus-codesearch-rw", "milvus-codesearch-ro"})
        env = LITELLM["services"]["litellm"]["environment"]
        for name, params in stores.items():
            level = name.rsplit("-", 1)[1].upper()
            variable = f"MILVUS_CODESEARCH_{level}_TOKEN"
            self.assertEqual(params["custom_llm_provider"], "milvus")
            self.assertEqual(params["api_base"], "http://milvus:19530")
            self.assertEqual(params["api_key"], "os.environ/" + variable)
            # Hyphens cannot occur in a Milvus collection name.
            self.assertIn("-", params["vector_store_id"])
            self.assertEqual(
                env[variable],
                f"litellm_codesearch_{level.lower()}:${{MILVUS_CODESEARCH_{level}_PASSWORD:?required}}",
            )
        # LiteLLM's implicit fallbacks must stay unset.
        self.assertFalse({"MILVUS_API_KEY", "MILVUS_API_BASE"} & set(env))

    def test_doco_cd_provides_exactly_the_referenced_secrets(self):
        for stack, compose in (
            ("milvus", "apps/litellm/vector/compose.milvus.yaml"),
            ("litellm", "apps/litellm/compose.litellm.yaml"),
        ):
            mapped = {k: v for k, v in DEPLOY[stack]["external_secrets"].items() if k.startswith("MILVUS_")}
            self.assertEqual(set(mapped), variables(compose))
            for name, reference in mapped.items():
                self.assertTrue(reference.endswith(f":prod:/milvus/{name}"), reference)
        self.assertEqual(DEPLOY["milvus"]["working_dir"], "apps/litellm/vector")
        self.assertTrue((VECTOR / DEPLOY["milvus"]["compose_files"][0]).is_file())


class SecretTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("openssl"), "openssl not available")
    def test_generator_prints_distinct_values(self):
        out = subprocess.run(
            ["bash", str(ROOT / "scripts/generate-secrets.sh"), "milvus"],
            capture_output=True, text=True, check=True,
        ).stdout
        values = dict(line.split("=", 1) for line in out.splitlines())
        self.assertEqual(tuple(values), SECRETS)
        self.assertEqual(len(set(values.values())), len(SECRETS))
        for value in values.values():
            self.assertRegex(value, r"^[0-9a-f]{64}$")

    def bootstrap(self, existing, *args):
        spec = importlib.util.spec_from_file_location("bootstrap", ROOT / "scripts/bootstrap-infisical.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        writes = []

        class Opener:
            def open(self, request, timeout):
                path = urlsplit(request.full_url).path
                if request.get_method() == "POST":
                    writes.append((path, json.loads(request.data)))
                    body = {}
                elif path.endswith("/folders"):
                    body = {"folders": [{"name": "milvus"}]}
                else:
                    body = {"secrets": [{"secretKey": key} for key in existing]}
                return io.BytesIO(json.dumps(body).encode())

        environment = {"INFISICAL_DOMAIN": "https://infisical.invalid", "INFISICAL_TOKEN": "dummy"}
        output = io.StringIO()
        with patch.object(module, "build_opener", lambda *a: Opener()), patch.dict(os.environ, environment), \
                patch.object(sys, "argv", ["bootstrap", "milvus", *args]), contextlib.redirect_stdout(output):
            module.main()
        return writes, output.getvalue()

    def test_bootstrap_dry_run_writes_nothing(self):
        writes, output = self.bootstrap([], )
        self.assertEqual(writes, [])
        self.assertEqual(output.count("Would generate /milvus/"), len(SECRETS))

    def test_bootstrap_creates_only_missing_secrets_without_printing_them(self):
        writes, output = self.bootstrap(["MILVUS_ROOT_PASSWORD"], "--apply")
        self.assertEqual([path.rsplit("/", 1)[1] for path, _ in writes], list(SECRETS[1:]))
        for _, body in writes:
            self.assertEqual(body["secretPath"], "/milvus")
            self.assertNotIn(body["secretValue"], output)


FAKE_DOCKER = """#!/usr/bin/env bash
if [[ $1 == exec && $3 == printenv ]]; then
  case $4 in
    COMMON_SECURITY_DEFAULTROOTPASSWORD) echo rootpw ;;
    MILVUS_CODESEARCH_RW_TOKEN) echo litellm_codesearch_rw:rwpw ;;
    MILVUS_CODESEARCH_RO_TOKEN) echo litellm_codesearch_ro:ropw ;;
  esac
  exit
fi
printf '%s\\n' "$*" >> "$LOG.args"
printf 'URL %s\\n' "${@: -1}" >> "$LOG"
cat >> "$LOG"
if [[ -n ${REPLY_MAP:-} ]]; then
  path=${@: -1}
  path=${path#*/v2/vectordb/}
  while IFS='=' read -r key body; do
    if [[ $key == "$path" ]]; then printf '%s\\n' "$body"; exit 0; fi
  done <<< "$REPLY_MAP"
fi
echo "${REPLY_BODY:-{\\"code\\":0,\\"data\\":[]\\}}"
"""


class GateDocTests(unittest.TestCase):
    def test_rbac_check_requests_are_valid_and_complete(self):
        gate = (VECTOR / "README.md").read_text().split("## Go-live gate", 1)[1].split("## Access model", 1)[0]
        calls = re.findall(r"^ *milvus (ro|root) (\S+) +'(.*)'$", gate, re.M)
        for _, _, body in calls:
            json.loads(body)
        self.assertEqual(
            {path for user, path, _ in calls if user == "ro"},
            {f"entities/{name}" for name in ("search", "query", "get", "insert", "upsert", "delete")}
            | {"collections/drop"},
        )
        for privilege in ("Insert", "Upsert", "Delete", "DropCollection"):
            self.assertIn(f"Privilege{privilege}", gate)

    def test_gate_uses_default_database_and_repeats_init(self):
        gate = (VECTOR / "README.md").read_text().split("## Go-live gate", 1)[1].split("## Access model", 1)[0]
        self.assertIn('"roleName":"litellm_codesearch_ro","dbName":"default"', gate)
        self.assertFalse([line for line in gate.splitlines()
                          if "milvus root" in line and '"dbName":"*"' in line])
        # The built-in public role's exact rights are unverified, so they are not a gate criterion.
        self.assertNotIn('"roleName":"public"', gate)
        self.assertGreaterEqual(len(re.findall(r"admin\.sh init", gate)), 2)

    def test_alias_lifecycle_and_store_id_invariant_are_documented(self):
        readme = (VECTOR / "README.md").read_text()
        registration = readme.split("## Registering a collection", 1)[1].split("## Client usage", 1)[0]
        self.assertIn("only `POST` (create) and `GET` (list)", registration)
        self.assertIn("curl -sS https://api.s3tupw1zard.dev/v1/indexes", registration)
        self.assertIn("never removes an entry", registration)
        self.assertIn("Load-bearing invariant", readme)
        self.assertIn("can_user_access_vector_store", readme)
        self.assertIn("Never\nrename these `vector_store_id` values", readme)


class RotationDocTests(unittest.TestCase):
    def test_password_change_request_keeps_secrets_off_the_command_line(self):
        section = (VECTOR / "README.md").read_text().split("## Rotating a password", 1)[1]
        block = section.split("on the Docker host:\n\n", 1)[1].split("\n\nContinue only", 1)[0]
        script = "\n".join(line[4:] for line in block.splitlines())
        with tempfile.TemporaryDirectory() as directory:
            fake = Path(directory, "docker")
            fake.write_text('#!/usr/bin/env bash\necho "$*" > "$OUT.args"\ncat > "$OUT"\n')
            fake.chmod(0o755)
            out = Path(directory, "out")
            env = {**os.environ, "PATH": f"{directory}:{os.environ['PATH']}", "OUT": str(out)}
            subprocess.run(["bash", "-euc", script], env=env, input="rootpw\noldpw\nnewpw\n",
                           text=True, capture_output=True, check=True)
            config = dict(line.split(" = ", 1) for line in out.read_text().splitlines() if line.startswith("data"))
            argv = Path(f"{out}.args").read_text()
            self.assertIn("Bearer root:rootpw", out.read_text())
        self.assertEqual(json.loads(json.loads(config["data"])),
                         {"userName": "litellm_codesearch_ro", "password": "oldpw", "newPassword": "newpw"})
        self.assertIn("users/update_password", argv)
        for secret in ("rootpw", "oldpw", "newpw"):
            self.assertNotIn(secret, argv)


class AdminScriptTests(unittest.TestCase):
    def run_admin(self, *args, reply=None, reply_map=None):
        with tempfile.TemporaryDirectory() as directory:
            fake = Path(directory, "docker")
            fake.write_text(FAKE_DOCKER)
            fake.chmod(0o755)
            log = Path(directory, "log")
            env = {**os.environ, "PATH": f"{directory}:{os.environ['PATH']}", "LOG": str(log)}
            env.pop("MILVUS_ROOT_PASSWORD", None)
            if reply:
                env["REPLY_BODY"] = reply
            if reply_map:
                env["REPLY_MAP"] = reply_map
            result = subprocess.run(
                ["bash", str(VECTOR / "admin.sh"), *args], env=env, capture_output=True, text=True
            )
            requests, url = [], None
            for line in log.read_text().splitlines() if log.exists() else []:
                if line.startswith("URL "):
                    url = line.split("/v2/vectordb/", 1)[1]
                elif line.startswith("data = "):
                    # curl config quoting matches JSON string quoting for these characters.
                    requests.append((url, json.loads(json.loads(line[len("data = "):]))))
            argv = Path(f"{log}.args")
            return result, requests, argv.read_text() if argv.exists() else ""

    def test_grants_exclude_delete_and_ddl(self):
        result, requests, argv = self.run_admin("grant", "chunks_v1")
        self.assertEqual(result.returncode, 0, result.stderr)
        granted = {}
        for url, body in requests:
            self.assertEqual(url, "roles/grant_privilege_v2")
            self.assertEqual((body["dbName"], body["collectionName"]), ("default", "chunks_v1"))
            granted.setdefault(body["roleName"], set()).add(body["privilege"])
        self.assertEqual(granted, {
            "litellm_codesearch_rw": {"Search", "Query", "Insert", "Upsert"},
            "litellm_codesearch_ro": {"Search", "Query"},
        })
        self.assertNotIn("rootpw", argv)

    def test_init_uses_litellm_passwords_without_exposing_them(self):
        result, requests, argv = self.run_admin("init")
        self.assertEqual(result.returncode, 0, result.stderr)
        created = {body["userName"]: body["password"] for url, body in requests if url == "users/create"}
        self.assertEqual(created, {"litellm_codesearch_rw": "rwpw", "litellm_codesearch_ro": "ropw"})
        for secret in ("rootpw", "rwpw", "ropw"):
            self.assertNotIn(secret, argv + result.stdout + result.stderr)

    def test_second_init_sends_grant_role_again(self):
        # Only the shell flow is pinned here. Whether Milvus accepts the repeated
        # grant is unverified; the gate runs init twice to find out.
        existing = '{"code":0,"data":["litellm_codesearch_rw","litellm_codesearch_ro"]}'
        result, requests, _ = self.run_admin("init", reply=existing)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([url for url, _ in requests],
                         ["roles/list", "users/list", "users/grant_role"] * 2)

    def test_second_init_fails_when_regranting_the_role_fails(self):
        replies = "\n".join((
            'roles/list={"code":0,"data":["litellm_codesearch_rw","litellm_codesearch_ro"]}',
            'users/list={"code":0,"data":["litellm_codesearch_rw","litellm_codesearch_ro"]}',
            'users/grant_role={"code":1100,"message":"already granted"}',
        ))
        result, requests, _ = self.run_admin("init", reply_map=replies)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("users/grant_role", {url for url, _ in requests})
        self.assertIn("already granted", result.stderr)

    def test_revoke_mirrors_grant(self):
        _, granted, _ = self.run_admin("grant", "chunks_v1")
        result, revoked, _ = self.run_admin("revoke", "chunks_v1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual({url for url, _ in revoked}, {"roles/revoke_privilege_v2"})
        self.assertEqual([body for _, body in revoked], [body for _, body in granted])

    def test_purge_deletes_only_soft_deleted_then_compacts(self):
        result, requests, _ = self.run_admin("purge", "chunks_v1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([url for url, _ in requests],
                         ["entities/delete", "collections/flush", "collections/compact"])
        self.assertEqual(requests[0][1]["filter"], "deleted == true")

    def test_milvus_error_stops_and_bad_name_sends_nothing(self):
        result, requests, _ = self.run_admin("purge", "chunks_v1", reply='{"code":1100,"message":"no"}')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(len(requests), 1)
        result, requests, _ = self.run_admin("purge", 'x","filter":"id>0')
        self.assertEqual((result.returncode, requests), (2, []))


if __name__ == "__main__":
    unittest.main()
