import json, sys, io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
s = json.load(open('schema/schema.json', encoding='utf-8'))
print(json.dumps(s, ensure_ascii=False, indent=1)[:6000])
