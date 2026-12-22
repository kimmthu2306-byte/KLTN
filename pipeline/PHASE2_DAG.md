# Phase 2 — Pipeline DAG

## Phạm vi và cách đọc

Rà soát tĩnh từ project root; không chạy script, test hay pipeline. Trạng thái hiện
tại chỉ dựa trên việc output có mặt và kích thước lớn hơn 0 tại thời điểm kiểm kê.
Các yêu cầu parse JSON, kiểm tra header CSV và kiểm tra nội dung trong cột validator
là tiêu chí cho runner tương lai, chưa được thực thi trong Phase 2.

- **CHẮC**: input/output được khai báo trực tiếp trong code, README hoặc metadata
  run hiện có.
- **SUY LUẬN**: liên kết được suy ra từ tên file, vị trí output hoặc thứ tự chạy,
  nhưng code không khai báo thành dependency rõ ràng.
- **CHƯA XÁC ĐỊNH**: không có output contract/producer rõ ràng hoặc phạm vi cần
  người dùng chốt.
- Trạng thái **ĐÃ CÓ OUTPUT** chỉ có nghĩa file tồn tại và không rỗng; trạng thái
  không khẳng định CSV/JSON hợp lệ hay nội dung đúng. Với bundle, trạng thái đầy
  đủ chỉ được gán khi mọi file bắt buộc đã được kiểm tra sự hiện diện/kích thước.
- Trạng thái chỉ phản ánh sự có mặt hiện tại, không khẳng định dữ liệu đầu vào
  mới nhất hay output đã được kiểm định nội dung.
- `PYTHON` dưới đây là interpreter trong môi trường project (README hiện dùng
  `.venv`); lệnh minh họa chạy từ project root.

## Bảng bước — dữ liệu và `src/00–13`

| # | Tên bước | Lệnh chạy | Input | Output bắt buộc | Phụ thuộc (ID) | Trạng thái hiện tại | Loại | Validator dự kiến (chưa chạy) | Tin cậy input/output |
|---|---|---|---|---|---|---|---|---|---|
| D0 | PDF → CSV preflight | CHECK-ONLY; không có lệnh convert trong DAG | `PDF_INPUT_DIR` (mặc định đề xuất `input/pdf`, hiện thiếu) và 20 PDF hiện có trong `data/raw/pdf/`; xem bảng ánh xạ PDF→manifest bên dưới. | Chỉ xác nhận các `_DONE.json` và files theo manifest hiện có trong `data/interim/extracted/`, `data/interim/extracted_b1/`, `data/interim/extracted_b1_vietin_17_candidate/`; D0 không tạo output. | X01, X02, X04, X15 | **BLOCKED**: không đủ mapping manifest cho toàn bộ 20 PDF. Chỉ SKIP khi mọi PDF/output bắt buộc được xác nhận đầy đủ; nếu thiếu, BLOCKED — tuyệt đối không RUN. | DIAGNOSTIC (CHECK-ONLY; NEVER RUN) | Đọc JSON manifest; kiểm tra mọi file được manifest liệt kê tồn tại/không rỗng và CSV parsed có header. Kiểm tra này chưa được chạy trong Phase 2. | I/O: CHƯA XÁC ĐỊNH / SUY LUẬN |
| D1 | Profile CSV | `PYTHON src/profile_sao_ke.py --input data/raw/github --output reports/coverage` | `data/raw/github/*.csv` | `reports/coverage/01_file_summary.csv`, `02_page_stats.csv`, `03_page_gaps.csv`, `04_row_issues.csv`, `05_cross_file.csv`, `06_daily_totals.csv`, `reports/coverage/clean_all.csv`; `clean_all.parquet` tùy chọn. | X03 | **BLOCKED-PARTIAL**: `reports/coverage/clean_all.csv` thiếu; các sibling đã tồn tại và lệnh gốc sẽ ghi đè chúng. | AUTO | CSV bắt buộc phải tồn tại/không rỗng/có header; parquet tùy chọn. Phase 2 chỉ xác nhận file size, chưa kiểm tra header. | I/O: CHẮC / CHẮC |
| D2 | Gán thời gian VCB | `PYTHON src/features/assign_time.py` | `data/interim/extracted/Vietcombank-0011001932418-20240913-20240913_parsed_*.csv` và `data/interim/extracted/Vietcombank-0011001932418-20240914-20240914_parsed_*.csv` | `data/processed/vcb_timed.csv` | D0, X04 | ĐÃ CÓ OUTPUT | AUTO | CSV phải có header; Phase 2 chỉ xác nhận file size. Lệnh gốc ghi đè output cùng tên. | I/O: CHẮC / CHẮC |
| D3 | Kiểm tra thứ tự thời gian | `PYTHON src/00_time_order_check.py data/processed/vcb_timed.csv` | `data/processed/vcb_timed.csv` | Chỉ stdout; không có output file được script khai báo. | D2 | NOT-TRACKED (stdout-only; không có artifact ổn định để quyết định SKIP) | DIAGNOSTIC (NOT-TRACKED mặc định) | Không theo dõi trong runner mặc định; không biến log orchestrator thành output của bước. | I/O: CHẮC / CHƯA XÁC ĐỊNH |
| D4 | Kiểm tra dòng 0 VND | UNRESOLVED: cần danh sách positional args `YYYYMMDD=CSV` cho các parsed CSV ngày 13–14 | `data/processed/vcb_timed.csv` và parsed VCB ngày 13–14 trong `data/interim/extracted/` | `reports/coverage/zero_amount_rows.csv` | D0, D2, X04 | ĐÃ CÓ OUTPUT | AUTO | CSV phải có header; Phase 2 chỉ xác nhận file size. | I/O: CHẮC / CHẮC |
| D5 | Tạo checksum nguồn | `PYTHON src/02_checksums.py .` | Toàn bộ `data/raw/` (PDF và GitHub CSV) | `checksums.txt` | X02, X03 | ĐÃ CÓ OUTPUT | AUTO | TXT không rỗng; script mở file ở chế độ ghi và có thể ghi đè. Phase 2 không chạy lệnh. | I/O: CHẮC / CHẮC |
| D6 | Chuẩn hóa nội dung và ID | `UNRESOLVED: cần liệt kê parsed CSV VCB 13–14 làm positional args sau timed CSV` | `data/processed/vcb_timed.csv` và parsed VCB ngày 13–14 trong `data/interim/extracted/` | `data/processed/row_content_id.csv`, `reports/contents/unique_contents.csv` | D0, D2, X04 | ĐÃ CÓ OUTPUT | AUTO | Cả hai CSV phải có header; Phase 2 chỉ xác nhận file size. Lệnh gốc ghi đè cả hai output. | I/O: CHẮC / CHẮC |
| D7 | Phân tích order jitter | `PYTHON src/04_order_jitter.py data/processed/vcb_timed.csv` | `data/processed/vcb_timed.csv` | Chỉ stdout; không có output file được script khai báo. | D2 | NOT-TRACKED (stdout-only; file log cũ chưa gán producer) | DIAGNOSTIC (NOT-TRACKED mặc định) | Không theo dõi trong runner mặc định. | I/O: CHẮC / CHƯA XÁC ĐỊNH |
| D8 | Kiểm định nội suy holdout | `PYTHON src/05_holdout_interp.py data/processed/vcb_timed.csv` (số repetitions theo default của code) | `data/processed/vcb_timed.csv` | Chỉ stdout; không có output file được script khai báo. | D2 | NOT-TRACKED (stdout-only; file log cũ chưa gán producer/version) | DIAGNOSTIC (NOT-TRACKED mặc định) | Không theo dõi trong runner mặc định. | I/O: CHẮC / CHƯA XÁC ĐỊNH |
| D9a | Khởi tạo schema nhãn | `PYTHON src/06_llm_label.py init` | Cần quyết định/duyệt schema của người dùng | `data/labeling/labels.json` | X06 | ĐÃ CÓ OUTPUT | MANUAL | JSON phải parse được; code từ chối output đã tồn tại trừ `--force`. Không được force trong runner. | I/O: CHẮC / CHẮC |
| D9b | Tạo mẫu gán nhãn | `PYTHON src/06_llm_label.py sample` | `data/processed/vcb_timed.csv`, `data/processed/row_content_id.csv`, `reports/contents/unique_contents.csv`, `data/labeling/labels.json` | `data/labeling/to_label.csv`, `data/labeling/hand_eval.csv` | D2, D6, D9a | ĐÃ CÓ OUTPUT; `hand_eval.csv` là nhãn người dùng bất biến | MANUAL | CSV phải có header; code hiện ghi trực tiếp, có thể ghi đè cả output. Không tự chạy. | I/O: CHẮC / CHẮC |
| D9c | Gán nhãn LLM | `PYTHON src/06_llm_label.py label --input data/labeling/to_label.csv --model qwen2.5:7b --out data/labeling/labels_llm_qwen2.5_7b.jsonl` | `to_label.csv`, `labels.json`, Ollama `http://localhost:11434`, model `qwen2.5:7b` | `data/labeling/labels_llm_qwen2.5_7b.jsonl`, `data/labeling/labels_llm_qwen2.5_7b.jsonl.meta.json` | D9a, D9b, X08 | ĐÃ CÓ OUTPUT cho model này; chưa chốt đây có phải output chuẩn hiện hành | EXTERNAL (Ollama; không tự chạy mặc định) | JSONL từng dòng và metadata JSON phải parse được. Existing JSONL được append/resume; metadata bị ghi lại. | I/O: CHẮC / SUY LUẬN |
| D10 | So nhãn LLM với nhãn tay | `PYTHON src/07_eval_labels.py --hand data/labeling/hand_eval.csv --pred data/labeling/labels_llm_qwen2.5_7b.jsonl --schema data/labeling/labels.json` | Nhãn tay, JSONL dự đoán, schema | Chỉ stdout; không có output file được script khai báo. | D9a, D9b, D9c | NOT-TRACKED (stdout-only; output chỉ là console) | DIAGNOSTIC (NOT-TRACKED mặc định) | Không theo dõi trong runner mặc định; chỉ đọc các file nhãn. | I/O: CHẮC / CHƯA XÁC ĐỊNH |
| D11 | TF-IDF baseline báo cáo | `PYTHON src/08_tfidf_baseline.py` | `data/labeling/hand_eval_v2.csv` | `reports/labeling_tfidf_baseline_v1.md` | X06 | ĐÃ CÓ OUTPUT | AUTO (read-only input) | Markdown không rỗng; script từ chối overwrite. Phase 2 chỉ xác nhận file size. | I/O: CHẮC / CHẮC |
| D12 | Grouped CV v2 | `PYTHON src/10_grouped_cv.py --dev data/labeling/hand_eval_v2.csv --out cv_grouped_v2` | `data/labeling/hand_eval_v2.csv` | `cv_grouped_v2/oof_plain.csv`, `cv_grouped_v2/oof_grouped.csv`, `cv_grouped_v2/cv_grouped.json`, `cv_grouped_v2/cv_grouped.md` | X06 | ĐÃ CÓ OUTPUT | AUTO (read-only input) | CSV header/JSON parse/Markdown không rỗng; script từ chối output directory đã tồn tại. Phase 2 chỉ xác nhận file size. | I/O: CHẮC / CHẮC |
| D13 | Paired bootstrap v2 | `UNRESOLVED: --pred bắt buộc; không xác định được bộ prediction CSV hiện hành` | Gold `data/labeling/hand_eval_v2.csv`; prediction CSV chưa xác định | `paired_v2/paired_result.json`, `paired_v2/paired_result.md` | X06, X10 | ĐÃ CÓ OUTPUT; input prediction producer/path chưa xác định | AUTO (read-only input) | JSON parse/Markdown non-empty; script từ chối output directory đã tồn tại. Phase 2 chỉ xác nhận file size. | I/O: SUY LUẬN / CHẮC |
| D14 | Lấy mẫu ứng viên quy tắc tổ chức | `PYTHON src/sample_org_candidates.py` | `data/labeling/to_label_v2.csv`, `data/labeling/hand_eval_v2.csv` | `data/labeling/org_rule_candidates_v2_balanced.csv` | X06, X07 | ĐÃ CÓ OUTPUT | AUTO (không tự gán nhãn) | CSV phải có header; script từ chối output đã tồn tại. | I/O: CHẮC / CHẮC |
| D15 | Duyệt ứng viên quy tắc | Không có lệnh tự động; người dùng điền file ứng viên | `data/labeling/org_rule_candidates_v2_balanced.csv` | `data/labeling/org_rule_candidates_v2_manual_filled.csv` | D14 | ĐÃ CÓ OUTPUT; file người dùng điền là bất biến | MANUAL | CSV phải có header; chỉ đọc, không ghi/ghi đè. | I/O: CHẮC / CHẮC |
| D16 | Đánh giá precision quy tắc | `PYTHON src/evaluate_org_rules.py --input data/labeling/org_rule_candidates_v2_manual_filled.csv --json-out reports/org_rule_precision.json --md-out reports/org_rule_precision.md` | `data/labeling/org_rule_candidates_v2_manual_filled.csv` | `reports/org_rule_precision.json`, `reports/org_rule_precision.md` | D15 | ĐÃ CÓ OUTPUT | AUTO (read-only manual input) | JSON parse/Markdown non-empty; code ghi trực tiếp và có thể ghi đè. Phase 2 chỉ xác nhận file size. | I/O: CHẮC / CHẮC |
| D17 | Phân tích độ nhạy thời gian (`src/13_sensitivity.py`) | `DISABLED: không cấu hình lệnh RUN trước khi chốt output path/phạm vi` | `data/processed/vcb_timed.csv`; CLI có defaults `t_exact`, `amount`, `is_zero_amount`, `edge_flag`, `time_source` | Output directory chưa xác định; code dự kiến `sensitivity.csv`, `sensitivity.json`, `sensitivity.md` trong directory được truyền `--out` | D2 | **DISABLED / CHƯA XÁC ĐỊNH**: chưa có output contract/path được xác nhận | DISABLED | Code từ chối output directory đã tồn tại; không chạy cho đến khi xác nhận phạm vi/path. | I/O: CHẮC / CHƯA XÁC ĐỊNH |

`src/09_holdout_eval.py` được dùng với input/output hiện hành v3 ở phần Chapter 4
bên dưới. Output cũ của `src/12_hybrid_org_rule_eval.py` được liệt kê trong
**Legacy**. Phạm vi hiện hành của `src/13_sensitivity.py` chưa xác định; bước này
được giữ dưới dạng node chờ xác nhận, không chạy hoặc tự chọn output directory.

## Bảng bước — Chapter 4 và báo cáo nhãn hiện hành

| # | Tên bước | Lệnh chạy | Input | Output bắt buộc | Phụ thuộc | Trạng thái hiện tại | Loại | Cách kiểm tra output hợp lệ | Tin cậy input/output |
|---|---|---|---|---|---|---|---|---|---|
| C1 | Tạo features toàn cục | `PYTHON src/14_build_features.py --analysis-table ch3_eda/outputs/tables/t3_0_analysis_table.csv --row-content-id data/processed/row_content_id.csv --vcb-timed data/processed/vcb_timed.csv --unique-contents reports/contents/unique_contents.csv --id-map-v1-v2 data/labeling/id_map_v1_v2.csv --comparison-table ch3_eda/outputs/tables/t3_6_bank_comparison.csv --time-coverage ch3_eda/outputs/tables/t3_2_time_coverage.csv --dev data/labeling/hand_eval_v2.csv --old-test-template data/labeling/hand_eval_v2_test.csv --old-test-filled data/labeling/hand_eval_v2_filled.csv --org-candidates data/labeling/org_rule_candidates_v2_balanced.csv --org-candidates-filled data/labeling/org_rule_candidates_v2_manual_filled.csv --settings config/settings.yaml --out outputs/ch4/4_1` | 13 file/config inputs đúng theo flags; nhãn là read-only | `outputs/ch4/4_1/features.csv`, `row_content_id_global.csv`, `unique_contents_global.csv`, `id_v2_to_global_v1_crosswalk.csv`, `hand_label_id_validation.csv`, `run_metadata.json` | D2, D6, D14, D15, E0, E2, E6, X05, X06, X07 | ĐÃ CÓ OUTPUT | AUTO | 5 CSV header và metadata JSON parse chưa được kiểm tra. Output directory tồn tại thì code từ chối. | I/O: CHẮC / CHẮC |
| C2 | Phân tích nguồn thời gian | `PYTHON src/15_time_source_bias.py --features outputs/ch4/4_1/features.csv --time-coverage ch3_eda/outputs/tables/t3_2_time_coverage.csv --settings config/settings.yaml --out outputs/ch4/4_1` | Features, time coverage, settings | `outputs/ch4/4_1/t4_1_time_source_by_channel.csv`, `.md`, `t4_1_interpolation_by_day.csv`, `f4_1_time_source_share.png`, `run_metadata_15.json` | C1, E2, X05 | ĐÃ CÓ OUTPUT | AUTO | CSV/JSON/MD/PNG validator chưa chạy; code ghi trực tiếp các target trong thư mục chung với C1. | I/O: CHẮC / CHẮC |
| C3 | Kiểm tra thứ tự B1 v2 | `PYTHON src/16_b1_order_check.py --features outputs/ch4/4_1/features.csv --settings config/settings.yaml --out outputs/ch4/4_2/16_b1_order_check_v2` | Features, settings | `outputs/ch4/4_2/16_b1_order_check_v2/`: `t4_2_b1_order_check.csv/.md`, `t4_2_b1_order_bank_summary.csv/.md`, `t4_2_b1_order_violation_run_lengths.csv/.md`, `f4_2_b1_order_jitter.png`, `run_metadata.json` | C1, X05 | ĐÃ CÓ OUTPUT | AUTO | Đủ 8 file; content validators chưa chạy. Script từ chối output directory đã tồn tại. | I/O: CHẮC / CHẮC |
| C4 | Build series v2 | `PYTHON src/17_build_series.py --features outputs/ch4/4_1/features.csv --settings config/settings.yaml --time-coverage ch3_eda/outputs/tables/t3_2_time_coverage.csv --interpolation-summary outputs/ch4/4_1/t4_1_interpolation_by_day.csv --bank-comparison ch3_eda/outputs/tables/t3_6_bank_comparison.csv --out outputs/ch4/4_2/17_build_series_v2` | Features, settings, time coverage, interpolation summary, bank comparison | Bundle 26 files under `outputs/ch4/4_2/17_build_series_v2/` | C1, C2, E2, E6, X05 | ĐÃ CÓ OUTPUT | AUTO | All 26 files required; CSV/JSON validators not run. Script refuses existing output directory. | I/O: CHẮC / CHẮC |
| C5a | B1 mask/interpolation v4 — sensitivity | `PYTHON src/18_b1_mask_interp.py --features outputs/ch4/4_1/features.csv --settings config/settings.yaml --interp-runs outputs/ch4/4_2/17_build_series_v2/t4_2_interp_run_lengths.csv --interpolation-by-day outputs/ch4/4_2/17_build_series_v2/t4_2_interpolation_by_day.csv --vcb-series outputs/ch4/4_2/17_build_series_v2/series_vcb_main_1min.csv --assign-time src/features/assign_time.py --vcb-timed data/processed/vcb_timed.csv --out outputs/ch4/4_2/18_b1_mask_interp_v4_filter_sensitivity` | Features, settings, series v2 outputs, `src/features/assign_time.py`; no `--inject-jitter` | 26 files under `outputs/ch4/4_2/18_b1_mask_interp_v4_filter_sensitivity/` | C1, C4, D2, X05 | ĐÃ CÓ OUTPUT | AUTO | Required 26 files; code refuses existing output directory. | I/O: CHẮC / CHẮC |
| C5b | B1 mask/interpolation v4 — jitter | `PYTHON src/18_b1_mask_interp.py --features outputs/ch4/4_1/features.csv --settings config/settings.yaml --interp-runs outputs/ch4/4_2/17_build_series_v2/t4_2_interp_run_lengths.csv --interpolation-by-day outputs/ch4/4_2/17_build_series_v2/t4_2_interpolation_by_day.csv --vcb-series outputs/ch4/4_2/17_build_series_v2/series_vcb_main_1min.csv --assign-time src/features/assign_time.py --vcb-timed data/processed/vcb_timed.csv --out outputs/ch4/4_2/18_b1_mask_interp_v4_jitter --inject-jitter` | C5a inputs + `data/processed/vcb_timed.csv` for jitter | 26 files under `outputs/ch4/4_2/18_b1_mask_interp_v4_jitter/` | C1, C4, D2, X05 | ĐÃ CÓ OUTPUT | AUTO | Required 26 files; code refuses existing output directory. | I/O: CHẮC / CHẮC |
| C6 | Lấy mẫu holdout v3 | `PYTHON src/26_sample_holdout_v3.py` | Dev/pool v2, candidates v2, test v2 template/filled, labels v3, settings | `data/labeling/hand_eval_v3_test.csv`, `data/labeling/hand_eval_v3_sampling_meta.csv`, `data/labeling/hand_eval_v3_sampling_meta.json`, `reports/labeling/holdout_v3_sampling.md` | D14, D15, X05, X06, X07 | ĐÃ CÓ OUTPUT | MANUAL; không tự chạy mặc định | Output validators chưa chạy; code dừng nếu target files đã tồn tại. | I/O: CHẮC / CHẮC |
| C7 | Điền và adjudicate nhãn holdout v3 | Không có lệnh tự động; người dùng điền file | `data/labeling/hand_eval_v3_test.csv`, `data/labeling/hand_eval_v3_sampling_meta.csv` | `data/labeling/hand_eval_v3_test_filled.csv`, `data/labeling/hand_eval_v3_test_adjudicated.csv` (nhãn bất biến) | C6 | ĐÃ CÓ OUTPUT | MANUAL | CSV header/size chỉ là validator dự kiến; runner chỉ đọc, không ghi/ghi đè. | I/O: SUY LUẬN / CHẮC |
| C8 | Holdout v3 baseline (script 09) | `PYTHON src/09_holdout_eval.py --dev data/labeling/hand_eval_v2.csv --test data/labeling/hand_eval_v3_test_adjudicated.csv --text-col text --out outputs/holdout_v3_result_v1` | Dev v2 và holdout adjudicated (nhãn tay, chỉ đọc) | `outputs/holdout_v3_result_v1/holdout_metrics.json`, `holdout_result.md`, `holdout_predictions.csv` | C7, X06 | ĐÃ CÓ OUTPUT; metadata run cũ ghi exit code 1 do lỗi encode lúc in cuối | AUTO | Luôn đặt `PYTHONUTF8=1`. Nếu lần chạy mới có exit code khác 0 nhưng outputs validate đầy đủ thì ghi `RAN-WARN`, không báo OK. Code từ chối output directory đã tồn tại. | I/O: CHẮC / CHẮC |
| C9 | Weighted holdout v3 metrics | `PYTHON src/28_holdout_v3_weighted_metrics.py --test data/labeling/hand_eval_v3_test_adjudicated.csv --sampling-meta data/labeling/hand_eval_v3_sampling_meta.csv --predictions outputs/holdout_v3_result_v1/holdout_predictions.csv --out-dir outputs/holdout_v3_result_v1 --n-boot 10000 --seed 42` | Holdout adjudicated, sampling metadata, baseline predictions | `outputs/holdout_v3_result_v1/holdout_weighted_metrics.json`, `holdout_weighted_metrics.md`, `weighted_run_metadata.json` | C6, C7, C8 | ĐÃ CÓ OUTPUT | AUTO (read-only manual input) | JSON/Markdown validators chưa chạy; code từ chối nếu target output đã tồn tại. | I/O: CHẮC / CHẮC |
| C10 | Hybrid v3 evaluation | `PYTHON src/29_hybrid_v3_eval.py --dev data/labeling/hand_eval_v2.csv --test-original data/labeling/hand_eval_v3_test_filled.csv --test-adjudicated data/labeling/hand_eval_v3_test_adjudicated.csv --sampling-meta data/labeling/hand_eval_v3_sampling_meta.csv --baseline-predictions outputs/holdout_v3_result_v1/holdout_predictions.csv --baseline-run-metadata outputs/holdout_v3_result_v1/run_metadata.json --out outputs/hybrid_v3_result_v1` | Dev, original/adjudicated holdout, sampling metadata, baseline predictions, external baseline run metadata | `outputs/hybrid_v3_result_v1/hybrid_v3_predictions.csv`, `hybrid_v3_metrics.json`, `hybrid_v3_result.md`, `run_metadata.json` | C6, C7, C8, X06, X12, X14 | ĐÃ CÓ OUTPUT; metadata ghi regex mismatch; chờ xác nhận | AUTO (gated) | Runner bắt buộc cờ `--confirm-regex-reviewed` (runner-only; không chuyển cho script), kể cả khi dùng `--force`. Không RUN nếu chưa xác nhận. | I/O: CHẮC / CHẮC |
| C11 | Báo cáo tổng hợp labeling | `PYTHON src/30_labeling_summary.py` | labels v2/v3, nhãn v2/adjudicated, v2 CV/paired, legacy v1 holdout/hybrid và output v3 | `reports/labeling/summary_v1/`: 11 CSV/MD/README và 2 PNG trong `figures/` (13 files) | C8, C9, C10, D12, D13, D16, X06, X11, X13 | ĐÃ CÓ OUTPUT; nếu thiếu, giữ BLOCKED cho đến khi cho phép legacy inputs | AUTO (legacy-input gate) | Chỉ cho phép khi có `--allow-legacy-inputs` (runner-only; không chuyển cho script). Output directory đã tồn tại thì code từ chối. | I/O: CHẮC / CHẮC |
| C12 | Chẩn đoán bundle Chapter 4 v3 | `PYTHON src/41_ch4_diagnostics_v1.py` | `data/processed/vcb_timed.csv`, `outputs/ch4/4_2/17_build_series_v2/series_vcb_main_5min.csv`, `series_vcb_secondary_5min.csv` | `outputs/ch4/4_2/analysis_bundle_v3/`: 8 CSV (`t4_2_order_by_day_and_source`, `t4_2_local_deviation_by_source`, `t4_2_holdout_interpolation_metrics`, `t4_2_5min_series_description`, `t4_2_5min_series_comparison`, `t4_2_statement_event_date_check`, `t4_2_20240914_tail_summary`, `t4_2_20240914_last_20_rows`), `f4_2_vcb_5min_main_secondary.png`, `run_metadata.json` | D2, C4 | ĐÃ CÓ OUTPUT | AUTO | 8 CSV headers, JSON parse và PNG non-empty chưa được kiểm tra. Script từ chối output directory tồn tại. | I/O: CHẮC / CHẮC |

## Bảng bước — Chapter 3

`ch3_eda/run_all.sh` hiện chạy builder rồi 31–36 theo thứ tự, không có skip; runner
mới phải gọi module riêng, **không gọi `run_all.sh`**. Thứ tự hai nhánh dưới đây giữ
theo README: nhánh run_all là 31→36; nhánh bổ sung là 37→40. Các cạnh dependency
được thêm khi code/README cho thấy bước cần output từ nhánh kia.

| # | Tên bước | Lệnh chạy | Input | Output bắt buộc | Phụ thuộc | Trạng thái hiện tại | Loại | Cách kiểm tra output hợp lệ | Tin cậy input/output |
|---|---|---|---|---|---|---|---|---|---|
| E0 | Build canonical analysis table | `PYTHON -m ch3_eda.00_build_analysis_table` | `data/processed/vcb_timed.csv`, parsed B1 CSV, 11 CSV trong `data/raw/github/` | `ch3_eda/outputs/tables/t3_0_analysis_table.csv`, `ch3_eda/outputs/tables/t3_0_analysis_table.md`, `ch3_eda/outputs/logs/run_metadata.json` | D0, D2, X03, X04 | ĐÃ CÓ OUTPUT | AUTO | CSV header/JSON parse chưa kiểm tra. Builder ghi đè các file output đã tồn tại. | I/O: CHẮC / CHẮC |
| E1 | Amount distribution (31) | `PYTHON -m ch3_eda.31_amount_distribution` | Canonical analysis table | `ch3_eda/outputs/tables/t3_1_amount_summary.csv/.md`, `ch3_eda/outputs/tables/t3_1_distribution_fits.csv/.md`, `ch3_eda/outputs/figures/f3_1_amount_distribution.png` | E0 | ĐÃ CÓ OUTPUT | AUTO | 5 files; content validation chưa chạy. Helper ghi đè output cùng tên. | I/O: CHẮC / CHẮC |
| E2 | Time patterns (32) | `PYTHON -m ch3_eda.32_time_patterns` | Canonical table, event time | `ch3_eda/outputs/tables/{t3_2_hourly_patterns,t3_2_daily_patterns,t3_2_time_coverage,t3_2_daily_by_event_time,t3_2_hourly_all,t3_2_hour_by_date}.{csv,md}`, `ch3_eda/outputs/figures/f3_2_hourly_patterns.png` | E0 | ĐÃ CÓ OUTPUT | AUTO | 13 files; CSV/MD/PNG validation chưa chạy. Helper ghi đè output cùng tên. | I/O: CHẮC / CHẮC |
| E3 | Channel summary (33) | `PYTHON -m ch3_eda.33_channels` | Canonical table | `ch3_eda/outputs/tables/t3_3_channels.csv/.md`, `ch3_eda/outputs/figures/f3_3_channels.png` | E0 | ĐÃ CÓ OUTPUT | AUTO | 3 files; content validation chưa chạy. Helper ghi đè output cùng tên. | I/O: CHẮC / CHẮC |
| E4 | Concentration (34) | `PYTHON -m ch3_eda.34_concentration` | Canonical table | `ch3_eda/outputs/tables/{t3_4_concentration,t3_4_lorenz_points,t3_4_cohort_gini}.{csv,md}`, `ch3_eda/outputs/figures/f3_4_lorenz_concentration.png` | E0 | ĐÃ CÓ OUTPUT | AUTO | 7 files; content validation chưa chạy. Helper ghi đè output cùng tên. | I/O: CHẮC / CHẮC |
| E5 | Benford and amounts (35) | `PYTHON -m ch3_eda.35_benford` | Canonical table | `ch3_eda/outputs/tables/{t3_5_benford_digits,t3_5_benford_chisquare,t3_9_most_common_amounts,t3_10_benford_nonround_summary,t3_10_benford_nonround_digits,t3_11_benford_by_magnitude}.{csv,md}`, `ch3_eda/outputs/figures/f3_5_benford_first_digit.png` | E0 | ĐÃ CÓ OUTPUT | AUTO | 13 files; content validation chưa chạy. Helper ghi đè output cùng tên. | I/O: CHẮC / CHẮC |
| E6 | Bank comparison (36) | `PYTHON -m ch3_eda.36_bank_comparison` | Canonical table | `ch3_eda/outputs/tables/t3_6_bank_comparison.csv/.md` | E0 | ĐÃ CÓ OUTPUT | AUTO | 2 files; content validation chưa chạy. Helper ghi đè output cùng tên. | I/O: CHẮC / CHẮC |
| E7 | Supplemental amount plots (37) | `PYTHON ch3_eda/37_plot_amount_distribution.py --input ch3_eda/outputs/tables/t3_0_analysis_table.csv --group-col cohort --amount-col amount_in --out-prefix ch3_eda/outputs/f3_1` | Canonical table | `ch3_eda/outputs/figures/f3_1_hist.png`, `ch3_eda/outputs/figures/f3_1_ccdf.png`, `ch3_eda/outputs/tables/f3_1_stats.csv` | E0 | ĐÃ CÓ OUTPUT | AUTO | 2 PNG + CSV; script refuses if any target exists. | I/O: CHẮC / CHẮC |
| E8 | Amount threshold shares (38) | `PYTHON -m ch3_eda.38_amount_threshold_shares` | Canonical table | `ch3_eda/outputs/tables/t3_7_amount_threshold_shares.csv`, `ch3_eda/outputs/tables/t3_7_amount_threshold_shares.md` | E0 | ĐÃ CÓ OUTPUT | AUTO | CSV/MD validation chưa chạy; code refuses if either target exists. | I/O: CHẮC / CHẮC |
| E9 | Event-time figures (39) | `PYTHON -m ch3_eda.39_event_time_figures` | `ch3_eda/outputs/tables/{t3_2_daily_by_event_time,t3_2_hourly_all,t3_2_hour_by_date}.csv`; `config/events.yaml` (hiện `events: []`) | `ch3_eda/outputs/event_time_figures_v1/figures/{f3_2_daily_event_time_transaction_counts,f3_3_A_hourly_counts_by_time_source,f3_4_hourly_event_time_series}.png`; `ch3_eda/outputs/event_time_figures_v1/tables/t3_8_A_statement_vs_event_date.csv/.md`; `ch3_eda/outputs/event_time_figures_v1/logs/run_metadata.json` | E2, X05 | ĐÃ CÓ OUTPUT; event overlay không có vì `events: []` | AUTO | 6 files; validator chưa chạy. Code từ chối output dir hoặc target figures đã tồn tại. | I/O: CHẮC / CHẮC |
| E10 | Bank detail (40) | `PYTHON -m ch3_eda.40_bank_detail` | Chỉ canonical analysis table: `ch3_eda/outputs/tables/t3_0_analysis_table.csv` (đọc qua `load_analysis_table()`) | `ch3_eda/outputs/tables/{t3_12_bank_amount_quantiles,t3_13_bank_threshold_shares,t3_14_bank_key_denominations,t3_14_bank_most_common_amounts,t3_15_bank_nonround_benford_summary,t3_15_bank_nonround_benford_digits,t3_16_bank_temporal_patterns}.{csv,md}`; `ch3_eda/outputs/figures/{f3_6_amount_ecdf_by_bank,f3_7_bank_temporal_patterns}.png` | E0 | ĐÃ CÓ OUTPUT | AUTO | 16 files; content validation chưa chạy. `save_table`/`save_figure` ghi đè output cùng tên. | I/O: CHẮC / CHẮC |

## Input ngoài DAG và mapping PDF→manifest

Các ID dưới đây là nguồn bất biến/ngoài DAG được tham chiếu bởi cột **Phụ thuộc
(ID)**. Nguồn gốc chưa kiểm chứng được ghi rõ; không tự gán một producer.

| ID | Input ngoài DAG | Producer/nguồn | Bước tiêu thụ |
|---|---|---|---|
| X01 | `PDF_INPUT_DIR` (mặc định đề xuất `input/pdf`, hiện không tồn tại) | Người dùng cung cấp; chưa có cấu hình thực tế | D0 |
| X02 | 20 PDF đang có trong `data/raw/pdf/` | Tệp nguồn có sẵn; nguồn tải/tạo ban đầu chưa xác định | D0, D5 |
| X03 | `data/raw/github/*.csv` (11 CSV) | Dữ liệu nguồn có sẵn; producer tải cụ thể chưa xác định | D1, D5, E0 |
| X04 | Parsed CSV và manifest hiện có trong `data/interim/extracted/`, `data/interim/extracted_b1/` | Artifact extraction tồn tại từ trước; D0 ở DAG chỉ CHECK-ONLY, không sinh chúng | D0, D2, D4, D6, E0 |
| X05 | `config/settings.yaml`, `config/events.yaml`, và code input `src/features/assign_time.py` | Config/source trong project; người sửa gần nhất chưa xác định | C1–C6, E9 |
| X06 | Nhãn v2/v3 do người dùng review: `data/labeling/hand_eval_v2.csv`, `hand_eval_v2_test.csv`, `hand_eval_v2_filled.csv`, `labels_v2.json`, `labels_v3.json`; gồm xác nhận review schema ban đầu | Người dùng / nguồn gán nhãn; lịch sử tạo cụ thể chưa xác định. `labels.json` là output D9a, không phải input ngoài DAG. | D9a, D11–D14, C1, C6, C8, C10, C11 |
| X07 | `data/labeling/to_label_v2.csv`, `data/labeling/id_map_v1_v2.csv` | Nguồn/producers cụ thể **CHƯA XÁC ĐỊNH** | D14, C1, C6 |
| X08 | Ollama `http://localhost:11434`, model `qwen2.5:7b` | Dịch vụ/model bên ngoài runner | D9c |
| X10 | Prediction CSV đầu vào bắt buộc cho `src/11_paired_bootstrap.py --pred` | **CHƯA XÁC ĐỊNH**; file đầu ra `paired_v2/` hiện có không chứng minh được nguồn prediction | D13 |
| X11 | Legacy inputs đọc trực tiếp bởi `src/30_labeling_summary.py`: `holdout_result_v1/holdout_metrics.json`, `holdout_result_v1/holdout_predictions.csv`, `hybrid_org_rule_result_v1/hybrid_metrics.json` | Artifact v1 có sẵn, ngoài DAG hiện hành; chỉ đọc, không chạy lại | C11 |
| X12 | Xác nhận rõ ràng của người dùng rằng regex mismatch đã được review | Người dùng; không suy ra từ metadata `user_confirmation` cũ | C10 gate |
| X13 | Cho phép đọc legacy inputs nếu C11 cần chạy | Người dùng bật `--allow-legacy-inputs` ở runner; cờ không truyền cho script | C11 gate |
| X14 | `outputs/holdout_v3_result_v1/run_metadata.json` | Provenance của lần chạy C8 trước; producer ngoài `src/09_holdout_eval.py` **CHƯA XÁC ĐỊNH**. C8 script không khai báo file này là output. | C10 |
| X15 | `data/interim/extracted_b1_vietin_17_candidate/` (candidate parsed CSV + manifest) | Candidate Vietinbank 17/09 được README mô tả là tách riêng để rà soát giao dịch trùng; có dùng trong pipeline hiện hành hay không **CHƯA XÁC ĐỊNH** | D0 |

### Mapping từng PDF đến manifest

Mapping dưới đây dựa trên tên tài khoản/ngày trong PDF và output prefix; các
manifest cũ hiện không có trường `pdf_name`, vì vậy mọi mapping có prefix tương
ứng chỉ là **SUY LUẬN**, chưa phải xác nhận bằng metadata nguồn. D0 phải BLOCKED
cho đến khi chủ sở hữu xác nhận các mapping và completeness.

| PDF trong `data/raw/pdf/` | Manifest/output hiện có | Kết quả rà soát |
|---|---|---|
| `Ngày 18.09.2024_Tài khoản CT1111.pdf` | Không tìm thấy manifest tương ứng trong các thư mục extraction hiện hành | CHƯA XÁC ĐỊNH |
| `Sao-ke-Vietinbank-ngay-13-15-9.pdf` | Không tìm thấy manifest tương ứng | CHƯA XÁC ĐỊNH |
| `Thong ke ung ho qua STK BIDV 1200979797 tu ngay 4.9 den ngay 22.9.2024.pdf` | `data/interim/extracted_b1/BIDV-1200979797-20240904-20240922_DONE.json` | SUY LUẬN theo tài khoản/ngày; cần xác nhận |
| `THONG TIN UNG HO QUA STK BIDV 1261122666 TU NGAY 10.9 DEN 17.09.2024.pdf` | `data/interim/extracted_b1/BIDV-1261122666-20240910-20240917_DONE.json` | SUY LUẬN theo tài khoản/ngày; cần xác nhận |
| `THONG TIN UNG HO QUA STK BIDV 1261122666 TU NGAY 18.9 DEN 19.09.2024.pdf` | `data/interim/extracted_b1/BIDV-1261122666-20240918-20240919_DONE.json` | SUY LUẬN theo tài khoản/ngày; cần xác nhận |
| `THONG TIN UNG HO QUA STK BIDV 1261122666 TU NGAY 20.9 DEN 24.09.2024.pdf` | `data/interim/extracted_b1/BIDV-1261122666-20240920-20240924_DONE.json` | SUY LUẬN theo tài khoản/ngày; cần xác nhận |
| `THONG TIN UNG HO QUA STK BIDV 1261122666 TU NGAY 25.09 DEN 30.09.2024.pdf` | `data/interim/extracted_b1/BIDV-1261122666-20240925-20240930_DONE.json` | SUY LUẬN theo tài khoản/ngày; cần xác nhận |
| `--Thong tin ung ho qua STK VCB 0011001932418 ngay 13.09.2024.pdf` | `data/interim/extracted/Vietcombank-0011001932418-20240913-20240913_DONE.json` | SUY LUẬN theo tài khoản/ngày; cần xác nhận |
| `Thong tin ung ho qua STK VCB 0011001932418 ngay 14.09.2024.pdf` | `data/interim/extracted/Vietcombank-0011001932418-20240914-20240914_DONE.json` | SUY LUẬN theo tài khoản/ngày; cần xác nhận |
| `Thong tin ung ho qua STK VCB 0011001932418 ngay 24.09.2024.pdf` | `data/interim/extracted/Vietcombank-0011001932418-20240924-20240924_DONE.json` | SUY LUẬN theo tài khoản/ngày; cần xác nhận |
| `Thong tin ung ho qua STK VCB 0011001932418 ngay 25.09.2024.pdf` | `data/interim/extracted/Vietcombank-0011001932418-20240925-20240925_DONE.json` | SUY LUẬN theo tài khoản/ngày; cần xác nhận |
| `Thong tin ung ho qua STK VCB 0011001932418 ngay 26.09.2024.pdf` | `data/interim/extracted/Vietcombank-0011001932418-20240926-20240926_DONE.json` | SUY LUẬN theo tài khoản/ngày; cần xác nhận |
| `Thong tin ung ho qua STK VCB 0011001932418 ngay 30.09.2024.pdf` | `data/interim/extracted/Vietcombank-0011001932418-20240930-20240930_DONE.json` | SUY LUẬN theo tài khoản/ngày; cần xác nhận |
| `Thong tin ung ho qua STK VCB 0011001932418 tu ngay 27.09 den 29.09.2024.pdf` | `data/interim/extracted/Vietcombank-0011001932418-20240927-20240929_DONE.json` | SUY LUẬN theo tài khoản/ngày; cần xác nhận |
| `Thong tin ung ho qua STK Vietcombank USD 0011371932538 tu 11.09 den 30.09.2024.pdf` | Không tìm thấy manifest tương ứng | CHƯA XÁC ĐỊNH |
| `Thong tin ung ho qua STK Vietinbank 111602391111 - CT1111 ngay 23.09.2024 TK CT1111.pdf` | Không tìm thấy manifest tương ứng | CHƯA XÁC ĐỊNH |
| `Thong tin ung ho qua STK Vietinbank 111602391111 - CT1111 tu ngay 19.09 den 22.09.2024.pdf` | Không tìm thấy manifest tương ứng | CHƯA XÁC ĐỊNH |
| `Thong tin ung ho qua STK Vietinbank 111602391111 - CT1111 tu ngay 24.09 den 29.09.2024.pdf` | Không tìm thấy manifest tương ứng | CHƯA XÁC ĐỊNH |
| `vietin.pdf` | Không tìm thấy manifest tương ứng; PDF chưa được phân loại | CHƯA XÁC ĐỊNH |
| `viettin-ngay-17.pdf` | `data/interim/extracted_b1_vietin_17_candidate/Vietinbank-111602391111-20240917_DONE.json` | Prefix candidate tồn tại; việc thuộc nhánh hiện hành **CHƯA XÁC ĐỊNH** |

## Hai cột vận hành bổ sung: shared output directory và overwrite behavior

Các dòng dưới đây ghép theo step ID với các bảng bước phía trên; chúng xác định
thư mục output dùng chung và hành vi của code gốc khi đích đã tồn tại. Đây là cột
bổ sung, không phải kết quả chạy thử.

| ID | Shared output directory (các step cùng thư mục) | Overwrite behavior trong code gốc |
|---|---|---|
| D0 | Không có (CHECK-ONLY; các parsed files chỉ được D2/D4/D6/E0 đọc) | Không RUN; converter bỏ qua khi có DONE, nhưng `--force`/`--restart` có thể ghi lại output/checkpoint. |
| D1 | `reports/coverage/` (D4) | Ghi đè các CSV sibling hiện có; D1 BLOCKED-PARTIAL. |
| D2 | `data/processed/` (D6) | `to_csv` ghi đè `vcb_timed.csv`. |
| D3 | Không có file output | Chỉ stdout; không theo dõi mặc định. |
| D4 | `reports/coverage/` (D1) | Ghi đè `zero_amount_rows.csv`. |
| D5 | Project root (`checksums.txt`) | Mở file ở chế độ `w`, ghi đè. |
| D6 | `data/processed/` (D2); `reports/contents/` | Ghi đè hai CSV output. |
| D7 | Không có file output | Chỉ stdout; không theo dõi mặc định. |
| D8 | Không có file output | Chỉ stdout; không theo dõi mặc định. |
| D9a | `data/labeling/` (D9b, D9c, D14, D15, C6, C7) | Mặc định từ chối schema đã tồn tại; `--force` ghi đè. |
| D9b | `data/labeling/` (D9a, D9c, D14, D15, C6, C7) | Ghi trực tiếp `to_label.csv` và `hand_eval.csv`, có thể ghi đè nhãn tay. Không RUN. |
| D9c | `data/labeling/` (D9a, D9b, D14, D15, C6, C7) | JSONL append/resume; metadata bị ghi lại. Không RUN tự động. |
| D10 | Không có file output | Chỉ stdout; không theo dõi mặc định. |
| D11 | `reports/` (D16) | Từ chối nếu report đích đã tồn tại. |
| D12 | `cv_grouped_v2/` | Từ chối nếu output directory đã tồn tại. |
| D13 | `paired_v2/` | Từ chối nếu output directory đã tồn tại. |
| D14 | `data/labeling/` (D9a/b/c, D15, C6, C7) | Từ chối nếu CSV output đã tồn tại. |
| D15 | `data/labeling/` (D9a/b/c, D14, C6, C7) | Manual; file đã điền là bất biến, không ghi. |
| D16 | `reports/` (D11) | Ghi trực tiếp JSON/Markdown; có thể ghi đè. |
| D17 | Output directory chưa xác định | Code từ chối directory đã tồn tại; step DISABLED. |
| C1 | `outputs/ch4/4_1/` (C2) | Từ chối nếu output directory tồn tại. |
| C2 | `outputs/ch4/4_1/` (C1) | Từ chối nếu một target của C2 đã tồn tại; nếu không, ghi vào directory C1. |
| C3 | `outputs/ch4/4_2/16_b1_order_check_v2/` | Từ chối output directory đã tồn tại. |
| C4 | `outputs/ch4/4_2/17_build_series_v2/` | Từ chối output directory đã tồn tại. |
| C5a | `outputs/ch4/4_2/18_b1_mask_interp_v4_filter_sensitivity/` | Từ chối output directory đã tồn tại. |
| C5b | `outputs/ch4/4_2/18_b1_mask_interp_v4_jitter/` | Từ chối output directory đã tồn tại. |
| C6 | `data/labeling/`, `reports/labeling/` (C7 đọc nhãn) | Từ chối nếu target file output đã tồn tại. |
| C7 | `data/labeling/` (C6 tạo các file sibling) | Manual; không ghi từ runner. |
| C8 | `outputs/holdout_v3_result_v1/` (C9) | Từ chối nếu output directory đã tồn tại. |
| C9 | `outputs/holdout_v3_result_v1/` (C8) | Từ chối nếu bất kỳ target output nào đã tồn tại. |
| C10 | `outputs/hybrid_v3_result_v1/` | Từ chối nếu output directory đã tồn tại. |
| C11 | `reports/labeling/summary_v1/` | Từ chối nếu output directory đã tồn tại. |
| C12 | `outputs/ch4/4_2/analysis_bundle_v3/` | Từ chối nếu output directory đã tồn tại. |
| E0 | `ch3_eda/outputs/tables/` (E1–E8, E10), `ch3_eda/outputs/logs/` | Ghi đè bảng, metadata/log tương ứng. |
| E1 | `ch3_eda/outputs/tables/` và `ch3_eda/outputs/figures/` (E2–E8, E10) | Helper ghi đè CSV/MD/PNG cùng tên. |
| E2 | `ch3_eda/outputs/tables/` và `ch3_eda/outputs/figures/` (E1, E3–E8, E10) | Helper ghi đè CSV/MD/PNG cùng tên. |
| E3 | `ch3_eda/outputs/tables/` và `ch3_eda/outputs/figures/` (E1–E2, E4–E8, E10) | Helper ghi đè CSV/MD/PNG cùng tên. |
| E4 | `ch3_eda/outputs/tables/` và `ch3_eda/outputs/figures/` (E1–E3, E5–E8, E10) | Helper ghi đè CSV/MD/PNG cùng tên. |
| E5 | `ch3_eda/outputs/tables/` và `ch3_eda/outputs/figures/` (E1–E4, E6–E8, E10) | Helper ghi đè CSV/MD/PNG cùng tên. |
| E6 | `ch3_eda/outputs/tables/` (E0–E5, E7–E8, E10) | Helper ghi đè CSV/MD cùng tên. |
| E7 | `ch3_eda/outputs/tables/` và `ch3_eda/outputs/figures/` (E0–E6, E8, E10) | Từ chối nếu một trong ba target tồn tại. |
| E8 | `ch3_eda/outputs/tables/` (E0–E7, E10) | Từ chối nếu CSV hoặc MD target đã tồn tại. |
| E9 | `ch3_eda/outputs/event_time_figures_v1/` | Từ chối output directory hoặc figure target đã tồn tại. |
| E10 | `ch3_eda/outputs/tables/` và `ch3_eda/outputs/figures/` (E0–E8) | Helper ghi đè CSV/MD/PNG cùng tên. |

### Kiểm tra flags so với input/dependency

Các file-path flags của C1, C2, C3, C4, C5a/b, C8, C9, C10 và D16 đã được đưa
vào cột Input; dependency tương ứng là step producer hoặc X-ID phía trên. Các cờ
chỉ là tham số (`--seed`, `--n-boot`, `--text-col`, `--inject-jitter`, tên cột)
không tạo dependency file. D4, D6 và D13 vẫn có lệnh **UNRESOLVED** vì CLI yêu cầu
đường dẫn positional/prediction thực tế chưa được chốt; không thay bằng wildcard
đoán định. C8 cần `PYTHONUTF8=1`; gate C10 và C11 là cờ của runner, không truyền
cho script gốc.

### Mermaid DAG

```mermaid
flowchart TD
  X01["PDF_INPUT_DIR (currently missing)"] --> D0["D0 PDF preflight (CHECK-ONLY; never RUN)"]
  X02["data/raw/pdf/*.pdf"] --> D0
  X02 --> D5["D5 raw checksum"]
  X03["data/raw/github/*.csv"] --> D1["D1 CSV profile"]
  X03 --> D5
  X03 --> E0["E0 canonical table"]
  X04["Existing parsed CSVs/manifests (read-only)"] --> D2["D2 assign_time → vcb_timed.csv"]
  X04 --> D0
  X04 --> D4["D4 zero-amount check"]
  X04 --> D6["D6 unique contents + row map"]
  X04 --> E0
  X15["Vietinbank 17/09 candidate artifacts"] --> D0
  D0 -. "preflight gate; not producer" .-> D2
  D0 -. "preflight gate" .-> D4
  D0 -. "preflight gate" .-> D6
  D0 -. "preflight gate" .-> E0
  D2 --> D3["D3 time-order diagnostic (NOT-TRACKED)"]
  D2 --> D4
  D2 --> D6
  D2 --> D7["D7 order jitter (NOT-TRACKED)"]
  D2 --> D8["D8 interpolation holdout (NOT-TRACKED)"]
  D2 --> D17["D17 sensitivity (DISABLED)"]
  D2 --> E0
  D2 --> C1["C1 features"]
  D2 --> C5a["C5a mask/interpolation"]
  D2 --> C5b["C5b jitter"]
  D2 --> C12["C12 diagnostics"]
  D6 --> D9b["D9b label sample (MANUAL)"]
  D6 --> C1
  X06["Manual labels/schema (immutable)"] --> D9a["D9a schema approval (MANUAL)"]
  D9a --> D9b
  D9a --> D9c["D9c Ollama labeling (EXTERNAL)"]
  D9a --> D10["D10 label diagnostic (NOT-TRACKED)"]
  D2 --> D9b
  D9b --> D9c
  D9b --> D10
  X08["Local Ollama/model"] --> D9c
  D9c --> D10["D10 label diagnostic (NOT-TRACKED)"]
  X06 --> D11["D11 TF-IDF baseline"]
  X06 --> D12["D12 grouped CV v2"]
  X06 --> D13["D13 paired bootstrap v2"]
  X10["Prediction CSVs (UNRESOLVED)"] --> D13
  X06 --> D14["D14 sample org candidates"]
  X07["Out-of-DAG labeling artifacts"] --> D14
  D14 --> D15["D15 manual review"]
  D14 --> C1
  D14 --> C6
  D15 --> D16["D16 rule precision"]
  D2 --> E0
  E0 --> E1["E1 amount"]
  E0 --> E2["E2 time"]
  E0 --> E3["E3 channels"]
  E0 --> E4["E4 concentration"]
  E0 --> E5["E5 Benford"]
  E0 --> E6["E6 bank comparison"]
  E0 --> E7["E7 supplemental plots"]
  E0 --> E8["E8 thresholds"]
  E0 --> E10["E10 bank detail"]
  E2 --> E9["E9 event-time figures"]
  X05["Project config files"] --> E9
  X05 --> C1
  X05 --> C2
  X05 --> C3["C3 B1 order v2"]
  X05 --> C4["C4 series v2"]
  X05 --> C5a
  X05 --> C5b
  X05 --> C6["C6 holdout sampling (MANUAL)"]
  E2 --> C1
  E2 --> C2
  E2 --> C4
  E6 --> C1
  E6 --> C4
  D15 --> C1
  D15 --> C6
  X06 --> C1
  X06 --> C6
  X07 --> C1
  X07 --> C6
  E0 --> C1
  C1 --> C2
  C1 --> C3
  C1 --> C4
  C1 --> C5a
  C1 --> C5b
  C2 --> C4
  C4 --> C5a
  C4 --> C5b
  C4 --> C12
  C6 --> C7["C7 manual fill/adjudication"]
  C7 --> C8["C8 holdout v3"]
  X06 --> C8
  C7 --> C9["C9 weighted metrics"]
  C6 --> C9
  C8 --> C9
  C7 --> C10["C10 hybrid v3 (regex gate)"]
  C6 --> C10
  C8 --> C10
  X06 --> C10
  X12 --> C10
  X14 --> C10
  C8 --> C11["C11 labeling summary (legacy gate)"]
  C9 --> C11
  C10 --> C11
  D12 --> C11
  D13 --> C11
  D16 --> C11
  X06 --> C11
  X11["Legacy v1 holdout/hybrid inputs (read-only)"] --> C11
  X13 --> C11
```

**Thứ tự phụ thuộc quan trọng:** D2 là bước `src/features/assign_time.py`, nằm
giữa PDF preflight D0 và các bước timed-data D3–D8/Chapter 4. E0/E2/E6 chạy trước
các bước Chapter 4 cần canonical/time/bank-comparison tables. D5 chỉ đọc `data/raw/`
và không phụ thuộc D2. Không thấy dependency vòng trong các file đã kiểm tra.

## Legacy, bất nhất và câu hỏi còn mở

### Legacy — không đưa vào DAG, không tự chạy

- `archive/` và các bản extraction/analysis cũ.
- Các output nhánh cũ `cv_grouped_v1`, `paired_v1`, `holdout_result_v1`,
  `hybrid_org_rule_result_v1`, `outputs/labeling/**/v1/`, và các nhánh
  `16_b1_order_check/`, `17_build_series/`, `18_b1_mask_interp_v2_*`.
- D17 (`src/13_sensitivity.py`) không phải nhánh
  `src/ch4_holdout_sensitivity.py`; D17 hiện DISABLED, không tự chọn output path.
- **Legacy gate C11:** `src/30_labeling_summary.py` đọc
  `holdout_result_v1/` và `hybrid_org_rule_result_v1/` bên cạnh các output v3
  (xem `src/30_labeling_summary.py:73,187-188,319-323,529`). Các tệp v1 hiện có
  là input bất biến. Nếu C11 output thiếu, chỉ được đọc legacy khi người dùng
  bật `--allow-legacy-inputs`; tuyệt đối không sinh lại legacy.
- `ch4_holdout_sensitivity.py` là nhánh khác với `src/13_sensitivity.py`; báo cáo
  kiểm tra Chapter 4 mô tả output holdout sensitivity cũ. Không gộp hai nhánh
  chỉ dựa vào tên “sensitivity”.

### Bất nhất / xác nhận

1. **PDF mapping:** 20 PDF hiện có; 13 mapping dựa trên account/date prefix chỉ là
   SUY LUẬN vì manifest không có `pdf_name`, và 7 PDF chưa tìm thấy manifest.
   `PDF_INPUT_DIR` mặc định `input/pdf` cũng chưa tồn tại. Cần chủ sở hữu xác nhận
   nguồn thư mục, mapping, và completeness trước khi D0 có thể SKIP; nếu thiếu,
   D0 BLOCKED và không bao giờ RUN.
2. **D4/D6 command args:** code nhận positional `YYYYMMDD=CSV`; exact CSV files có
   trong `data/interim/extracted/`, nhưng command canonical chưa chốt liệu truyền
   toàn bộ 39+21 parsed files hay một tập được chọn. Lệnh hiện để UNRESOLVED; không
   suy đoán hoặc chạy.
3. **D13 prediction inputs:** `--pred` bắt buộc nhưng không xác định được prediction
   CSV nào đã tạo `paired_v2/paired_result.*`. Cần xác nhận tên, nguồn và producer.
4. **D17 scope:** có đưa `src/13_sensitivity.py` vào luồng hiện hành không? Nếu có,
   cần xác nhận output directory và flags/cột chuẩn trước khi bật.
5. **Artifacts ngoài DAG:** xem các câu hỏi cụ thể trong
   [COVERAGE_ORPHANS.md](./COVERAGE_ORPHANS.md), nhất là sáu output không có
   producer tìm thấy ở `outputs/ch4/4_1/`, `channel_profile_v1/`, nested v2/v3
   labeling bundles và candidate Vietinbank 17/09.
6. **Regex gate C10:** run metadata xác nhận mismatch. Không coi `user_confirmation`
   cũ là phê duyệt; runner chỉ cho RUN/force sau `--confirm-regex-reviewed`.
7. **D1:** `reports/coverage/clean_all.csv` thiếu trong khi các sibling cùng thư mục
   đã có. `src/profile_sao_ke.py:308-318` ghi trực tiếp các file đó; D1 giữ
   BLOCKED-PARTIAL, không chạy vào destination hiện tại.
8. **BIDV source metadata:** `config/sources.yaml` ghi `not_extracted` trong khi
   extraction files hiện có; coi metadata là stale theo quyết định trước, không
   chỉnh file config.
9. **Phase 2 completeness:** status là tồn tại + size>0; chưa parse JSON/kiểm tra
   CSV headers. Script `--list`/`--dry-run` và report cuối chỉ được làm sau khi
   phần preflight dưới đây được người dùng duyệt.

### Preflight trước Phase 3 (chưa viết script)

- Step count sau khi khôi phục D2: **44** (D=20, C=13, E=11).
- Kind counts: **AUTO 32, MANUAL 5, EXTERNAL 1, DIAGNOSTIC 5, DISABLED 1**.
- Confidence per-step (mức thấp nhất giữa input/output): **CHẮC 35,
  SUY LUẬN 3, CHƯA XÁC ĐỊNH 6**.
- Predicted default states: **SKIP 37**; **BLOCKED 2** (D0, D1);
  **NOT-TRACKED 4** (D3, D7, D8, D10); **DISABLED 1** (D17);
  **RUN 0**. Đây là dự đoán từ file presence/size, chưa phải kết quả
  `--list`/`--dry-run`.
- D2 đã được thêm lại giữa D1 và D3; số định danh hiện giữ nguyên, không renumber.
- C8 nonzero-exit rule, D0 check-only, D1 blocked-partial, D17 disabled, C10
  confirmation gate, C11 legacy gate và diagnostic NOT-TRACKED đã được ghi nhận.

## Nguồn tham chiếu

- [README.md](../README.md), [ch3_eda/README.md](../ch3_eda/README.md),
  [ch3_eda/run_all.sh](../ch3_eda/run_all.sh), [ch3_eda/config.py](../ch3_eda/config.py).
- [requirements.txt](../requirements.txt), [requirements_baseline_v1.txt](../requirements_baseline_v1.txt),
  [config/settings.yaml](../config/settings.yaml), [config/sources.yaml](../config/sources.yaml),
  [config/events.yaml](../config/events.yaml).
- Source scripts dưới `src/` và `ch3_eda/`; các kiểm chứng cụ thể gồm
  `src/pdf2csv_saoke.py:546` (skip DONE), `src/profile_sao_ke.py:308-318`
  (ghi coverage outputs), `src/features/assign_time.py:177-178` (ghi timed CSV),
  `src/14_build_features.py:236,641-651` (refuse existing directory),
  `src/15_time_source_bias.py:275-286` (refuse existing target),
  `ch3_eda/37_plot_amount_distribution.py:199-211` (refuse existing target),
  `ch3_eda/40_bank_detail.py:314-315` (canonical table input),
  `src/30_labeling_summary.py:73,187-188,529,598-600` (legacy inputs/output guard).
  Current run parameter snapshots trong
  `outputs/ch4/4_1/run_metadata.json`, `outputs/ch4/4_1/run_metadata_15.json`,
  `outputs/ch4/4_2/16_b1_order_check_v2/run_metadata.json`,
  `outputs/ch4/4_2/17_build_series_v2/run_metadata.json`,
  `outputs/ch4/4_2/18_b1_mask_interp_v4_filter_sensitivity/run_metadata.json`,
  `outputs/holdout_v3_result_v1/run_metadata.json`, and
  `outputs/hybrid_v3_result_v1/run_metadata.json`.
