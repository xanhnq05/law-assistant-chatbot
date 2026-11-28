# B2–B5 regression results

Đây là baseline trước sửa. Kết quả sau sửa và diff nằm trong
[FIX_RESULTS.md](FIX_RESULTS.md); bảng expected/actual bên dưới giữ nguyên để so sánh.

Ngày chạy: 2026-11-15. Python 3.14.6, pytest 9.1.1.

Chỉ thêm tests và tài liệu; chưa sửa implementation trong app/.
Các assertions yêu cầu hành vi đúng, không dùng xfail/skip để che lỗi hiện tại.
Text SYNTHETIC_* là marker kiểm tra toàn vẹn, không phải trích dẫn pháp luật.

## Kết quả

| Phạm vi | Tổng | PASS | FAIL | ERROR / SKIP |
|---|---:|---:|---:|---:|
| Regression mới | 29 | 5 | 24 | 0 / 0 |
| Tests cũ | 335 | 327 | 8 | 0 / 0 |
| Chạy chung | 364 | 332 | 32 | 0 / 0 |

24 FAIL là 24 tình huống regression, không đồng nghĩa 24 nguyên nhân độc lập.
Cả 29 ca đều chạy đến assertion expected/actual; không có lỗi collection,
fixture, network hoặc model download trong bộ mới.

## Chạy lại

Từ backend/services/rag-service:

```powershell
$env:PYTHONDONTWRITEBYTECODE = "1"
python -m pytest tests/b2_b5_test -c tests/pytest.ini -p no:cacheprovider -q --tb=short
```

Đợt xác minh cuối chạy chung:

```powershell
python -m pytest tests/unit_test tests/testB6B7.py tests/test_memory_followup.py tests/b2_b5_test -c tests/pytest.ini -p no:cacheprovider -q --tb=no -o junit_family=xunit1 --junitxml="$env:TEMP/rag-b2-b5-regression-results.xml"
```

Đợt chạy chung đặt HF_HUB_OFFLINE=1, TRANSFORMERS_OFFLINE=1,
LANGSMITH_TRACING=false, MONGODB_URI rỗng, RERANKER_ENABLED=false
và chặn socket.connect/connect_ex/getaddrinfo trong process.
Fixture conftest.py của bộ mới cũng tự áp dụng chặn mạng và phát hiện cả
những lần thử kết nối bị application bắt exception.
Bảng dưới lấy từ properties expected/actual của JUnit lần chạy chung.

## Giới hạn của mocks

- Pinecone mock chỉ có query, trả tối đa top_k candidates đã cung cấp.
- Neo4j mock định tuyến query theo ID, giới hạn kết quả expansion theo RETURN aliases;
  query không lấy article_text/points thì mock không tự bổ sung các field đó.
- Đây không phải Cypher interpreter; chưa xác minh cú pháp Cypher hay dữ liệu DB thật.
- Test orchestration chạy B2/B3/B5 thật, mock memory, B4 và B6 để quan sát call flow.
  Các test retrieval/expansion khác chạy chính các bước B4 cần kiểm tra.
- Test trace không áp đặt key mới cho LegalContext.stats; chỉ yêu cầu các ID đã
  bị loại phải truy vết được trong stats. Test cap chỉ yêu cầu formatted_context
  khớp tập evidence đã giữ, không yêu cầu bỏ cap.
- Input câu hỏi T15/T22 được tái dùng từ expected_contracts; các JSON và harness.py
  không bị thay đổi.

## B2 và B3

File: `test_query_regressions.py`. 1 PASS, 6 FAIL.

| Test | Kết quả | Expected | Actual |
|---|---|---|---|
| `test_b2_runs_once_per_request` (dòng 8) | FAIL | `1` | `2` |
| `test_b4_b6_share_the_resolved_query_supplied_to_b3` (dòng 12) | FAIL | `{"b3_resolved_input": "SECOND_QUERY", "generation_query": "SECOND_QUERY", "reranker_query": "SECOND_QUERY"}` | `{"b3_resolved_input": "SECOND_QUERY", "generation_query": "FIRST_QUERY", "reranker_query": "FIRST_QUERY"}` |
| `test_b5_records_the_exact_text_embedded_by_b3` (dòng 22) | FAIL | `"SECOND_QUERY\nThuật ngữ: SECOND_QUERY"` | `"NORMALIZED_SECOND_QUERY\nThuật ngữ: SECOND_QUERY"` |
| `test_history_decision_for_b6_matches_final_b2_result` (dòng 27) | FAIL | `{"b6_history": null, "history_dependent": true}` | `{"b6_history": [{"content": "SYNTHETIC_PREVIOUS_QUESTION", "role": "user"}, {"content": "SYNTHETIC_PREVIOUS_ANSWER", "role": "assistant"}], "history_dependent": true}` |
| `test_independent_question_is_not_rewritten_on_llm_fallback` (dòng 35) | FAIL | `{"dependent": false, "resolved": "Thủ tục thi giấy phép lái xe ô tô hạng B2 gồm những bước nào?"}` | `{"dependent": true, "resolved": "Phạt bao nhiêu khi đi Thủ tục thi giấy phép lái xe ô tô hạng B2 gồm những bước nào không nhường đường?"}` |
| `test_cleaner_preserves_thay_the_as_an_operative_phrase` (dòng 46) | FAIL | `"Văn bản nào thay thế văn bản D-TEST?"` | `"Văn bản nào thay văn bản D-TEST?"` |
| `test_resolved_followup_survives_embedding_without_original_pronouns` (dòng 53) | PASS | `["SYNTHETIC_RESOLVED_QUERY"]` | `["SYNTHETIC_RESOLVED_QUERY"]` |

## Pinecone candidates và Neo4j enrichment

File: `test_retrieval_regressions.py`. 1 PASS, 5 FAIL.

| Test | Kết quả | Expected | Actual |
|---|---|---|---|
| `test_lexical_only_clause_enters_b4_candidates[empty-pinecone]` (dòng 9) | FAIL | `true` | `false` |
| `test_lexical_only_clause_enters_b4_candidates[disjoint-candidates]` (dòng 9) | FAIL | `true` | `false` |
| `test_vector_pool_can_satisfy_twenty_requested_anchors` (dòng 25) | FAIL | `20` | `8` |
| `test_enrichment_failure_preserves_available_metadata_text[missing-graph-row]` (dòng 34) | FAIL | `{"clause_preserved": true, "point_preserved": true}` | `{"clause_preserved": false, "point_preserved": false}` |
| `test_enrichment_failure_preserves_available_metadata_text[graph-error]` (dòng 34) | FAIL | `{"clause_preserved": true, "point_preserved": true}` | `{"clause_preserved": false, "point_preserved": false}` |
| `test_successful_enrichment_keeps_clause_and_point_text` (dòng 50) | PASS | `{"clause": true, "point": true}` | `{"clause": true, "point": true}` |

## Neo4j expansion: Article / Clause / Point

File: `test_expansion_regressions.py`. 1 PASS, 5 FAIL.

| Test | Kết quả | Expected | Actual |
|---|---|---|---|
| `test_clause_to_article_parent_is_not_deduped_as_an_anchor` (dòng 7) | FAIL | `["article"]` | `[]` |
| `test_article_expansion_builder_preserves_raw_body_and_points` (dòng 16) | FAIL | `{"article_body": true, "point_body": true}` | `{"article_body": false, "point_body": true}` |
| `test_chapter_to_article_expansion_keeps_body_and_points` (dòng 28) | FAIL | `{"article_body": true, "point_body": true}` | `{"article_body": false, "point_body": false}` |
| `test_sibling_expansion_keeps_clause_and_point_bodies` (dòng 46) | PASS | `{"clauses": ["D-TEST-A-1-K2"], "point_preserved": true}` | `{"clauses": ["D-TEST-A-1-K2"], "point_preserved": true}` |
| `test_expanded_clause_stays_in_its_chapter_article_hierarchy` (dòng 57) | FAIL | `[["D-TEST", "D-TEST-CH-I", "D-TEST-A-1", "D-TEST-A-1-K2"]]` | `[]` |
| `test_shared_sibling_retains_both_anchor_origins` (dòng 73) | FAIL | `["clause:D-TEST:D-TEST-A-1-K1", "clause:D-TEST:D-TEST-A-1-K2"]` | `["clause:D-TEST:D-TEST-A-1-K1"]` |

## Pruning và evidence trace

File: `test_pruning_regressions.py`. 1 PASS, 3 FAIL.

| Test | Kết quả | Expected | Actual |
|---|---|---|---|
| `test_referenced_clause_and_its_points_survive_expansion_budget` (dòng 9) | FAIL | `{"referenced_clause": true, "required_point": true}` | `{"referenced_clause": false, "required_point": false}` |
| `test_article_number_does_not_make_another_document_a_sibling` (dòng 30) | FAIL | `["D-TEST"]` | `["D-TEST", "OTHER"]` |
| `test_b5_stats_trace_every_id_dropped_by_b4_pruning` (dòng 41) | FAIL | `{"dropped_nodes": 3, "untraceable_ids": []}` | `{"dropped_nodes": 3, "untraceable_ids": ["clause:D-TEST:D-TEST-A-1-K10", "clause:D-TEST:D-TEST-A-1-K11", "clause:D-TEST:D-TEST-A-1-K12"]}` |
| `test_pruning_preserves_direct_anchors_and_their_point_text` (dòng 66) | PASS | `{"ids": ["clause:D-TEST:D-TEST-A-1-K1"], "point": true}` | `{"ids": ["clause:D-TEST:D-TEST-A-1-K1"], "point": true}` |

## B5 LegalContext

File: `test_legal_context_regressions.py`. 1 PASS, 5 FAIL.

| Test | Kết quả | Expected | Actual |
|---|---|---|---|
| `test_raw_article_tail_survives_b4_b5_even_when_display_is_capped` (dòng 7) | FAIL | `true` | `false` |
| `test_clause_evidence_content_includes_all_point_text` (dòng 21) | FAIL | `{"clause": true, "point": true}` | `{"clause": true, "point": false}` |
| `test_formatted_context_uses_only_evidence_retained_by_b5` (dòng 30) | FAIL | `[1, 2, 3, 4, 5, 6, 7, 8, 9, 10]` | `[1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12]` |
| `test_b5_preserves_cross_encoder_priority` (dòng 40) | FAIL | `["clause:D-TEST:D-TEST-A-1-K2", "clause:D-TEST:D-TEST-A-1-K1"]` | `["clause:D-TEST:D-TEST-A-1-K1", "clause:D-TEST:D-TEST-A-1-K2"]` |
| `test_dedup_uses_finest_node_identity_when_chapter_metadata_is_missing` (dòng 54) | FAIL | `["D-TEST-A-1-K1"]` | `["D-TEST-A-1-K1", "D-TEST-A-1-K1"]` |
| `test_citations_and_response_sources_keep_evidence_order` (dòng 64) | PASS | `{"citation_evidence_ids": ["EV-001", "EV-002"], "source_bodies": ["SYNTHETIC_CLAUSE_1\nSYNTHETIC_POINT_1", "SYNTHETIC_CLAUSE_2\nSYNTHETIC_POINT_2"]}` | `{"citation_evidence_ids": ["EV-001", "EV-002"], "source_bodies": ["SYNTHETIC_CLAUSE_1\nSYNTHETIC_POINT_1", "SYNTHETIC_CLAUSE_2\nSYNTHETIC_POINT_2"]}` |

## 8 lỗi cũ vẫn hiện diện

- `unit_test.test_cleaner::test_missing_facts_penalty_without_vehicle`
- `unit_test.test_cleaner::test_policy_expansion_hint_list_view`
- `unit_test.test_cleaner::test_policy_unknown_intent_fallback`
- `unit_test.test_legal_context::test_e2e_missing_fact_query_path`
- `unit_test.test_orchestrator::test_run_pipeline_top_k_respected`
- `unit_test.test_policy_expansion::test_policy_rule_lookup_luat_filter`
- `unit_test.test_policy_expansion::test_policy_general_info_siblings`
- `unit_test.test_retrieval::test_b4_expansion_parent_up_clause_to_article`

Không chạy API harness, seed hoặc reindex; không ghi Pinecone/Neo4j/MongoDB thật.
