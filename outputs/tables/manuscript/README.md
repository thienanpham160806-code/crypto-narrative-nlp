# Kết quả phương trình (1)–(3) của manuscript

Sinh bởi `python -m src.models.manuscript` từ `model_ready_data.xlsx`. Mẫu có target đến 31/12/2025 (1.067 ngày mỗi coin với h = 1); tập test 2026 không dùng. Đơn vị: r, RV là %. "Có ý nghĩa" = p Holm < 0,05.

| Bảng | Kết quả h = 1, spec `manuscript` | Nghĩa là gì |
|---|---|---|
| `eq1.csv`, SENT | 1/15 hệ số: BNB → lợi suất, 0,762 (SE 0,249; p Holm 0,033) | Giọng tin hầu như không báo trước ngày mai. Kết quả BNB yếu đi khi bỏ 1% ngày lợi suất lớn nhất (0,532; t = 2,43) và Granger không xác nhận |
| `eq1.csv`, NAR | 1/120: tỷ trọng tin pháp lý của XRP → RV, −2,427 (SE 0,512; p Holm < 0,001) | Ngày XRP có nhiều tin pháp lý thì biến động hôm sau thấp hơn; nửa sau của mẫu không còn rõ (t = −1,71) |
| `eq2_wald.csv` | 0/5 | Chưa có bằng chứng tin xấu làm biến động tăng khác tin tốt |
| `eq2_quantiles.csv` | 2/15: ETH τ = 0,1 và SOL τ = 0,9 | Chỉ tham khảo: p chưa hiệu chỉnh tự tương quan |
| `eq3_granger.csv` | 4/30: lợi suất → cảm xúc ở BTC, ETH, SOL, XRP; 0/15 chiều cảm xúc → thị trường | Giá đi trước, giọng tin đi sau |

`add_y_t` thêm giá trị ngày t của biến phụ thuộc. Kết luận SENT, NAR và Wald ở h = 1 giữ nguyên, nhưng hệ số NEG của BTC giảm từ 0,954 (p = 0,003) xuống 0,166 (p = 0,533): phương trình (2) như đang viết bỏ sót RV_t nên hệ số NEG gánh cả phần biến động dai dẳng.

Lưu ý: AIC chọn lag 7, đúng bằng trần `var_maxlags`, ở cả năm coin. VAR dùng đoạn ngày liên tục dài nhất, 01/04/2023–14/06/2025; logVol lấy sai phân ở BTC, ETH, SOL, XRP.
