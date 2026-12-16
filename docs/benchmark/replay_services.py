"""Disposable services and public fixtures for the application replay."""

from contextlib import contextmanager
from hashlib import sha256
import os
from pathlib import Path
from secrets import token_hex
import socket
import subprocess
import sys
from time import monotonic, sleep

import psycopg
from psycopg.types.json import Jsonb
import requests

from build_dataset import RECORDS, chunk
from run_e2e import ROOT, api_data, login


PG_PORT = 25432
SERVICE_PORTS = (PG_PORT, 26379, 29000, 29001, 29876, 20909, 20911)
APP_JAR = ROOT / "bootstrap/target/specagent-bootstrap-0.0.1-SNAPSHOT.jar"
MCP_JAR = ROOT / "mcp-server/target/specagent-mcp-server-0.0.1-SNAPSHOT.jar"
SKILLS = {"store_charging_compatibility", "store_charging_troubleshooting"}
CREDENTIAL_SUFFIXES = ("_API_KEY", "_TOKEN", "_PASSWORD", "_SECRET", "_ACCESS_KEY")


def verify_ports(ports):
    if len(set(ports)) != len(ports):
        raise RuntimeError("Application and service ports must be distinct")
    for port in ports:
        with socket.socket() as probe:
            try:
                probe.bind(("127.0.0.1", port))
            except OSError:
                raise RuntimeError(f"Loopback port {port} is in use; the replay will not reuse any running service") from None


@contextmanager
def service(label, jar, options, env, scratch, readiness):
    with (scratch / f"{label}.log").open("wb") as log:
        process = subprocess.Popen(["java", "-Dfile.encoding=UTF-8", "-Xmx768m", "-jar", str(jar), *options],
                                   cwd=scratch, env=env, stdout=log, stderr=subprocess.STDOUT)
        try:
            with requests.Session() as client:
                client.trust_env = False
                deadline = monotonic() + 95
                while process.poll() is None and monotonic() < deadline:
                    try:
                        with client.get(readiness, timeout=2, allow_redirects=False) as response:
                            if response.status_code in (200, 401):
                                break
                    except requests.RequestException:
                        pass
                    sleep(.5)
                else:
                    raise RuntimeError(f"{label} did not reach readiness")
            yield scratch / f"{label}.log"
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=8)


class Services:
    def __init__(self, scratch, app_port, mcp_port, meter, app_jar, mcp_jar):
        self.scratch, self.app_port, self.mcp_port = scratch, app_port, mcp_port
        self.meter, self.app_jar, self.mcp_jar = meter, app_jar.resolve(), mcp_jar.resolve()
        self.base = f"http://127.0.0.1:{app_port}/api/specagent"
        self.secrets = {"STORE_AGENT_" + name: token_hex(20) for name in
                        ("PG_PASSWORD", "REDIS_PASSWORD", "S3_KEY", "S3_SECRET", "MCP_TOKEN", "ADMIN_PASSWORD")}
        self.project = "specagent-replay-" + token_hex(6)
        empty = scratch / "compose.env"
        empty.touch()
        self.compose = ["docker", "compose", "-p", self.project, "--env-file", str(empty),
                        "-f", str(ROOT / "local/compose.yaml")]
        self.docker_env = {**{key: value for key, value in os.environ.items()
                             if not key.upper().startswith(("COMPOSE_", "STORE_AGENT_"))
                             and not key.upper().endswith(CREDENTIAL_SUFFIXES)}, **self.secrets}
        prefixes = ("SPRING_", "STORE_AGENT_", "RAGENT_", "AGENT_", "RAG_", "AI_", "ROCKETMQ_", "SERVER_", "MANAGEMENT_",
                    "DEEPSEEK_", "BAILIAN_", "AIHUBMIX_", "HUNYUAN_", "MOONSHOT_", "ZENMUX_", "JAVA_TOOL_OPTIONS",
                    "JDK_JAVA_OPTIONS", "_JAVA_OPTIONS")
        self.java_env = {key: value for key, value in os.environ.items() if not key.upper().startswith(prefixes)
                         and not key.upper().endswith(CREDENTIAL_SUFFIXES)} | self.secrets
        self.java_env.update(DEEPSEEK_API_KEY=meter.password, STORE_AGENT_KEYWORD_TYPE="pg", STORE_AGENT_KEYWORD_ENABLED="true")

    def docker(self, *args, data=None):
        completed = subprocess.run([*self.compose, *args], input=data, env=self.docker_env, cwd=self.scratch,
                                   capture_output=True, timeout=180)
        if completed.returncode:
            raise RuntimeError(f"Disposable Compose command '{args[0]}' exited {completed.returncode}")
        return completed.stdout

    @contextmanager
    def running(self):
        verify_ports((*SERVICE_PORTS, self.app_port, self.mcp_port))
        if not self.app_jar.is_file() or not self.mcp_jar.is_file():
            raise RuntimeError("Build the application and MCP jars with Maven before replaying")
        try:
            self.docker("up", "-d", "--wait", "--wait-timeout", "110")
            self.seed()
            address = f"http://127.0.0.1:{self.mcp_port}/mcp"
            with service("mcp", self.mcp_jar, ["--server.address=127.0.0.1", f"--server.port={self.mcp_port}"],
                         self.java_env, self.scratch, address):
                yield self
        finally:
            self.docker("down", "--volumes", "--remove-orphans")

    def database(self):
        return psycopg.connect(host="127.0.0.1", port=PG_PORT, dbname="store_agent", user="postgres",
                               password=self.secrets["STORE_AGENT_PG_PASSWORD"], connect_timeout=5, autocommit=True)

    def seed(self):
        catalogue_file = self.scratch / "catalogue.sql"
        subprocess.run([sys.executable, str(ROOT / "scripts/store_catalog.py"), str(ROOT / "resources/store-catalog/records.json"),
                        "--sql", str(catalogue_file)], check=True, capture_output=True, cwd=self.scratch, timeout=40)
        for script in (ROOT / "resources/database/schema_pg.sql", ROOT / "resources/database/init_data_pg.sql",
                       ROOT / "mcp-server/src/main/resources/db/specagent.sql", ROOT / "resources/database/specagent_seed.sql",
                       ROOT / "resources/database/upgrades/specagent/pg-keyword.sql", catalogue_file):
            try:
                self.docker("exec", "-T", "postgres", "psql", "-X", "-U", "postgres", "-d", "store_agent",
                            "-v", "ON_ERROR_STOP=1", "--single-transaction", "-q", "-f", "-", data=script.read_bytes())
            except RuntimeError:
                raise RuntimeError(f"Could not load {script.name} into the disposable PostgreSQL database") from None
        with self.database() as db, db.transaction():
            kb = "960000000000000100"
            collection = "specagent_replay_public"
            db.execute("INSERT INTO t_knowledge_base(id,name,embedding_model,collection_name,created_by) VALUES (%s,%s,%s,%s,'1')",
                       (kb, "SpecAgent public replay", "qwen-emb-8b", collection))
            docs = [record for record in RECORDS.values() if record["kind"] in ("policy", "fault")]
            for index, record in enumerate(docs):
                item = chunk(record)
                doc, part = str(960000000000000101 + 2 * index), str(960000000000000102 + 2 * index)
                url = item["source_url"]
                content = f"{item['text']}\n核对日期：{record['checked_on']}\n官方出处：{url}"
                db.execute("INSERT INTO t_knowledge_document(id,kb_id,doc_name,chunk_count,file_url,file_type,mime_type,file_size,"
                           "status,source_type,source_location,created_by) VALUES (%s,%s,%s,1,%s,'md','text/markdown',%s,'success','url',%s,'1')",
                           (doc, kb, record["name"], url, len(content.encode()), url))
                db.execute("INSERT INTO t_knowledge_chunk(id,kb_id,doc_id,chunk_index,content,content_hash,char_count,created_by) "
                           "VALUES (%s,%s,%s,0,%s,%s,%s,'1')",
                           (part, kb, doc, content, sha256(content.encode()).hexdigest(), len(content)))
                db.execute("INSERT INTO t_knowledge_vector(id,collection_name,content,metadata,embedding) VALUES (%s,%s,%s,%s,NULL)",
                           (part, collection, content, Jsonb({"doc_id": doc, "chunk_index": 0, "source_url": url})))
            assert db.execute("SELECT count(*) FROM t_knowledge_vector WHERE collection_name=%s", (collection,)).fetchone()[0] == len(docs)

    @contextmanager
    def app(self, phase, *, memory=False, window=None, extra_trim=False):
        self.meter.select(phase)
        props = [f"--spring.config.additional-location={ROOT / 'local/application-local.yaml'}", f"--server.port={self.app_port}",
                 f"--agent.mcp.servers[0].url=http://127.0.0.1:{self.mcp_port}", "--agent.mcp.servers[0].name=specagent",
                 "--agent.mcp.servers[0].access-token=${STORE_AGENT_MCP_TOKEN}", f"--ai.providers.deepseek.url={self.meter.url}",
                 "--ai.chat.tiers.fast.candidates[0]=deepseek-flash", "--ai.chat.tiers.standard.candidates[0]=deepseek-flash",
                 "--rag.memory.summary-enabled=false", "--rag.search.channels.vector.enabled=false",
                 "--rag.agent-knowledge.evidence-preview-enabled=true", "--agent.max-iters=5", "--agent.max-retries=1",
                 "--spring.datasource.hikari.connection-init-sql=SET pg_trgm.word_similarity_threshold = 0.10",
                 f"--agent.memory.long-term-enabled={str(memory).lower()}",
                 f"--agent.memory.summary-enabled={str(window is not None).lower()}"]
        if window is not None:
            props.append(f"--agent.memory.context-window-chars={window}")
        if extra_trim:
            props.append("--agent.memory.evictable-tools=search_knowledge,store_compare")
        with service(phase, self.app_jar, props, self.java_env, self.scratch, self.base + "/actuator/health/readiness") as log:
            with requests.Session() as admin:
                admin.trust_env = False
                login(admin, self.base, "admin", self.secrets["STORE_AGENT_ADMIN_PASSWORD"])
                try:
                    yield admin, log
                finally:
                    self.meter.select(None)

    def set_skills(self, admin, enabled):
        page = api_data(admin.get(self.base + "/agent-skills", params={"current": 1, "size": 100}, timeout=10), "read skills")
        matches = {row["skillCode"]: row["id"] for row in page["records"] if row["skillCode"] in SKILLS}
        if set(matches) != SKILLS:
            raise RuntimeError("The replay Skill fixtures are missing")
        for identifier in matches.values():
            api_data(admin.post(self.base + f"/agent-skills/{identifier}/enabled",
                                params={"enabled": str(enabled).lower()}, timeout=10), "set replay Skill")

    def seed_conflict(self, user_id):
        with self.database() as db:
            db.execute("INSERT INTO t_agent_memory(id,user_id,content,source_type) VALUES (%s,%s,%s,'BACKGROUND')",
                       (str(8_300_000_000_000_000_000 + int(token_hex(6), 16)), user_id, "用户以前常用 Xiaomi 17 Pro。"))
