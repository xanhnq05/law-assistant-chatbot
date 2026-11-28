"""Read-only TASK07G4R service and cloud preflight. Do not serialize exceptions."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from dotenv import dotenv_values


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *_args, **_kwargs):
        return None


def error_category(exc):
    # Inspect only in memory. Raw errors can carry endpoint and auth details.
    text = str(exc).lower()
    if any(fragment in text for fragment in ("authentication failed", "unauthorized", "invalid api key", "bad auth")):
        return "AUTHENTICATION_FAILED"
    if any(fragment in text for fragment in ("dns", "name server", "nameserver", "srv records", "getaddrinfo", "nxdomain")):
        return "DNS_LOOKUP_FAILED"
    if any(fragment in text for fragment in ("certificate", "tls", "ssl")):
        return "TLS_FAILED"
    if any(fragment in text for fragment in ("routing information", "routing table")):
        return "ROUTING_UNAVAILABLE"
    if any(fragment in text for fragment in ("permission denied", "access permissions", "access is denied")):
        return "CONNECTION_PERMISSION_DENIED"
    if "refused" in text:
        return "CONNECTION_REFUSED"
    if "timeout" in text or "timed out" in text:
        return "CONNECTION_TIMEOUT"
    return "UNCLASSIFIED"


def checked(call):
    try:
        return {"status": "OK", **call()}
    except (HTTPError, URLError) as exc:
        reason = getattr(exc, "reason", None)
        return {"status": "ERROR", "error_type": type(exc).__name__,
                "http_status": getattr(exc, "code", None),
                "category": error_category(reason or exc),
                "network_error_type": type(reason).__name__ if isinstance(reason, BaseException) else None}
    except Exception as exc:
        code = getattr(exc, "code", None)
        return {"status": "ERROR", "error_type": type(exc).__name__,
                "http_status": getattr(exc, "status_code", None),
                "category": error_category(exc),
                "database_code": code if isinstance(code, int) else None}


def read_json(url, headers):
    with build_opener(NoRedirect).open(Request(url, headers=headers), timeout=10) as response:
        return json.load(response)


def use_windows_trust():
    import truststore

    truststore.inject_into_ssl()


def resolve_mongo_seeds(uri):
    """Resolve Atlas SRV/TXT over HTTPS in an isolated process."""
    base = urlsplit(uri)
    if base.scheme != "mongodb+srv":
        return uri
    if not base.hostname or not base.hostname.partition(".")[2]:
        raise ValueError("Invalid MongoDB SRV origin")

    def answers(name, kind):
        data = read_json("https://dns.google/resolve?" + urlencode({"name": name, "type": kind}), {})
        if data["Status"] != 0:
            raise RuntimeError("MongoDB DNS resolver returned an unsuccessful response")
        return data.get("Answer", [])

    srv = [row["data"].split() for row in answers(f"_mongodb._tcp.{base.hostname}", "SRV") if row["type"] == 33]
    suffix = "." + base.hostname.partition(".")[2].lower()
    if not srv or not all(len(row) == 4 and row[3].rstrip(".").lower().endswith(suffix) and row[2].isdigit() for row in srv):
        raise ValueError("MongoDB SRV target is outside the cluster domain")
    txt = [row["data"].strip('"') for row in answers(base.hostname, "TXT") if row["type"] == 16]
    if len(txt) > 1:
        raise ValueError("MongoDB returned more than one connection options record")
    opts = dict(parse_qsl(txt[0])) if txt else {}
    opts.update(dict(parse_qsl(base.query)))
    opts.setdefault("tls", "true")
    seeds = ",".join(row[3].rstrip(".") + ":" + row[2] for row in srv)
    user, separator, _ = base.netloc.rpartition("@")
    return urlunsplit(("mongodb", user + separator + seeds, base.path, urlencode(opts), ""))


def local_http(url):
    with build_opener(NoRedirect).open(url, timeout=3) as response:
        return {"http_status": response.status}


def mongo(env, ids):
    from pymongo import MongoClient

    auth = {"username": env["MONGODB_USERNAME"], "password": env["MONGODB_PASSWORD"]} if (
        env.get("MONGODB_USERNAME") and env.get("MONGODB_PASSWORD")) else {}
    with MongoClient(env["MONGODB_URI"], serverSelectionTimeoutMS=6500, timeoutMS=7500, **auth) as client:
        client.admin.command("ping")
        database = env.get("DATABASE_NAME") or env.get("DOCUMENTS_DATABASE_NAME") or "law_assistant"
        documents = client[database]["documents"]
        rows = list(documents.find({"$or": [{"document_id": {"$in": ids}}, {"law_id": {"$in": ids}},
                                           {"id": {"$in": ids}}, {"_id": {"$in": ids}}]},
                                   {"document_id": 1, "law_id": 1, "id": 1, "status": 1}))
        statuses = {}
        for cid in ids:
            seen = {str(row.get("status") or "UNKNOWN").upper() for row in rows
                    if cid in (row.get("document_id"), row.get("law_id"), row.get("id"), row.get("_id"))}
            statuses[cid] = sorted(seen)
        return {"configured_credentials_connect": True, "documents": statuses,
                "processing_count": documents.count_documents({"status": "PROCESSING"})}


def neo4j(env):
    from neo4j import GraphDatabase, READ_ACCESS

    with GraphDatabase.driver(env["NEO4J_URI"], auth=(env["NEO4J_USERNAME"], env["NEO4J_PASSWORD"]),
                              connection_timeout=5, connection_acquisition_timeout=8,
                              max_transaction_retry_time=0) as driver:
        with driver.session(database=env.get("NEO4J_DATABASE") or "neo4j", default_access_mode=READ_ACCESS) as session:
            nodes = session.run("MATCH (n) RETURN count(n) AS count").single()["count"]
            edges = session.run("MATCH ()-[r]->() RETURN count(r) AS count").single()["count"]
            docs = session.run("MATCH (d:Document) RETURN collect(DISTINCT d.id) AS ids").single()["ids"]
        return {"nodes": nodes, "relationships": edges, "document_ids": sorted(doc for doc in docs if doc)}


def pinecone(env):
    from pinecone import Pinecone

    client = Pinecone(api_key=env["PINECONE_API_KEY"])
    index_name = env.get("PINECONE_INDEX_NAME") or "law-rag-v1"
    description = client.describe_index(index_name)
    stats = client.Index(index_name).describe_index_stats()
    return {"dimension": description.dimension, "vectors": stats.total_vector_count}


def supabase(env):
    base = urlsplit(env["SUPABASE_URL"])
    if base.scheme != "https" or not base.hostname or base.username or base.query or base.fragment:
        raise ValueError("Invalid HTTPS base for Storage")
    bucket = env.get("SUPABASE_BUCKET_DOCUMENTS") or "documents"
    key = env["SUPABASE_SECRET_KEY"]
    headers = {"apikey": key}
    if key.startswith("eyJ"):
        headers["Authorization"] = f"Bearer {key}"
    result = read_json(f"{base.scheme}://{base.netloc}/storage/v1/bucket/{quote(bucket, safe='')}", headers)
    return {"public": result.get("public"), "bucket_metadata_checked": True}


def groq(env):
    from groq import Groq

    models = [env.get("GROQ_MODEL_FAST") or "openai/gpt-oss-20b", env.get("GROQ_MODEL") or "openai/gpt-oss-120b"]
    with Groq(api_key=env["GROQ_API_KEY"], timeout=10, max_retries=0) as client:
        available = {m.id for m in client.models.list().data}
    return {"requested_models_available": {model: model in available for model in models}, "generated_tokens": 0}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--windows-transport", action="store_true")
    args = parser.parse_args()
    if args.windows_transport:
        use_windows_trust()
    env = dotenv_values(args.repo / "backend/.env")
    draft = json.loads((args.repo / "evaluation/golden/v2/GOLDEN_V2_FREEZE.json").read_bytes())
    ids = list(draft["corpus"])
    urls = {"gateway": "http://127.0.0.1:8080/healthz", "user_frontend": "http://127.0.0.1:8080/",
            "auth": "http://127.0.0.1:8001/", "chat": "http://127.0.0.1:8002/",
            "rag": "http://127.0.0.1:8003/", "documents": "http://127.0.0.1:8004/",
            "admin_frontend": "http://127.0.0.1:5174/", "native_rag": "http://127.0.0.1:18003/"}
    def mongo_probe():
        options = {**env, "MONGODB_URI": resolve_mongo_seeds(env["MONGODB_URI"])} if args.windows_transport else env
        return mongo(options, ids)

    methods = {"mongo": mongo_probe, "neo4j": lambda: neo4j(env),
               "pinecone": lambda: pinecone(env), "supabase": lambda: supabase(env), "groq": lambda: groq(env)}
    with ThreadPoolExecutor(max_workers=12) as pool:
        cloud = {name: pool.submit(checked, call) for name, call in methods.items()}
        localhost = {name: pool.submit(checked, lambda url=url: local_http(url)) for name, url in urls.items()}
        result = {"observed_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                  "read_only": True, "cloud": {name: job.result() for name, job in cloud.items()},
                  "localhost": {name: job.result() for name, job in localhost.items()}}
    args.out.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    for label in ("cloud", "localhost"):
        print(label, {k: v["status"] for k, v in result[label].items()})


if __name__ == "__main__":
    main()
