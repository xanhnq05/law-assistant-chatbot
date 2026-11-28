"""Finite query adapter for offline tests, NOT a Cypher interpreter/Neo4j proof."""
import copy
import re

class Result:
    def __init__(self, rows=()):
        self.rows = list(rows)
    def data(self):
        return self.rows
    def single(self):
        return self.rows[0] if self.rows else None
    def consume(self):
        return None
    def __iter__(self):
        return iter(self.rows)

class Graph:
    def __init__(self):
        self.nodes, self.edges, self.calls = {}, set(), []
        self.fail_pair = self.fail_nodes = self.drop_link = False
    def session(self, **kw):
        return self
    def __enter__(self):
        return self
    def __exit__(self, *args):
        pass
    def close(self):
        pass
    def execute_write(self, fn, *args, **kw):
        old = copy.deepcopy((self.nodes, self.edges))
        try:
            return fn(self, *args, **kw)
        except Exception:
            self.nodes, self.edges = old
            raise
    execute_read = execute_write
    def run(self, query, **kw):
        self.calls.append((query, copy.deepcopy(kw)))
        if query.lstrip().startswith("CREATE"):
            return Result()
        if "TASK03_ENDPOINT" in query:
            n = self.nodes.get(kw["node_id"])
            return Result([{"id": n["id"], "labels": [n["label"]], "document_id": n.get("document_id")}] if n else [])
        if "TASK03_PAIR" in query:
            if self.fail_pair:
                raise RuntimeError("SYNTHETIC_PAIR_FAILURE")
            a, b = self.nodes.get(kw["src_id"]), self.nodes.get(kw["tgt_id"])
            if not a or not b or a["label"] != kw["src_label"] or b["label"] != kw["tgt_label"]:
                return Result([{"n": 0, "backward": 0}])
            fwd, back = re.findall(r"MERGE \(a\)-\[r:(\w+)\]->\(b\).*?MERGE \(b\)-\[back:(\w+)\]->\(a\)", query, re.S)[0]
            self.edges.update({(a["id"], fwd, b["id"]), (b["id"], back, a["id"])})
            return Result([{"n": 1, "backward": 1}])
        if "TASK03_VERIFY_NODES" in query:
            out = []
            for row in kw["rows"]:
                n = self.nodes.get(row["id"], {})
                out.append({"id": row["id"], "labels": [n["label"]] if n else [],
                    "document_id": n.get("document_id"), "text": n.get("text"),
                    "parent_ok": not row["parent_id"] or (row["parent_id"], row["relationship"], row["id"]) in self.edges})
            return Result(out)
        if "MERGE (l:Document" in query:
            if self.fail_nodes:
                raise RuntimeError("SYNTHETIC_NODE_FAILURE")
            self.nodes[kw["id"]] = {**kw, "label": "Document"}
            return Result()
        hierarchy = [("Chapter", "HAS_CHAPTER", "document_id"), ("Article", "HAS_ARTICLE", "chapter_id"),
                     ("Clause", "HAS_CLAUSE", "article_id"), ("Point", "HAS_POINT", "clause_id")]
        for label, rel, parent_key in hierarchy:
            if re.search(r"MERGE \(\w+:" + label + r" \{id: row.id\}", query):
                if self.fail_nodes:
                    raise RuntimeError("SYNTHETIC_NODE_FAILURE")
                for row in kw["rows"]:
                    self.nodes[row["id"]] = {**row, "label": label}
                    if row[parent_key] in self.nodes and not self.drop_link:
                        self.edges.add((row[parent_key], rel, row["id"]))
                return Result()
        # Baseline importer query support, so baseline counts reflect its behavior.
        if "UNWIND $rows AS e" in query:
            direction, rel = re.search(r"MERGE \(([ab])\)-\[r:(\w+)\]->\([ab]\)", query).groups()
            n = 0
            for edge in kw["rows"]:
                if edge["src_id"] in self.nodes and edge["tgt_id"] in self.nodes:
                    self.edges.add((edge["src_id"], rel, edge["tgt_id"]) if direction == "a" else (edge["tgt_id"], rel, edge["src_id"]))
                    n += 1
            return Result([{"n": n}])
        raise AssertionError("Unsupported fake query: " + query[:150])
