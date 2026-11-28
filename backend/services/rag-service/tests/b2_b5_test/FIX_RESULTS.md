# B2–B5: kết quả sửa các regression đã xác nhận

Ngày chạy: 2026-11-15. Python 3.14.6, pytest 9.1.1.

## Phạm vi và diff

Chỉ sửa các lỗi đã có trong 29 regression cases của tests/b2_b5_test.
Không đổi policy/missing-facts, importer document-service, DB config hoặc B6/B7.
Không thay assertions của 29 regression cases.
Fixture unit_test/conftest.py thêm get_cleaner_llm trả mock_llm đã cấu hình,
để mô phỏng đúng accessor fast LLM sau khi bỏ lần gọi Cleaner dư.

[FIX_DIFF.patch](FIX_DIFF.patch) là diff của đúng 7 file app và 1 fixture:
196 dòng thêm, 78 dòng bỏ. Đã kiểm tra git apply --reverse --check trên
working tree và git diff --check. Patch không chứa các thay đổi config/database
đã có sẵn trong workspace.

| File | Thêm | Bỏ |
|---|---:|---:|
| `app/rag/orchestrator.py` | 3 | 17 |
| `app/rag/schemas/legal_context.py` | 25 | 18 |
| `app/rag/steps/cleaner.py` | 2 | 2 |
| `app/rag/steps/context_builder.py` | 10 | 11 |
| `app/rag/steps/embedding.py` | 8 | 3 |
| `app/rag/steps/expansion.py` | 47 | 10 |
| `app/rag/steps/retrieval.py` | 100 | 17 |
| `tests/unit_test/conftest.py` | 1 | 0 |

Các thay đổi chính:

- B2 chỉ chạy một lần bằng cleaner LLM; query và quyết định history của B4/B6
  lấy cùng kết quả. B3 và orchestrator dùng chung build_embedding_text để ghi
  chính xác text đã embed vào B5. Fallback chỉ ghép history khi có marker tham chiếu;
  giữ từ thế trong thay thế.
- Candidate pool Pinecone tối thiểu bằng top_k. Lexical-only candidates có ID
  lexical:<clause_id>, raw pinecone_score=null; đi qua batch enrichment/status/rerank
  như các candidates khác. Không đổi boost/ranking của vector hits hiện có.
- Khi graph không có row hoặc enrich lỗi, giữ text có sẵn trong metadata, đánh dấu
  enrichment_missing=true và text_source=pinecone_metadata. Không tự tạo nội dung luật.
  Article raw text được chuyển tiếp riêng với context_block trình bày.
- Expansion lấy body/Points của Article, Chapter IDs của siblings và gộp đủ anchor
  nguồn của cùng node. Clause anchor không còn khiến Article cha bị coi là đã có.
- Pruning ưu tiên tham chiếu Khoản X Điều Y cùng Document trong tập candidates;
  so sibling bằng Document + Article identity. Giữ trần 8 expanded blocks.
  ID/lý do bị loại được chuyển qua metadata sang stats.pruning của B5.
- B5 ghép Points vào Clause content, ưu tiên rerank_score khi có, dedup theo
  Document + finest-node identity; formatted_context chỉ format evidence đã giữ,
  cùng thứ tự citations/sources. Giữ cap max_evidence; thêm stats.dropped_ids cho cap.

## Kiểm tra sau từng nhóm thay đổi

Mỗi hàng là một lần chạy tests sau khi sửa nhóm tương ứng; các tập test liên quan
khác nhau nên tổng số giữa các hàng không cộng dồn.

| Bước | PASS | FAIL | ERROR |
|---|---:|---:|---:|
| Baseline regression | 5 | 24 | 0 |
| 1. B2 + B3 query echo | 42 | 3 | 0 |
| 2. Candidates / enrichment / raw Article | 24 | 1 | 0 |
| 3. Neo4j expansion | 48 | 2 | 0 |
| 4. Pruning + trace sang B5 | 22 | 0 | 0 |
| 5. B5 + regression / B6-B7 | 82 | 1 | 0 |
| Chạy chung toàn bộ | 358 | 6 | 0 |

Các FAIL ở bước 1/2/3/5 đều là test cũ đã đỏ trong baseline;
không sửa expected để làm chúng xanh. Sau bước 5, 29/29 regression cases PASS.

| Phạm vi | Trước sửa | Sau sửa |
|---|---|---|
| 29 regression cases | 5 PASS, 24 FAIL | 29 PASS, 0 FAIL |
| 335 tests cũ | 327 PASS, 8 FAIL | 329 PASS, 6 FAIL |
| Chạy chung 364 cases | 332 PASS, 32 FAIL | 358 PASS, 6 FAIL |

Hai test cũ chuyển xanh: parent expansion và top_k orchestrator. Top_k trước đây
bị ảnh hưởng bởi fixture chưa cấu hình cleaner accessor; assertions giữ nguyên.
23 tests trong testB6B7.py và 40 tests trong test_memory_followup.py đều PASS.

## So sánh evidence / text / ID

[FIX_EVIDENCE.json](FIX_EVIDENCE.json) chứa đầy đủ snapshot trước/sau của 14 kịch bản
và delta sau từng nhóm sửa. Số ký tự chỉ đo trên synthetic fixtures, không phải corpus thật.
Chỉ số context_block và EvidenceItem.content được phân biệt rõ trong dữ liệu JSON.

| Kịch bản | Số evidence/block trước → sau | Text và IDs |
|---|---|---|
| Pinecone yêu cầu 20 anchors, trước B5 | 8 → 20 | Giữ 8 ID cũ, thêm đúng 12 ID A9/K9 đến A20/K20; context 2.127 → 5.374 ký tự |
| Chỉ có lexical | 0 → 1 | Thêm lexical:D-TEST-A-2-K2, phục hồi SYNTHETIC_CLAUSE_2 và SYNTHETIC_POINT_2 |
| Neo4j miss, metadata còn text | 1 → 1 | ID clause:D-TEST:D-TEST-A-1-K1 giữ nguyên; context 0 → 102 ký tự, có lại Khoản/Điểm |
| Parent Clause → Article | 0 → 1 | Thêm expanded:D-TEST-A-1, có Article body và Chapter D-TEST-CH-I |
| Chapter → Article | 1 → 1 | Giữ expanded:D-TEST-A-1; context 21 → 116 ký tự, phục hồi body và Point |
| Sibling hierarchy | 1 → 1 | Giữ expanded:D-TEST-A-1-K2 và text, phục hồi Chapter D-TEST-CH-I |
| Shared sibling provenance | 1 → 1 | Giữ expanded:D-TEST-A-1-K3; expanded_from từ một anchor K1 thành đủ K1 và K2 |
| Prune có tham chiếu đến K12 | 9 → 9 | Giữ K12 và Điểm cần thiết thay cho K9 ít quan trọng hơn; không tăng budget |
| Prune không có tham chiếu, vượt budget | 9 → 9 | Tập ID giữ nguyên; K10/K11/K12 bị loại đều có reason=expansion_budget trong stats.pruning |
| Raw Article tail tại B5 | 1 → 1 | Giữ article:D-TEST:D-TEST-A-1; content 4.222 → 5.122 ký tự, có lại SYNTHETIC_ARTICLE_TAIL |
| Clause content tại B5 | 1 → 1 | Giữ Clause ID; content 18 → 39 ký tự, có lại SYNTHETIC_POINT_1 |
| B5 cap từ đầu vào 12 blocks | 10 → 10 | Giữ K1..K10; format bỏ K11/K12 ngoài evidence, stats.dropped_ids ghi rõ hai ID |
| B5 rerank | 2 → 2 | Cùng hai ID, thứ tự từ K1,K2 thành K2,K1 theo cross-encoder |
| B5 dedup thiếu Chapter metadata | 2 → 1 | Gộp hai bản cùng finest-node ID D-TEST-A-1-K1, không mất unique ID |

Các phép đo B4 trên raw candidates không có nghĩa B5 bỏ cap 10.
Ca budget không có tham chiếu và ca bảo vệ K12 là hai fixture độc lập.

## Contract B5 → B6/B7

Đã so JSON schema với HEAD của LegalContext, RequestInfo, StableId, Scores,
EvidenceItem, HierarchyModel và CitationItem: cả 7 không đổi.
Chữ ký build_legal_context, build_context_for_llm, build_sources_for_response và
build_sources_from_legal_context không đổi. Không sửa code B6/B7.

Các diagnostics mới nằm trong dict metadata/stats vốn đã cho phép mở rộng;
không thêm/bớt trường Pydantic hoặc đổi kiểu dữ liệu public.
B5 stats.dropped_count vẫn chỉ đếm cap của B5; phần pruning có counters/IDs/reasons riêng.

## Rủi ro và giới hạn

- Tất cả xác minh dùng mocks và socket guard, không chạy seed/reindex hay ghi DB thật.
  Chưa chạy Cypher mới trên Neo4j thật và chưa benchmark latency. Batch enrichment
  có thể tăng từ số vector hits lên thêm tối đa 40 lexical candidates.
- Lexical-only hits dùng trọng số lexical hiện có; vẫn phải cạnh tranh qua top_k/rerank.
  Việc union candidates không bảo đảm mọi lexical hit đều vào B5 trên corpus thật.
- Metadata fallback có thể cũ hoặc đã bị importer cắt; marker nguồn cho biết text không
  đến từ graph. Không thể phục hồi text vốn đã mất trước indexing bằng thay đổi này.
- Pruning chỉ nhận dạng tham chiếu trực tiếp Khoản X Điều Y cùng văn bản trong context
  hiện có. Không resolve mọi kiểu citation, cross-document references hoặc chuỗi nhiều cấp.
  Trần pruning/B5 vẫn áp dụng; trường hợp vượt trần có thể còn mất evidence nhưng có trace.
- Raw content ở B5 đầy đủ hơn nhưng phần trình bày Article vẫn có cap 4.000 ký tự;
  B6 giữ nguyên soft/hard limits 6.000/15.000 ký tự và đọc context_block.
  Vì vậy không kết luận LLM luôn nhìn thấy toàn bộ raw content của một Điều dài.
- Sáu FAIL cũ về policy/missing-facts dưới đây giữ nguyên, không mở rộng phạm vi sửa.

- `unit_test.test_cleaner::test_missing_facts_penalty_without_vehicle`
- `unit_test.test_cleaner::test_policy_expansion_hint_list_view`
- `unit_test.test_cleaner::test_policy_unknown_intent_fallback`
- `unit_test.test_legal_context::test_e2e_missing_fact_query_path`
- `unit_test.test_policy_expansion::test_policy_rule_lookup_luat_filter`
- `unit_test.test_policy_expansion::test_policy_general_info_siblings`

## Expected / actual của 29 regression cases

Baseline chi tiết ở [REGRESSION_RESULTS.md](REGRESSION_RESULTS.md).
Bảng này lấy trực tiếp từ JUnit trước/sau, không sửa expected của tests.

| Test | Trước → sau | Actual sau sửa |
|---|---|---|
| `test_clause_to_article_parent_is_not_deduped_as_an_anchor` | FAIL → PASS | `["article"]` |
| `test_article_expansion_builder_preserves_raw_body_and_points` | FAIL → PASS | `{"article_body": true, "point_body": true}` |
| `test_chapter_to_article_expansion_keeps_body_and_points` | FAIL → PASS | `{"article_body": true, "point_body": true}` |
| `test_sibling_expansion_keeps_clause_and_point_bodies` | PASS → PASS | `{"clauses": ["D-TEST-A-1-K2"], "point_preserved": true}` |
| `test_expanded_clause_stays_in_its_chapter_article_hierarchy` | FAIL → PASS | `[["D-TEST", "D-TEST-CH-I", "D-TEST-A-1", "D-TEST-A-1-K2"]]` |
| `test_shared_sibling_retains_both_anchor_origins` | FAIL → PASS | `["clause:D-TEST:D-TEST-A-1-K1", "clause:D-TEST:D-TEST-A-1-K2"]` |
| `test_raw_article_tail_survives_b4_b5_even_when_display_is_capped` | FAIL → PASS | `true` |
| `test_clause_evidence_content_includes_all_point_text` | FAIL → PASS | `{"clause": true, "point": true}` |
| `test_formatted_context_uses_only_evidence_retained_by_b5` | FAIL → PASS | `[1, 2, 3, 4, 5, 6, 7, 8, 9, 10]` |
| `test_b5_preserves_cross_encoder_priority` | FAIL → PASS | `["clause:D-TEST:D-TEST-A-1-K2", "clause:D-TEST:D-TEST-A-1-K1"]` |
| `test_dedup_uses_finest_node_identity_when_chapter_metadata_is_missing` | FAIL → PASS | `["D-TEST-A-1-K1"]` |
| `test_citations_and_response_sources_keep_evidence_order` | PASS → PASS | `{"citation_evidence_ids": ["EV-001", "EV-002"], "source_bodies": ["SYNTHETIC_CLAUSE_1\nSYNTHETIC_POINT_1", "SYNTHETIC_CLAUSE_2\nSYNTHETIC_POINT_2"]}` |
| `test_referenced_clause_and_its_points_survive_expansion_budget` | FAIL → PASS | `{"referenced_clause": true, "required_point": true}` |
| `test_article_number_does_not_make_another_document_a_sibling` | FAIL → PASS | `["D-TEST"]` |
| `test_b5_stats_trace_every_id_dropped_by_b4_pruning` | FAIL → PASS | `{"dropped_nodes": 3, "untraceable_ids": []}` |
| `test_pruning_preserves_direct_anchors_and_their_point_text` | PASS → PASS | `{"ids": ["clause:D-TEST:D-TEST-A-1-K1"], "point": true}` |
| `test_b2_runs_once_per_request` | FAIL → PASS | `1` |
| `test_b4_b6_share_the_resolved_query_supplied_to_b3` | FAIL → PASS | `{"b3_resolved_input": "SECOND_QUERY", "generation_query": "SECOND_QUERY", "reranker_query": "SECOND_QUERY"}` |
| `test_b5_records_the_exact_text_embedded_by_b3` | FAIL → PASS | `"SECOND_QUERY\nThuật ngữ: SECOND_QUERY"` |
| `test_history_decision_for_b6_matches_final_b2_result` | FAIL → PASS | `{"b6_history": null, "history_dependent": true}` |
| `test_independent_question_is_not_rewritten_on_llm_fallback` | FAIL → PASS | `{"dependent": false, "resolved": "Thủ tục thi giấy phép lái xe ô tô hạng B2 gồm những bước nào?"}` |
| `test_cleaner_preserves_thay_the_as_an_operative_phrase` | FAIL → PASS | `"Văn bản nào thay thế văn bản D-TEST?"` |
| `test_resolved_followup_survives_embedding_without_original_pronouns` | PASS → PASS | `["SYNTHETIC_RESOLVED_QUERY"]` |
| `test_lexical_only_clause_enters_b4_candidates[empty-pinecone]` | FAIL → PASS | `true` |
| `test_lexical_only_clause_enters_b4_candidates[disjoint-candidates]` | FAIL → PASS | `true` |
| `test_vector_pool_can_satisfy_twenty_requested_anchors` | FAIL → PASS | `20` |
| `test_enrichment_failure_preserves_available_metadata_text[missing-graph-row]` | FAIL → PASS | `{"clause_preserved": true, "point_preserved": true}` |
| `test_enrichment_failure_preserves_available_metadata_text[graph-error]` | FAIL → PASS | `{"clause_preserved": true, "point_preserved": true}` |
| `test_successful_enrichment_keeps_clause_and_point_text` | PASS → PASS | `{"clause": true, "point": true}` |

## Chạy lại

Từ backend/services/rag-service:

```powershell
$env:PYTHONDONTWRITEBYTECODE = "1"
python -m pytest tests/b2_b5_test -c tests/pytest.ini -p no:cacheprovider -q --tb=short
```

Lần chạy chung cuối đặt HF_HUB_OFFLINE=1, TRANSFORMERS_OFFLINE=1,
LANGSMITH_TRACING=false, MONGODB_URI rỗng, RERANKER_ENABLED=false,
PYTHONPATH là thư mục rag-service và chặn socket.connect/connect_ex/getaddrinfo
trước khi gọi pytest.main với các arguments tương đương:

```powershell
python -m pytest tests/unit_test tests/testB6B7.py tests/test_memory_followup.py tests/b2_b5_test -c tests/pytest.ini -p no:cacheprovider -q --tb=short -o junit_family=xunit1 --junitxml="$env:TEMP/rag-b2-b5-after-fixes.xml"
```

Không commit, deploy hoặc thay đổi database trong đợt sửa này.
