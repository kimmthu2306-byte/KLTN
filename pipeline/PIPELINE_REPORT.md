# Báo cáo kiểm kê và pipeline

Ngày kiểm tra: 2026-12-22. Workspace: `C:\Users\me\Downloads\KLTN`.
Đây là báo cáo tĩnh; **không có bước pipeline thật nào được chạy**.

## 1. Tóm tắt

| Chỉ số | Kết quả |
|---|---:|
| Tổng bước / kind | 44: AUTO 32, MANUAL 5, EXTERNAL 1, DIAGNOSTIC 5, DISABLED 1 |
| Trạng thái `--list` / `--dry-run` | SKIP 37, BLOCKED 1 (D0), BLOCKED-PARTIAL 1 (D1), NOT-TRACKED 4 (D3/D7/D8/D10), DISABLED 1 (D17), RUN 0 |
| Selftest | PASS 13/13 kịch bản tổng hợp; chỉ chạy fixture trong thư mục tạm |
| Audit sâu sau sửa | 220 VALID, 16 VALID(via-link), 1 MISSING bắt buộc, 1 OPTIONAL-MISSING, 0 INVALID; 24 `JUNCTION-SAME-TARGET` |
| Baseline ngoài `pipeline/` | [`baseline_manifest_20261222_221629_664231.csv`](./logs/baseline_manifest_20261222_221629_664231.csv): 2,341 entries (10 links, 1 dependency summary); verify `NEW=0, MISSING=0, CHANGED=0`. Workspace không có `.git/`. |

Audit sâu mới nhất ở [audit log](./logs/audit_20261222_221848_731278.md#L1); chỉ đọc outputs và không chạy bước project.

**D1:** `reports/coverage/clean_all.csv` là output bắt buộc đang thiếu. `reports/coverage/clean_all.parquet` cũng chưa có nhưng là output tùy chọn, không phải blocker. Audit ban đầu gắn nhãn parquet là `MISSING` giống output bắt buộc; đã sửa audit để ghi `OPTIONAL-MISSING`, thêm test hồi quy, và chạy lại selftest/audit.

**Kết luận junction:** Cả 10 link trong scope là Windows junction với target tuyệt đối nằm trong project root. Bốn đường dẫn output hiện hành trỏ tới thư mục alternate; 24 file pairs là cùng target, không phải 24 bản sao độc lập. Runner cho phép đọc/validate qua link, nhưng không ghi, di chuyển, xóa, snapshot hoặc backup qua link.

## 2. Cấu trúc project

```text
KLTN/
├── archive/                         # dữ liệu/nhánh cũ: out_test, vcb_v1
├── ch3_eda/                         # phân tích Chương 3, outputs, tests, utils
├── config/                          # settings, source inventory, event config
├── cv_grouped_v1/                   # output CV legacy
├── cv_grouped_v2/                   # output CV hiện hành; là junction
├── data/
│   ├── raw/{github,pdf}/             # CSV nguồn và PDF
│   ├── interim/{extracted,extracted_b1,extracted_b1_vietin_17_candidate}/
│   ├── processed/                   # dữ liệu chuẩn hóa
│   └── labeling/                    # schema, nhãn, mẫu và holdout
├── holdout_result_v1/                # baseline legacy
├── holdout_sensitivity_v1/           # sensitivity legacy
├── hybrid_org_rule_result_v1/        # kết quả hybrid legacy
├── outputs/{ch4,labeling}/           # bundle Chương 4 và labeling
├── paired_v1/, paired_v2/            # paired bootstrap; v2 là junction
├── pipeline/                        # manifest, runner, báo cáo, logs
├── reports/                         # coverage, labeling, accuracy, Chương 4
├── src/                              # script dữ liệu/labeling/Chương 4
├── tests/                            # test project; không chạy trong giai đoạn này
└── thesis/                           # tài liệu luận văn; ngoài phạm vi chạy
```

`README.md`, `requirements.txt`, `requirements_baseline_v1.txt`, cấu hình YAML và tài liệu DAG/orphan là tài liệu/tham chiếu hiện có. Thư mục `pipeline/` chứa runner và manifest mới; `pipeline/logs/` chỉ chứa audit logs được ghi trong thư mục này.

## 3. DAG tổng quan

```mermaid
flowchart TD
  X01["PDF_INPUT_DIR / PDF mapping"] --> D0["D0 CHECK-ONLY"]
  X02["PDF sources"] --> D5["D5 checksums"]
  X03["GitHub CSV"] --> D1["D1 profile"]
  X04["Parsed CSV/manifests"] --> D2["D2 assign time"]
  D0 -. "soft gate; không chạy" .-> D2
  D2 --> D3["D3 stdout"]
  D2 --> D4["D4 zero amount"]
  D2 --> D6["D6 content IDs"]
  D2 --> D7["D7 stdout"]
  D2 --> D8["D8 stdout"]
  D6 --> D9b["D9b manual sample"]
  D9b --> D9c["D9c Ollama"]
  D9c --> D10["D10 stdout"]
  X06["Nhãn được duyệt"] --> D11["D11 TF-IDF"]
  X06 --> D12["D12 grouped CV"]
  X10["Prediction chưa rõ"] --> D13["D13 bootstrap"]
  D14["D14 candidates"] --> D15["D15 manual review"] --> D16["D16 precision"]
  X03 --> E0["E0 canonical table"]
  D2 --> E0
  E0 --> E1["E1–E8, E10 phân tích"]
  E2["E2 time patterns"] --> E9["E9 event figures"]
  D2 --> C1["C1 features"]
  E0 --> C1
  C1 --> C2["C2 time-source"]
  C1 --> C3["C3 order"]
  C1 --> C4["C4 series"]
  C4 --> C5["C5a/C5b sensitivity/jitter"]
  C6["C6 sample"] --> C7["C7 manual labels"]
  C7 --> C8["C8 baseline"] --> C9["C9 weighted metrics"]
  C7 --> C10["C10 hybrid (regex gate)"]
  X12["Regex confirmation"] --> C10
  X14["C8 metadata provenance unresolved"] --> C10
  D12 --> C11["C11 labeling summary (legacy gate)"]
  D13 --> C11
  C8 --> C11
  C9 --> C11
  C10 --> C11
  C4 --> C12["C12 diagnostics"]
  D17["D17 disabled"] -.-> D2
```

Mermaid thể hiện các cạnh chính; toàn bộ input/dependency contracts và các cạnh X01–X15 nằm trong [DAG Phase 2](./PHASE2_DAG.md#L208) và [steps.yaml](./steps.yaml).

## 4. Danh mục bước

Lệnh dưới đây dùng `{python}` từ `pipeline_config.yaml`; tham số đầy đủ và output bundle members được khai báo trong [steps.yaml](./steps.yaml). Các lệnh ghi `[args trong manifest]` là rút gọn để bảng dễ đọc. Trạng thái là kết quả `--list`/`--dry-run` không có `--deep`.

### Dữ liệu và labeling

| ID | Tên | Loại | Lệnh | Input chính | Output bắt buộc | Trạng thái | Tin cậy | overwrite_behavior |
|---|---|---|---|---|---|---|---|---|
| D0 | PDF to CSV preflight (CHECK-ONLY) | DIAGNOSTIC | CHECK-ONLY; không có lệnh chuyển đổi | `{PDF_INPUT_DIR}`, PDF/manifests hiện có | Không tạo output | BLOCKED | CHƯA XÁC ĐỊNH | stdout_only |
| D1 | Profile raw CSV | AUTO | `{python} src/profile_sao_ke.py [args trong manifest]` | `data/raw/github/*.csv` | `reports/coverage/01_file_summary.csv`–`06_daily_totals.csv`, `clean_all.csv` (parquet tùy chọn) | BLOCKED-PARTIAL | CHẮC | overwrite |
| D2 | Assign VCB transaction times | AUTO | `{python} src/features/assign_time.py [args trong manifest]` | parsed VCB 13/14-09 từ `data/interim/extracted/` | `data/processed/vcb_timed.csv` | SKIP | CHẮC | overwrite |
| D3 | Check transaction time order | DIAGNOSTIC | `{python} src/00_time_order_check.py [args trong manifest]` | `data/processed/vcb_timed.csv` | stdout; không có artifact | NOT-TRACKED | CHƯA XÁC ĐỊNH | stdout_only |
| D4 | Find zero-amount rows | AUTO | UNRESOLVED: positional `YYYYMMDD=CSV` chưa chốt | `vcb_timed.csv`, parsed VCB 13/14-09 | `reports/coverage/zero_amount_rows.csv` | SKIP | CHẮC | overwrite |
| D5 | Checksum raw source files | AUTO | `{python} src/02_checksums.py .` | `data/raw/` | `checksums.txt` | SKIP | CHẮC | overwrite |
| D6 | Build normalized content IDs | AUTO | UNRESOLVED: positional `YYYYMMDD=CSV` chưa chốt | `vcb_timed.csv`, parsed VCB 13/14-09 | `data/processed/row_content_id.csv`, `reports/contents/unique_contents.csv` | SKIP | CHẮC | overwrite |
| D7 | Analyze ordering jitter | DIAGNOSTIC | `{python} src/04_order_jitter.py [args trong manifest]` | `vcb_timed.csv` | stdout; không có artifact | NOT-TRACKED | CHƯA XÁC ĐỊNH | stdout_only |
| D8 | Validate interpolation holdout | DIAGNOSTIC | `{python} src/05_holdout_interp.py [args trong manifest]` | `vcb_timed.csv` | stdout; không có artifact | NOT-TRACKED | CHƯA XÁC ĐỊNH | stdout_only |
| D9a | Initialize labeling schema | MANUAL | `{python} src/06_llm_label.py init` | Schema do người dùng duyệt | `data/labeling/labels.json` | SKIP | CHẮC | force_flag |
| D9b | Create labeling sample | MANUAL | `{python} src/06_llm_label.py sample` | timed CSV, content IDs, unique contents, schema | `to_label.csv`, `hand_eval.csv` | SKIP | CHẮC | manual |
| D9c | Label with local Ollama | EXTERNAL | `{python} src/06_llm_label.py label [args trong manifest]` | `to_label.csv`, schema, Ollama/model ngoài | JSONL labels và `.meta.json` | SKIP | SUY LUẬN | append |
| D10 | Compare LLM and manual labels (stdout) | DIAGNOSTIC | `{python} src/07_eval_labels.py [args trong manifest]` | nhãn tay, JSONL dự đoán, schema | stdout; không có artifact | NOT-TRACKED | CHƯA XÁC ĐỊNH | stdout_only |
| D11 | TF-IDF baseline report | AUTO | `{python} src/08_tfidf_baseline.py` | `data/labeling/hand_eval_v2.csv` | `reports/labeling_tfidf_baseline_v1.md` | SKIP | CHẮC | refuse_target |
| D12 | Grouped cross-validation v2 | AUTO | `{python} src/10_grouped_cv.py [args trong manifest]` | `hand_eval_v2.csv` | `cv_grouped_v2/` (4 members) | SKIP | CHẮC | refuse_dir |
| D13 | Paired bootstrap v2 | AUTO | UNRESOLVED: `--pred` chưa xác định | `hand_eval_v2.csv`, prediction CSV cần xác nhận | `paired_v2/` (2 members) | SKIP | SUY LUẬN | refuse_dir |
| D14 | Sample organization-rule candidates | AUTO | `{python} src/sample_org_candidates.py` | `to_label_v2.csv`, `hand_eval_v2.csv` | `org_rule_candidates_v2_balanced.csv` | SKIP | CHẮC | refuse_target |
| D15 | Manually review organization-rule candidates | MANUAL | thao tác người dùng | candidates CSV | `org_rule_candidates_v2_manual_filled.csv` | SKIP | CHẮC | manual |
| D16 | Evaluate organization-rule precision | AUTO | `{python} src/evaluate_org_rules.py [args trong manifest]` | candidates đã điền | `reports/org_rule_precision.json/.md` | SKIP | CHẮC | overwrite |
| D17 | Time sensitivity analysis (disabled) | DISABLED | UNRESOLVED; chưa chốt scope/output | `vcb_timed.csv` | Chưa xác định | DISABLED | CHƯA XÁC ĐỊNH | refuse_dir |

### Chapter 4

| ID | Tên | Loại | Lệnh | Input chính | Output bắt buộc | Trạng thái | Tin cậy | overwrite_behavior |
|---|---|---|---|---|---|---|---|---|
| C1 | Build global feature table | AUTO | `{python} src/14_build_features.py [13 file/config flags trong manifest]` | canonical table, IDs, CSV nhãn v2, candidate labels, settings | `outputs/ch4/4_1/` (6 files) | SKIP | CHẮC | refuse_dir |
| C2 | Analyze time-source bias | AUTO | `{python} src/15_time_source_bias.py [args trong manifest]` | features, time coverage, settings | 4 outputs dưới `outputs/ch4/4_1/` + metadata | SKIP | CHẮC | refuse_target |
| C3 | B1 ordering check v2 | AUTO | `{python} src/16_b1_order_check.py [args trong manifest]` | features, settings | `outputs/ch4/4_2/16_b1_order_check_v2/` (8 members) | SKIP | CHẮC | refuse_dir |
| C4 | Build time series v2 | AUTO | `{python} src/17_build_series.py [args trong manifest]` | features, settings, time coverage/interpolation, bank comparison | `outputs/ch4/4_2/17_build_series_v2/` (26 members) | SKIP | CHẮC | refuse_dir |
| C5a | B1 mask/interpolation v4 sensitivity | AUTO | `{python} src/18_b1_mask_interp.py [args trong manifest]` | features, settings, series v2, assign-time source, timed CSV | `.../18_b1_mask_interp_v4_filter_sensitivity/` (26 members) | SKIP | CHẮC | refuse_dir |
| C5b | B1 mask/interpolation v4 jitter | AUTO | `{python} src/18_b1_mask_interp.py [args + --inject-jitter]` | inputs như C5a | `.../18_b1_mask_interp_v4_jitter/` (26 members) | SKIP | CHẮC | refuse_dir |
| C6 | Sample holdout v3 | MANUAL | `{python} src/26_sample_holdout_v3.py` | nhãn/candidates v2, settings | holdout CSV, sampling metadata CSV/JSON, sampling report | SKIP | CHẮC | manual |
| C7 | Fill and adjudicate holdout v3 labels | MANUAL | thao tác người dùng | holdout test, sampling metadata | filled và adjudicated CSV | SKIP | SUY LUẬN | manual |
| C8 | Holdout v3 baseline | AUTO | `{python} src/09_holdout_eval.py [args trong manifest]` | dev v2, holdout adjudicated | `outputs/holdout_v3_result_v1/` (3 files) | SKIP | CHẮC | refuse_dir |
| C9 | Weighted holdout v3 metrics | AUTO | `{python} src/28_holdout_v3_weighted_metrics.py [args trong manifest]` | adjudicated labels, sampling metadata, C8 predictions | weighted JSON/MD + metadata trong C8 output dir | SKIP | CHẮC | refuse_target |
| C10 | Hybrid holdout v3 evaluation | AUTO | `{python} src/29_hybrid_v3_eval.py [args trong manifest]` | nhãn v2/v3, C8 predictions/metadata, sampling metadata | `outputs/hybrid_v3_result_v1/` (4 files) | SKIP | CHẮC | refuse_dir |
| C11 | Build labeling summary | AUTO | `{python} src/30_labeling_summary.py` | nhãn v2/v3, outputs C8–C10, D12/D13/D16 và inputs legacy | `reports/labeling/summary_v1/` (13 members) | SKIP | CHẮC | refuse_dir |
| C12 | Chapter 4 diagnostics bundle | AUTO | `{python} src/41_ch4_diagnostics_v1.py` | timed CSV, series 5-min v2 | `outputs/ch4/4_2/analysis_bundle_v3/` (10 members) | SKIP | CHẮC | refuse_dir |

### EDA Chương 3

| ID | Tên | Loại | Lệnh | Input chính | Output bắt buộc | Trạng thái | Tin cậy | overwrite_behavior |
|---|---|---|---|---|---|---|---|---|
| E0 | Build canonical analysis table | AUTO | `{python} -m ch3_eda.00_build_analysis_table` | timed CSV, parsed B1 CSV, GitHub CSV | canonical table CSV/MD, `logs/run_metadata.json` | SKIP | CHẮC | overwrite |
| E1 | Amount distribution (31) | AUTO | `{python} -m ch3_eda.31_amount_distribution` | canonical table | summary, distribution-fit CSV/MD; amount PNG | SKIP | CHẮC | overwrite |
| E2 | Time patterns (32) | AUTO | `{python} -m ch3_eda.32_time_patterns` | canonical table | time-pattern/time-coverage tables + PNG | SKIP | CHẮC | overwrite |
| E3 | Channel summary (33) | AUTO | `{python} -m ch3_eda.33_channels` | canonical table | channels CSV/MD + PNG | SKIP | CHẮC | overwrite |
| E4 | Concentration (34) | AUTO | `{python} -m ch3_eda.34_concentration` | canonical table | concentration, Lorenz, cohort-Gini CSV/MD + PNG | SKIP | CHẮC | overwrite |
| E5 | Benford and amount summaries (35) | AUTO | `{python} -m ch3_eda.35_benford` | canonical table | Benford/amount tables + PNG | SKIP | CHẮC | overwrite |
| E6 | Bank comparison (36) | AUTO | `{python} -m ch3_eda.36_bank_comparison` | canonical table | bank comparison CSV/MD | SKIP | CHẮC | overwrite |
| E7 | Supplemental amount plots (37) | AUTO | `{python} ch3_eda/37_plot_amount_distribution.py [args trong manifest]` | canonical table | `f3_1_hist.png`, `f3_1_ccdf.png`, `f3_1_stats.csv` | SKIP | CHẮC | refuse_target |
| E8 | Amount threshold shares (38) | AUTO | `{python} -m ch3_eda.38_amount_threshold_shares` | canonical table | threshold-share CSV/MD | SKIP | CHẮC | refuse_target |
| E9 | Event-time figures (39) | AUTO | `{python} -m ch3_eda.39_event_time_figures` | E2 event-time tables, `config/events.yaml` | `event_time_figures_v1/` (6 members) | SKIP | CHẮC | refuse_dir |
| E10 | Bank detail (40) | AUTO | `{python} -m ch3_eda.40_bank_detail` | canonical table | bank detail CSV/MD and two figures | SKIP | CHẮC | overwrite |

## 5. Vấn đề phát hiện

Mức độ phản ánh rủi ro vận hành/khả năng tái lập, không phải kết luận về tính đúng khoa học.

| Mức | Phát hiện và bằng chứng |
|---|---|
| Cao | **D1 thiếu output bắt buộc** `reports/coverage/clean_all.csv`; runner giữ BLOCKED-PARTIAL vì sibling files đã có. Không chạy D1 vì code gốc có thể ghi đè các sibling. [steps.yaml:92](./steps.yaml#L92), [audit sâu:17](./logs/audit_20261222_213359_177948.md#L17). |
| Cao | **C10 có regex mismatch** trong metadata, dù metadata cũ ghi lựa chọn đã xác nhận; runner vẫn yêu cầu cờ xác nhận mới `--confirm-regex-reviewed`. [run_metadata.json:31](../outputs/hybrid_v3_result_v1/run_metadata.json#L31), [steps.yaml:855](./steps.yaml#L855). |
| Cao | **13 PDF mapping vẫn là SUY LUẬN**; `data/raw/pdf` là cấu hình hiện tại, trong khi DAG ghi `input/pdf` là đường dẫn gợi ý cũ. Có 20 PDF ở inventory và 7 PDF ngoài scope đã khai báo; chưa chứng minh tính đầy đủ/đúng mapping. [pipeline_config.yaml:2](./pipeline_config.yaml#L2), [PHASE2_DAG.md:100](./PHASE2_DAG.md#L100). |
| Trung bình (đã sửa) | **20 C5a/C5b CSV cảnh báo cột là VALIDATOR-FALSE-POSITIVE.** Writer dùng `sep=";"`, `decimal=","` ([18_b1_mask_interp.py:1976](../src/18_b1_mask_interp.py#L1976)–[2053](../src/18_b1_mask_interp.py#L2053)); `steps.yaml` khai báo dialect để validator dùng trực tiếp, chỉ Sniffer fallback mới phát `[SNIFFED]`. Đã thêm kiểm tra delimiter mismatch vào selftest. |
| Trung bình | **BIDV metadata có vẻ stale:** `config/sources.yaml` đặt `extracted_by: not_extracted` cho hai dòng BIDV, trong khi artifacts extraction tương ứng có trong inventory. Không sửa config nguồn. [sources.yaml:25](../config/sources.yaml#L25), [PHASE2_DAG.md:371](./PHASE2_DAG.md#L371). |
| Trung bình | **X14 chưa có producer được xác nhận:** C10 đọc `outputs/holdout_v3_result_v1/run_metadata.json`, nhưng contract C8 không khai báo metadata này là output. [PHASE2_DAG.md:112](./PHASE2_DAG.md#L112), [steps.yaml:850](./steps.yaml#L850). |
| Trung bình | **C8 metadata ghi exit code 1** do `UnicodeEncodeError` ở lần in cuối sau khi outputs đã được ghi và validate. Đây là metadata của lần cũ; chưa xác nhận chạy lại. [run_metadata.json:71](../outputs/holdout_v3_result_v1/run_metadata.json#L71). |
| Trung bình | **D4/D6/D13 chưa chốt command/input:** D4/D6 cần positional CSV mapping; D13 thiếu nguồn prediction `--pred`. Outputs hiện có được skip nhưng không chứng minh nguồn đúng. [PHASE2_DAG.md:351](./PHASE2_DAG.md#L351), [steps.yaml:145](./steps.yaml#L145). |
| Trung bình (đã xử lý) | **24 cặp IDENTICAL là alias cùng target**, không phải bằng chứng bản sao. Audit ghi `JUNCTION-SAME-TARGET` và không hash đúp. Read-only validation cho 16 file qua junction; đủ output hợp lệ nên D12/D13/C8/C9/C10 SKIP. `--force`, snapshot và mọi thao tác ghi vẫn không đi theo link. |
| Thấp (đã xử lý) | **Không có baseline Git.** `--manifest` ghi SHA-256, metadata và link targets; `.venv/`, `venv/`, `node_modules/` chỉ có dòng tổng hợp count/size, không hash từng file. `--verify-manifest` chỉ đọc. Mốc cũ được chụp sau Phase 3–5 nên không chứng minh trạng thái trước đó; verify chỉ có giá trị từ mốc mới trở đi. |
| Trung bình | **X01/PDF input chưa khớp lịch sử:** cấu hình runner là `data/raw/pdf`, còn DAG ghi đường dẫn gợi ý `input/pdf`; D0 là CHECK-ONLY và không validate mapping đủ 20 PDF. [pipeline_config.yaml:2](./pipeline_config.yaml#L2), [PHASE2_DAG.md:28](./PHASE2_DAG.md#L28). |
| Thấp | **Bốn diagnostic không có artifact bền vững:** D3, D7, D8, D10 chỉ stdout nên mặc định NOT-TRACKED; nếu cần lịch sử cần chủ dự án quyết định quy ước lưu. [PHASE2_DAG.md:31](./PHASE2_DAG.md#L31), [PHASE2_DAG.md:35](./PHASE2_DAG.md#L35), [PHASE2_DAG.md:40](./PHASE2_DAG.md#L40). |
| Thấp | **`config/events.yaml` có `events: []`:** E9 có outputs nhưng event overlay không được cấu hình. [events.yaml:17](../config/events.yaml#L17), [steps.yaml:1189](./steps.yaml#L1189). |
| Thấp | **X14 và artifacts ngoài DAG/legacy** gồm nested v2/v3 bundles, adjudication-check directories, một số report không có producer xác nhận, `channel_profile_v1/` và các nhánh cũ. Chưa kết luận chúng dư thừa. [COVERAGE_ORPHANS.md:141](./COVERAGE_ORPHANS.md#L141). |
| Thấp | **X09 được cố ý bỏ qua**, manifest ghi rõ lý do; không tự thêm dependency. [steps.yaml:4](./steps.yaml#L4). |

### C5a/C5b CSV: phân tích 20 cảnh báo

Hai thư mục là `outputs/ch4/4_2/18_b1_mask_interp_v4_filter_sensitivity/`
(C5a) và `outputs/ch4/4_2/18_b1_mask_interp_v4_jitter/` (C5b). Mỗi dòng
dưới đây đại diện đúng hai file cùng basename. Số record gồm header; phân bố
được đếm bằng `csv.reader` sau khi sniff delimiter `;`. Validator cũ đọc dấu
phẩy, nên header bị xem là 1 cột và record 2 (logical record; physical line 2)
bị báo lệch. Mỗi nhóm có ba data-record mẫu (record 2–4), đọc đúng delimiter;
mỗi ô được cắt tối đa 12 ký tự.

| Basename (có ở C5a và C5b) | Header | Phân bố đúng (cột: records) | Legacy comma row 2 | Quote / newline ở row lệch | Kết luận |
|---|---:|---|---:|---|---|
| `t4_2_b1_mask_binning_error.csv` | 14 | 14:33 | 7 (expected 1) | Không / Không | VALIDATOR-FALSE-POSITIVE |
| `t4_2_b1_mask_density_error.csv` | 27 | 27:161 | 11 (expected 1) | Không / Không | VALIDATOR-FALSE-POSITIVE |
| `t4_2_b1_mask_density_profile.csv` | 5 | 5:21 | 2 (expected 1) | Không / Không | VALIDATOR-FALSE-POSITIVE |
| `t4_2_b1_mask_filter_rejections.csv` | 14 | 14:67 | 6 (expected 1) | Không / Không | VALIDATOR-FALSE-POSITIVE |
| `t4_2_b1_mask_interp_error.csv` | 10 | 10:629 | 5 (expected 1) | Không / Không | VALIDATOR-FALSE-POSITIVE |
| `t4_2_b1_mask_max_error_case.csv` | 19 | 19:9 | 4 (expected 1) | Không / Không | VALIDATOR-FALSE-POSITIVE |
| `t4_2_b1_mask_noninterpolatable.csv` | 7 | 7:33 | 4 (expected 1) | Không / Không | VALIDATOR-FALSE-POSITIVE |
| `t4_2_b1_mask_segment_iteration_status.csv` | 16 | 16:27201 | 2 (expected 1) | Không / Không | VALIDATOR-FALSE-POSITIVE |
| `t4_2_b1_mask_segment_status_simulation.csv` | 14 | 14:137 | 8 (expected 1) | Không / Không | VALIDATOR-FALSE-POSITIVE |
| `t4_2_b1_mask_vcb_density_reweight.csv` | 12 | 12:17 | 8 (expected 1) | Không / Không | VALIDATOR-FALSE-POSITIVE |

Ba mẫu dưới đây là ba data record đầu của mỗi nhóm, đọc bằng delimiter đúng;
tất cả ô đều được giữ và cắt tối đa 12 ký tự. Các sample đại diện lấy từ C5a;
C5b cùng basename đã được parse riêng với cùng header width, record count và
row-2 mismatch width như bảng trên (giá trị chạy C5b có thể khác).

1. **binning_error** — r2: `all_segments | 32,09 | vcb_run_bloc | filter_on | 1min | 820266 | 4090400 | 20,053442206 | 876886 | 12747000 | 6,8791558798 | 0,2151532855 | 0,0 | 0,9776380393`; r3: `all_segments | 32,09 | vcb_run_bloc | filter_on | 5min | 246036 | 4090400 | 6,0149618619 | 302656 | 12747000 | 2,3743312151 | 0,3810914681 | 0,0 | 0,9960500481`; r4: `segments_ge_ | 32,09 | vcb_run_bloc | filter_on | 1min | 790514 | 4060600 | 19,467911146 | 802515 | 12654000 | 6,3419867235 | 0,1963346760 | 0,0 | 0,9903198336`.
2. **density_error** — r2: `all_segments | 1 | 0,0003381154 | True | 204130 | 377755 | 54,037669918 | 373561 | 254928 | 1178600 | 21,629730188 | 1165674 | 38,735984848 | 8452,3249999 | 100006 | 377755 | 26,473772683 | 373561 | 150804 | 1178600 | 12,795180722 | 1165674 | 38,735984848 | 8452,3249999 | 32,09 | vcb_run_bloc | filter_on`; r3: `all_segments | 2-4 | 0,0018596347 | True | 373773 | 1136463 | 32,889148172 | 1136463 | 379592 | 3538000 | 10,728999434 | 3538000 | 14,0 | 81,924230769 | 95024 | 1136463 | 8,3613808808 | 1136463 | 100843 | 3538000 | 2,8502826455 | 3538000 | 14,0 | 81,924230769 | 32,09 | vcb_run_bloc | filter_on`; r4: `all_segments | 5-9 | 0,0158914243 | True | 158733 | 1082037 | 14,669831068 | 1082037 | 158736 | 3373800 | 4,7049617641 | 3373800 | 5,1999999999 | 24,0 | 33371 | 1082037 | 3,0840904701 | 1082037 | 33374 | 3373800 | 0,9892109787 | 3373800 | 5,1999999999 | 24,0 | 32,09 | vcb_run_bloc | filter_on`.
3. **density_profile** — r2: `VCB | 1 | 2 | 2 | 0,0003381154`; r3: `VCB | 2-4 | 11 | 4 | 0,0018596347`; r4: `VCB | 5-9 | 94 | 12 | 0,0158914243`.
4. **filter_rejections** — r2: `unsplit_diag | filter_on | 0,0 | none | BIDV:BIDV-12 | 36398 | 45,0 | 45,0 | 45 | 0,1236331666 | 0,0 | 0 |  | `; r3: `unsplit_diag | filter_on | 0,0 | none | BIDV:BIDV-12 | 10685 | 23,0 | 23,0 | 23 | 0,2152550304 | 0,0 | 0 |  | `; r4: `unsplit_diag | filter_on | 0,0 | none | BIDV:BIDV-12 | 159 | 47,0 | 47,0 | 47 | 29,559748427 | 0,0 | 0 |  | `.
5. **interp_error** — r2: `all_segments | 32,09 | vcb_run_bloc | filter_on | all | all | 4086206 | 5,0 | 70,0 | 198649,0`; r3: `all_segments | 32,09 | vcb_run_bloc | filter_on | density | 1 | 373561 | 38,735984848 | 8452,3249999 | 198649,0`; r4: `all_segments | 32,09 | vcb_run_bloc | filter_on | density | 10-24 | 1282223 | 2,0 | 9,0 | 4901,2857142`.
6. **max_error_case** — r2: `32,09 | vcb_run_bloc | filter_on | 48 | BIDV:BIDV-12 | BIDV:BIDV-12 | B1|BIDV-1261 | 83 | 2024-09-23 0 | 2024-09-20 1 | -198649,0 | 198649,0 | edge_clamped | 6 | 50 | False | 36 |  | 0`; r3: `32,09 | vcb_run_bloc | filter_off | 15 | BIDV:BIDV-12 | BIDV:BIDV-12 | B1|BIDV-1261 | 83 | 2024-09-23 0 | 2024-09-21 1 | -133015,5 | 133015,5 | edge_clamped | 56 | 0 | False | 82 |  | 0`; r4: `32,09 | random_rows | filter_on | 112 | BIDV:BIDV-12 | BIDV:BIDV-12 | B1|BIDV-1261 | 83 | 2024-09-23 0 | 2024-09-20 1 | -198649,0 | 198649,0 | edge_clamped | 6 | 50 | False | 37 |  | 0`.
7. **noninterpolatable** — r2: `32,09 | vcb_run_bloc | filter_on | all_rows | 64,63 | 89 | 0,1014042519`; r3: `32,09 | vcb_run_bloc | filter_on | masked_rows | 20,97 | 29 | 0,1025327596`; r4: `32,09 | vcb_run_bloc | filter_on | edge_clamped | 360,69 | 427 | 0,5659213932`.
8. **segment_iteration_status** — r2: `32,09 | vcb_run_bloc | filter_on | 1 | BIDV:BIDV-12 | BIDV:BIDV-12 | 9 | 3 | 6 | 6 | 0 | no_anchors | 9 | 0 | 0 | True`; r3: `32,09 | vcb_run_bloc | filter_on | 1 | BIDV:BIDV-12 | BIDV:BIDV-12 | 7 | 2 | 5 | 3 | 2 | multiple_anc | 0 | 5 | 2 | False`; r4: `32,09 | vcb_run_bloc | filter_on | 1 | BIDV:BIDV-12 | BIDV:BIDV-12 | 5 | 2 | 3 | 2 | 1 | one_anchor_e | 0 | 4 | 2 | False`.
9. **segment_status_simulation** — r2: `BIDV:BIDV-12 | BIDV:BIDV-12 | 9 | 200 | 200 | 100,0 | 0 | 0,0 | 9,0 | 3,0 | 0,0 | 0,0 | 6,0 | 200`; r3: `BIDV:BIDV-12 | BIDV:BIDV-12 | 7 | 200 | 0 | 0,0 | 139 | 69,5 | 0,0 | 0,0 | 5,695 | 2,0 | 3,695 | 0`; r4: `BIDV:BIDV-12 | BIDV:BIDV-12 | 5 | 200 | 0 | 0,0 | 124 | 62,0 | 0,0 | 0,0 | 3,62 | 2,0 | 1,62 | 0`.
10. **vcb_density_reweight** — r2: `all_segments | 5min | 4,6413102648 | 95,358689735 | 4,6413102648 | 4,6413102648 | 1,0299007715 | 0,3236948607 | True | 32,09 | vcb_run_bloc | filter_on`; r3: `segments_ge_ | 5min | 4,6413102648 | 95,358689735 | 4,6413102648 | 4,6413102648 | 1,0294147755 | 0,3232484489 | True | 32,09 | vcb_run_bloc | filter_on`; r4: `all_segments | 5min | 4,6413102648 | 95,358689735 | 4,6413102648 | 4,6413102648 | 1,0297663201 | 0,3232715370 | True | 32,09 | vcb_run_bloc | filter_off`.

**Phân loại cả 10 nhóm (20 file): `VALIDATOR-FALSE-POSITIVE`.** Cùng 10
basename lỗi có mặt ở C5a và C5b; lỗi có tính hệ thống, không phải 20 lỗi ngẫu
nhiên. Mỗi record có số cột đúng bằng header khi đọc delimiter `;`, không có
quoted field hoặc quoted newline ở row legacy đầu tiên bị báo. Hai CSV khác
trong mỗi bundle (`segment_status_zero_mask.csv`, `zero_mask_check.csv`) vốn
được legacy validator chấp nhận; không có nhóm nào cần gán DATA-DEFECT.
Nguyên nhân được xác nhận trong [writer](../src/18_b1_mask_interp.py#L1976):
`pandas.DataFrame.to_csv(..., sep=";", decimal=",", index=False,
encoding="utf-8-sig")` ở các lệnh ghi khoảng dòng 1976–2053; không dùng ghi tay
hay `csv.writer`. Ba CSV C3 và 12 CSV C4 cũng không có lệch độ rộng khi đọc bằng
`csv`/delimiter parsing. Validator dùng dialect khai báo cho C5 và `csv.Sniffer`
chỉ làm fallback cho CSV không khai báo;
selftest kiểm tra dialect đã khai báo, delimiter mismatch, quoted delimiter,
ô nhiều dòng và vẫn từ chối một record thực sự sai độ rộng. `steps.yaml` khai
báo `delimiter: ";"`, `decimal: ","` cho C5a/C5b. Grep tên 20 CSV/bundle trong
`src/`, `ch3_eda/`, `tests/` không tìm thấy consumer/read_csv nào; vì vậy không
có `read_csv` mặc định `sep`/`decimal` đọc 20 output này được tìm thấy. Dynamic
path construction chưa thể loại trừ. Project có hai dialect CSV: `,` và `;`
với decimal `,` (mức thấp; xem bước ghi ở [steps.yaml](./steps.yaml)).

### All project links

Inventory lấy từ baseline cũ 12,033 entry. Mỗi link bên dưới được xác nhận là
Windows **JUNCTION**, target tuyệt đối (`\\?\C:\...`) và target directory là
thư mục thật nằm trong project root; không link nào trỏ ra ngoài nên không có
phát hiện mức cao. “Step” là step có khai báo đường dẫn trong `steps.yaml`;
“—” nghĩa là không có khai báo.

| Path | Type | Target (project-relative) | Target form/scope | Step khai báo |
|---|---|---|---|---|
| `cv_grouped_v1` | JUNCTION | `outputs/labeling/cross_validation/grouped/v1` | Absolute / inside | — |
| `cv_grouped_v2` | JUNCTION | `outputs/labeling/cross_validation/grouped/v2` | Absolute / inside | D12, C11 |
| `holdout_result_v1` | JUNCTION | `outputs/labeling/holdout/baseline_v1` | Absolute / inside | C11 |
| `holdout_sensitivity_v1` | JUNCTION | `outputs/labeling/holdout/sensitivity_v1` | Absolute / inside | — |
| `hybrid_org_rule_result_v1` | JUNCTION | `outputs/labeling/hybrid_org_rule/v1` | Absolute / inside | C11 |
| `outputs/holdout_v3_adjudication_check` | JUNCTION | `outputs/labeling/holdout/v3_adjudication_check` | Absolute / inside | — |
| `outputs/holdout_v3_result_v1` | JUNCTION | `outputs/labeling/holdout/v3_result_v1` | Absolute / inside | C8, C9, C10, C11 |
| `outputs/hybrid_v3_result_v1` | JUNCTION | `outputs/labeling/hybrid_org_rule/v3_result_v1` | Absolute / inside | C10, C11 |
| `paired_v1` | JUNCTION | `outputs/labeling/paired_bootstrap/v1` | Absolute / inside | — |
| `paired_v2` | JUNCTION | `outputs/labeling/paired_bootstrap/v2` | Absolute / inside | D13, C11 |

Ngoài bốn junction hiện hành đã biết (`cv_grouped_v2`, `paired_v2`,
`outputs/holdout_v3_result_v1`, `outputs/hybrid_v3_result_v1`), sáu link còn lại
là `cv_grouped_v1`, `holdout_result_v1`, `holdout_sensitivity_v1`,
`hybrid_org_rule_result_v1`, `outputs/holdout_v3_adjudication_check`, và
`paired_v1`. Mỗi pair trong [bảng 24 cặp](#junction-targets) có declared path
loại JUNCTION, alternate target là thư mục thật; cả 24 là
`JUNCTION-SAME-TARGET`, `INDEPENDENT-COPY` = 0. `outputs/holdout_v3_adjudication_check`
chỉ là alias đến target nested; không có step hiện hành khai báo bundle này.

### Junction targets

Bảng trên mô tả 10 link toàn project. Bốn link dưới đây là những link xuất
hiện trong 24 cặp output/alternate; target bên phải là thư mục thật, không phải
symlink/junction. Selftest cho phép đọc qua symlink/junction nhưng vẫn xác nhận
thiếu output qua link bị `BLOCKED-LINK`, `--force` từ chối link, snapshot/manifest
không đếm trùng và alternate cùng target không gây `BLOCKED-AMBIGUOUS`.

| Đường dẫn khai báo (junction) | Loại | Target thực (thư mục thật) | Số cặp |
|---|---|---|---:|
| `cv_grouped_v2` | JUNCTION, không phải symlink | `outputs/labeling/cross_validation/grouped/v2` | 4 |
| `paired_v2` | JUNCTION, không phải symlink | `outputs/labeling/paired_bootstrap/v2` | 2 |
| `outputs/holdout_v3_result_v1` | JUNCTION, không phải symlink | `outputs/labeling/holdout/v3_result_v1` | 14 |
| `outputs/hybrid_v3_result_v1` | JUNCTION, không phải symlink | `outputs/labeling/hybrid_org_rule/v3_result_v1` | 4 |

Target ở từng hàng đã kiểm tra là thư mục thật, không phải link. Mọi cặp dưới
đây là `JUNCTION-SAME-TARGET`; `INDEPENDENT-COPY` = 0. Audit ghi hash `-` cho
cả hai phía và không theo link. Cặp C8/C9 cùng dùng một junction target.
Selftest tạo symlink tổng hợp thành công; kiểm tra `BLOCKED-LINK`, từ chối
`--force`, xác nhận cùng-target không gây `BLOCKED-AMBIGUOUS`, và kiểm tra
audit/manifest không đi theo target. Nếu OS không cho tạo link, selftest in
`SKIPPED` kèm lý do.

| Bước | File qua junction | File alternate target | Phân loại |
|---|---|---|---|
| D12 | `cv_grouped_v2/cv_grouped.json` | `outputs/labeling/cross_validation/grouped/v2/cv_grouped.json` | JUNCTION-SAME-TARGET |
| D12 | `cv_grouped_v2/cv_grouped.md` | `outputs/labeling/cross_validation/grouped/v2/cv_grouped.md` | JUNCTION-SAME-TARGET |
| D12 | `cv_grouped_v2/oof_grouped.csv` | `outputs/labeling/cross_validation/grouped/v2/oof_grouped.csv` | JUNCTION-SAME-TARGET |
| D12 | `cv_grouped_v2/oof_plain.csv` | `outputs/labeling/cross_validation/grouped/v2/oof_plain.csv` | JUNCTION-SAME-TARGET |
| D13 | `paired_v2/paired_result.json` | `outputs/labeling/paired_bootstrap/v2/paired_result.json` | JUNCTION-SAME-TARGET |
| D13 | `paired_v2/paired_result.md` | `outputs/labeling/paired_bootstrap/v2/paired_result.md` | JUNCTION-SAME-TARGET |
| C8 | `outputs/holdout_v3_result_v1/holdout_metrics.json` | `outputs/labeling/holdout/v3_result_v1/holdout_metrics.json` | JUNCTION-SAME-TARGET |
| C8 | `outputs/holdout_v3_result_v1/holdout_predictions.csv` | `outputs/labeling/holdout/v3_result_v1/holdout_predictions.csv` | JUNCTION-SAME-TARGET |
| C8 | `outputs/holdout_v3_result_v1/holdout_result.md` | `outputs/labeling/holdout/v3_result_v1/holdout_result.md` | JUNCTION-SAME-TARGET |
| C8 | `outputs/holdout_v3_result_v1/holdout_weighted_metrics.json` | `outputs/labeling/holdout/v3_result_v1/holdout_weighted_metrics.json` | JUNCTION-SAME-TARGET |
| C8 | `outputs/holdout_v3_result_v1/holdout_weighted_metrics.md` | `outputs/labeling/holdout/v3_result_v1/holdout_weighted_metrics.md` | JUNCTION-SAME-TARGET |
| C8 | `outputs/holdout_v3_result_v1/run_metadata.json` | `outputs/labeling/holdout/v3_result_v1/run_metadata.json` | JUNCTION-SAME-TARGET |
| C8 | `outputs/holdout_v3_result_v1/weighted_run_metadata.json` | `outputs/labeling/holdout/v3_result_v1/weighted_run_metadata.json` | JUNCTION-SAME-TARGET |
| C9 | `outputs/holdout_v3_result_v1/holdout_metrics.json` | `outputs/labeling/holdout/v3_result_v1/holdout_metrics.json` | JUNCTION-SAME-TARGET |
| C9 | `outputs/holdout_v3_result_v1/holdout_predictions.csv` | `outputs/labeling/holdout/v3_result_v1/holdout_predictions.csv` | JUNCTION-SAME-TARGET |
| C9 | `outputs/holdout_v3_result_v1/holdout_result.md` | `outputs/labeling/holdout/v3_result_v1/holdout_result.md` | JUNCTION-SAME-TARGET |
| C9 | `outputs/holdout_v3_result_v1/holdout_weighted_metrics.json` | `outputs/labeling/holdout/v3_result_v1/holdout_weighted_metrics.json` | JUNCTION-SAME-TARGET |
| C9 | `outputs/holdout_v3_result_v1/holdout_weighted_metrics.md` | `outputs/labeling/holdout/v3_result_v1/holdout_weighted_metrics.md` | JUNCTION-SAME-TARGET |
| C9 | `outputs/holdout_v3_result_v1/run_metadata.json` | `outputs/labeling/holdout/v3_result_v1/run_metadata.json` | JUNCTION-SAME-TARGET |
| C9 | `outputs/holdout_v3_result_v1/weighted_run_metadata.json` | `outputs/labeling/holdout/v3_result_v1/weighted_run_metadata.json` | JUNCTION-SAME-TARGET |
| C10 | `outputs/hybrid_v3_result_v1/hybrid_v3_metrics.json` | `outputs/labeling/hybrid_org_rule/v3_result_v1/hybrid_v3_metrics.json` | JUNCTION-SAME-TARGET |
| C10 | `outputs/hybrid_v3_result_v1/hybrid_v3_predictions.csv` | `outputs/labeling/hybrid_org_rule/v3_result_v1/hybrid_v3_predictions.csv` | JUNCTION-SAME-TARGET |
| C10 | `outputs/hybrid_v3_result_v1/hybrid_v3_result.md` | `outputs/labeling/hybrid_org_rule/v3_result_v1/hybrid_v3_result.md` | JUNCTION-SAME-TARGET |
| C10 | `outputs/hybrid_v3_result_v1/run_metadata.json` | `outputs/labeling/hybrid_org_rule/v3_result_v1/run_metadata.json` | JUNCTION-SAME-TARGET |

### Manifest scope and directory breakdown

The original 12,033-row baseline was captured **after Phase 3–5**. It is not
evidence of any earlier state. Its top-level entry counts were:

| Top-level path | Entries |
|---|---:|
| `.gitignore` | 1 |
| `.venv/` | 9,693 files |
| `README.md` | 1 |
| `archive/` | 67 |
| `ch3_eda/` | 103 |
| `checksums.txt` | 1 |
| `config/` | 3 |
| `cv_grouped_v1/` | 1 link |
| `cv_grouped_v2/` | 1 link |
| `data/` | 1,751 |
| `holdout_result_v1/` | 1 link |
| `holdout_sensitivity_v1/` | 1 link |
| `hybrid_org_rule_result_v1/` | 1 link |
| `outputs/` | 278 |
| `paired_v1/` | 1 link |
| `paired_v2/` | 1 link |
| `reports/` | 77 |
| `requirements.txt` | 1 |
| `requirements_baseline_v1.txt` | 1 |
| `src/` | 45 |
| `tests/` | 2 |
| `thesis/` | 2 |

`.venv/` contained 9,693 files totaling 479,954,199 bytes (about 457.8 MiB).
There was no project-level `venv/` or `node_modules/`. The regenerated baseline
[`baseline_manifest_20261222_221629_664231.csv`](./logs/baseline_manifest_20261222_221629_664231.csv)
has 2,341 entries, including 10 link rows, and verifies unchanged
(`NEW=0`, `MISSING=0`, `CHANGED=0`). It represents dependency directories as
one `DEPENDENCY-SUMMARY` row each, with
file count and total bytes, and does not hash individual dependency files.
Do đó thay đổi nội dung dependency không đổi size/count có thể không được phát
hiện; đây là giới hạn có chủ ý để tránh ghi/hash từng file dependency.
Header comments state that `pipeline/` and `**/__pycache__/` are excluded;
links remain individual rows with targets and are not traversed. The new
`--verify-manifest` compares this reduced, explicit scope and is meaningful
only from the new baseline onward; it cannot establish history before capture.

## 6. KHÔNG ĐƯỢC KIỂM CHỨNG

- **Chưa chạy RUN thật trên project thật.** Chỉ chạy selftest bằng fixture/project giả; list, dry-run, audit và audit deep là kiểm tra không thực thi bước.
- **Chưa đối chiếu nội dung output về mặt khoa học.** Validator kiểm tra format/CSV shape, JSON parse, signature và output presence; đây không phải review phương pháp, số liệu hoặc kết luận.
- **13 PDF mappings vẫn là SUY LUẬN**, không phải xác nhận chủ sở hữu. `pipeline_config.yaml` đã được cập nhật để không tuyên bố mapping là user-confirmed.
- 20 CSV C5a/C5b được phân loại false positive dựa trên dialect writer và parser; chưa thẩm định ý nghĩa khoa học của các giá trị.
- Bốn target junction đã được xác định về filesystem; vẫn chưa xác nhận với chủ dự án rằng alias là lựa chọn lưu trữ chủ ý.
- Baseline cũ [`baseline_manifest_20261222_215513_443032.csv`](./logs/baseline_manifest_20261222_215513_443032.csv) được chụp sau Phase 3–5, chỉ ghi nhận hiện trạng lúc đó và không chứng minh trạng thái trước. `--verify-manifest` chỉ có giá trị từ baseline mới trở đi; manifest không thay thế Git.
- C8 exit code 1 và regex mismatch là metadata/artifact cũ; không chạy lại để xác minh.
- Không gọi Ollama/API, không tạo dữ liệu thật, không thử force trên outputs project và không chạy test suite của project. `--force`/rollback chỉ được thử trên fixtures tạm.

## 7. Câu hỏi còn bỏ ngỏ cho chủ dự án

1. Xác nhận PDF input directory chính thức là `data/raw/pdf` hay đường dẫn khác; xác nhận 13 mapping, 7 PDF ngoài phạm vi và trạng thái các PDF chưa map. Nếu khác, D0 inventory/extraction completeness và D5 checksum scope thay đổi.
2. D4/D6 cần nhận chính xác tập parsed VCB `YYYYMMDD=CSV` nào? Nếu chọn file khác, zero-row report và content IDs sẽ khác; hiện giữ command UNRESOLVED.
3. Prediction CSV nào là `--pred` chuẩn cho D13 và producer nào tạo nó? Chọn sai nguồn làm paired bootstrap/summary không tái lập.
4. Ai/step nào tạo X14 `outputs/holdout_v3_result_v1/run_metadata.json`, và metadata đó có thuộc đúng lần C8 không? Khác nguồn có thể thay đổi C10 gate/provenance.
5. Regex mismatch C10 đã được review trên đúng rule set nào? Nếu không xác nhận lại, C10 tiếp tục bị gate; metadata `user_confirmation` cũ không đủ.
6. Có đưa D17 vào pipeline hiện hành không; nếu có, xác nhận `--out`, cột và tham số. Nếu không, node tiếp tục DISABLED.
7. Xác nhận C11 có được phép dùng `holdout_result_v1/` và `hybrid_org_rule_result_v1/` legacy inputs không. Nếu không có `--allow-legacy-inputs`, C11 bị gate khi cần chạy.
8. Bốn junction output trong [bảng 24 cặp](#junction-targets) có chủ ý làm alias tới nested alternate directories không? Ngoài ra, ai tạo và có cần giữ `outputs/holdout_v3_adjudication_check` cùng target nested không? Filesystem đã xác nhận đây là một junction alias, không phải bản sao; ý định lưu trữ vẫn chưa xác định.
9. `config/events.yaml` có cần ngày sự kiện để E9 tạo overlay? Với danh sách rỗng, có thể chỉ giữ figure không event-overlay.
10. Có khôi phục `clean_all.csv` bằng nguồn/bản đúng đã xác nhận không? Chạy D1 thiếu an toàn vì có khả năng ghi đè sáu sibling outputs.
11. Xác nhận cập nhật metadata `not_extracted` cho BIDV hay xác nhận các extraction artifacts là nhánh khác. Nếu không, source inventory và coverage summary tiếp tục không khớp.
12. Các orphan trong [COVERAGE_ORPHANS.md](./COVERAGE_ORPHANS.md) có cần thêm producer vào DAG không: sáu file `outputs/ch4/4_1/`, `channel_profile_v1/`, candidate Vietinbank 17/09, adjudication checks và các coverage/report branches?
13. `labels_llm_qwen2.5_7b.jsonl` có còn là model/output chuẩn cho D9c/D10 không? Chọn model khác sẽ tạo artifact và so sánh nhãn khác.

## 8. Hướng dẫn sử dụng

Chạy từ project root trong PowerShell. Dùng Python môi trường project (mặc định `current` là interpreter chạy runner; PyYAML đã có trong requirements).

```powershell
python pipeline\run_all.py --list
python pipeline\run_all.py --dry-run
python pipeline\run_all.py --audit
python pipeline\run_all.py --audit --deep
python pipeline\run_all.py --manifest
python pipeline\run_all.py --verify-manifest pipeline\logs\baseline_manifest_<timestamp>.csv
python pipeline\run_all.py --only D2
python pipeline\run_all.py --from E0
python pipeline\run_all.py --diagnostics
python pipeline\run_all.py --only D3 --diagnostics
python pipeline\run_all.py --only C10 --confirm-regex-reviewed
python pipeline\run_all.py --only C11 --allow-legacy-inputs
python pipeline\run_all.py --only D2 --force D2
```

**Cảnh báo:** `--only`, `--from` và `--diagnostics` có thể thực thi lệnh project; xem trước bằng `--dry-run`. Không chạy lệnh thực nếu chưa được chủ dự án cho phép. `--manifest` tạo snapshot chỉ đọc project, lưu CSV dưới `pipeline/logs/`; `--verify-manifest` chỉ đọc cả project và file baseline, trả exit code 1 nếu khác. `--force ID` yêu cầu gõ chính xác ID, từ chối đích đi qua junction/symlink, và dùng `os.rename` để sao lưu path thật dưới `pipeline/backups/<timestamp>/<ID>/`; rollback không đi theo link. Không force nhãn tay/immutable, MANUAL, EXTERNAL, DIAGNOSTIC, DISABLED hoặc unresolved step. `C10` vẫn cần `--confirm-regex-reviewed`; `C11` cần `--allow-legacy-inputs` nếu phải chạy. Các cờ gate không tự xác nhận tính đúng của dữ liệu. Có thể dùng `--strict` để trả mã lỗi khi còn BLOCKED.

**Cách đọc trạng thái:**

- `SKIP`: mọi output bắt buộc tồn tại và validator hiện tại chấp nhận.
- `RUN`: đủ điều kiện chạy nếu gọi runner không ở dry-run; không có nghĩa đã chạy.
- `BLOCKED`: gate/input/loại bước chặn; `BLOCKED-PARTIAL` nghĩa là thiếu output nhưng đã có output sibling; `BLOCKED-LINK` nghĩa là output bắt buộc thiếu nhưng chỉ có thể ghi qua junction/symlink. File hiện có qua link vẫn được đọc/validate; mọi thao tác ghi vẫn bị cấm.
- `NOT-TRACKED`: diagnostic stdout-only, không có output file để quyết định skip.
- `DISABLED`: chủ ý chưa bật; `UNRESOLVED`/`BLOCKED-AMBIGUOUS`: thiếu command/input hoặc có alternate độc lập gây mơ hồ.
- `OPTIONAL-MISSING` chỉ áp dụng trong audit: output tùy chọn chưa có, không làm bước thiếu output bắt buộc.
- Audit báo `VALID(via-link)` cho file đọc hợp lệ qua junction/symlink; link và target không được hash đúp như hai bản sao. Alternate cùng target không gây `BLOCKED-AMBIGUOUS`.

**Thêm bước:** thêm một entry vào `steps.yaml` với `id`, `name`, `kind`, `command`, `inputs`, `outputs`, `optional_outputs`, dependency/gates, `overwrite_behavior`, `shared_dir`, `alternates`, `enabled`, `confidence`, `notes`; khai báo mọi external input ID và members bundle. Tăng `expected_step_count`, xác nhận không có chu trình/ID trùng, rồi chạy `--list`, `--dry-run`, selftest phù hợp. Không thêm code vào project gốc để mở rộng manifest.

## 9. Legacy / ngoài phạm vi

- `archive/` (gồm `out_test/`, `vcb_v1/`) là archive; không đưa vào DAG.
- Nhánh output v1 như `cv_grouped_v1/`, `paired_v1/`, `holdout_result_v1/`, `hybrid_org_rule_result_v1/`, `outputs/labeling/**/v1/` là legacy theo [DAG Phase 2](./PHASE2_DAG.md#L330), trừ các artifact legacy chỉ đọc được khai báo rõ cho C11.
- `tests/` và `ch3_eda/tests/` không chạy trong lần kiểm tra này; selftest của runner chỉ dùng fixture tạm.
- `thesis/` là nội dung luận văn, không phải pipeline input/output đã xác nhận.
- Các directory orphan/nested v2/v3 chưa được xóa, đổi tên, di chuyển hoặc thêm làm alternate input ngoài khai báo.

## 10. Files và xác nhận phạm vi

Đợt xử lý tồn đọng chỉ sửa/tạo files trong `pipeline/`: `run_all.py` (CSV dialect, read-only validation through links, no-follow writes/snapshots, force safety, audit, manifest/verify), `selftest.py`, `steps.yaml`, `README.md`, `COVERAGE_ORPHANS.md`, báo cáo này, audit log và baseline manifest. Code/output gốc không bị sửa. Audit log mới nhất:

- [Audit sâu đã sửa](./logs/audit_20261222_221848_731278.md)
- [Audit thường](./logs/audit_20261222_213359_180466.md)

Đợt này chạy selftest tổng hợp, `--list`, `--dry-run`, `--audit --deep`,
`--manifest` một lần và `--verify-manifest`; `--list`/`--dry-run` cho
`SKIP=37`, `RUN=0`, `BLOCKED-LINK=0`; audit deep cho `220 VALID`,
`16 VALID(via-link)`, `INVALID=0`; selftest PASS 13/13. **Không chạy bước
pipeline thật.** Mốc filesystem hiện tại không khôi phục lịch sử trước đó;
workspace không có `.git/`.
