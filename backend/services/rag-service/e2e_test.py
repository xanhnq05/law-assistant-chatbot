import json, urllib.request
payload = {
    "question": "Mức phạt khi vượt đèn đỏ đối với xe máy?",
    "top_k": 5,
    "verify": True,
    "generate_followups": True,
    "session_id": "e2e-test-1",
}
req = urllib.request.Request("http://127.0.0.1:8003/api/chat", data=json.dumps(payload).encode("utf-8"), headers={"Content-Type": "application/json; charset=utf-8"})
with urllib.request.urlopen(req, timeout=180) as r:
    d = json.loads(r.read().decode("utf-8"))
print("=== ANSWER ===")
print(d["answer"][:500])
print("=== VERIFICATION ===")
print(json.dumps(d["verification"], ensure_ascii=False, indent=2))
print("=== FOLLOWUPS ===")
print(json.dumps(d["followups"], ensure_ascii=False, indent=2))
print("=== SOURCES ===", len(d["sources"]))
